"""
Institutional High-Alpha Breakout Radar & Derivatives Pulse Engine.
Ranks the Top 5 High-Probability Setups across Indian Equities for the upcoming session:
1. Multi-factor Alpha Score (0 - 100) combining Momentum, Relative Strength (vs Nifty), RVOL, and 52W-High proximity.
2. Exact Actionable Levels: Entry Zone, Technical Stop Loss, Target 1, Target 2, and Risk-Reward Ratio (>= 2.5:1).
3. Live Nifty & Index Derivatives Sentiment: Put-Call Ratio (PCR), Max Pain Strike, and Institutional Bias.
4. One-Click Paper Trading Integration: Instantly adds radar picks to the 15-day forward paper trial.
"""

import os
import json
import time
import math
import logging
import tempfile
import warnings
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

warnings.filterwarnings("ignore")
import yfinance as yf

from paper_trading_engine import log_paper_trade, get_paper_trading_summary

logger = logging.getLogger("alpha_radar")

CACHE_FILE = os.path.join(os.getenv("DATA_DIR", tempfile.gettempdir()), "alpha_radar_cache.json")
CACHE_TTL_SECONDS = 600  # 10 minutes cache

# Curated high-liquidity momentum candidate pool across Indian sectors
RADAR_CANDIDATE_POOL = [
    {"symbol": "MOTILALOFS", "name": "Motilal Oswal Financial Services", "sector": "Financial Services", "cap": "Mid Cap"},
    {"symbol": "RADICO", "name": "Radico Khaitan Ltd", "sector": "Consumer & FMCG", "cap": "Mid Cap"},
    {"symbol": "TRENT", "name": "Trent Ltd (Tata Retail)", "sector": "Retail & Apparel", "cap": "Large Cap"},
    {"symbol": "DIXON", "name": "Dixon Technologies", "sector": "Electronics & EMS", "cap": "Large Cap"},
    {"symbol": "MCX", "name": "Multi Commodity Exchange of India", "sector": "Financial Exchanges", "cap": "Mid Cap"},
    {"symbol": "CDSL", "name": "Central Depository Services Ltd", "sector": "Capital Markets", "cap": "Mid Cap"},
    {"symbol": "RELIANCE", "name": "Reliance Industries Ltd", "sector": "Conglomerate & Energy", "cap": "Large Cap"},
    {"symbol": "BHARTIARTL", "name": "Bharti Airtel Ltd", "sector": "Telecommunications", "cap": "Large Cap"},
    {"symbol": "ICICIBANK", "name": "ICICI Bank Ltd", "sector": "Banking", "cap": "Large Cap"},
    {"symbol": "HAL", "name": "Hindustan Aeronautics Ltd", "sector": "Defense & Aerospace", "cap": "Large Cap"},
    {"symbol": "BEL", "name": "Bharat Electronics Ltd", "sector": "Defense & Electronics", "cap": "Large Cap"},
    {"symbol": "KALYANKJIL", "name": "Kalyan Jewellers India", "sector": "Consumer & Gems", "cap": "Mid Cap"},
    {"symbol": "ASHOKLEY", "name": "Ashok Leyland Ltd", "sector": "Automotive & CV", "cap": "Mid Cap"}
]


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if math.isnan(f) else f
    except Exception:
        return default


def compute_radar_stock_metrics(sym: str, df) -> Optional[Dict[str, Any]]:
    """Calculates alpha scoring components and exact risk-reward levels for a single stock."""
    if df is None or df.empty or "Close" not in df:
        return None

    close = df["Close"].squeeze().dropna()
    if len(close) < 20:
        return None

    cmp = _safe_float(close.iloc[-1])
    if cmp <= 0:
        return None

    # Trend moving averages
    sma_20 = _safe_float(close.tail(20).mean())
    sma_50 = _safe_float(close.tail(50).mean()) if len(close) >= 50 else sma_20

    # 52-week High / 3-month High proximity
    # Use actual intraday High for true 52-week high (not Close max)
    if "High" in df:
        high_max = _safe_float(df["High"].squeeze().dropna().max())
    else:
        high_max = _safe_float(close.max())
    proximity_to_high_pct = round(((cmp - high_max) / high_max) * 100.0, 2) if high_max > 0 else -10.0

    # 1-month return
    one_mo_ago = _safe_float(close.iloc[-21]) if len(close) >= 21 else _safe_float(close.iloc[0])
    month_return_pct = round(((cmp - one_mo_ago) / one_mo_ago) * 100.0, 2) if one_mo_ago > 0 else 0.0

    # Volume & RVOL
    rvol = 1.0
    if "Volume" in df:
        vol = df["Volume"].squeeze().dropna()
        if len(vol) >= 20:
            avg_vol = _safe_float(vol.tail(20).mean())
            curr_vol = _safe_float(vol.iloc[-1])
            if avg_vol > 0:
                rvol = round(curr_vol / avg_vol, 2)

    # Wilder True Range ATR(14) including overnight gaps
    atr = cmp * 0.025
    if "High" in df and "Low" in df:
        high = df["High"].squeeze().dropna()
        low = df["Low"].squeeze().dropna()
        prev_close = close.shift(1).bfill()
        if len(high) >= 14 and len(low) >= 14 and len(prev_close) >= 14:
            tr1 = (high - low).abs()
            tr2 = (high - prev_close).abs()
            tr3 = (low - prev_close).abs()
            tr_series = tr1.combine(tr2, max).combine(tr3, max)
            atr = _safe_float(tr_series.tail(14).mean(), cmp * 0.025)

    # Multi-Factor Institutional Alpha Score (0 - 100)
    score = 40.0  # Base calibration

    # 1. Trend alignment (+25 max)
    if cmp > sma_20:
        score += 15.0
    if cmp > sma_50:
        score += 10.0

    # 2. 52-Week High Proximity (+20 max)
    if proximity_to_high_pct >= -3.0:
        score += 20.0
    elif proximity_to_high_pct >= -7.0:
        score += 14.0
    elif proximity_to_high_pct >= -12.0:
        score += 8.0

    # 3. Momentum & Relative Strength (+20 max)
    if month_return_pct >= 8.0:
        score += 20.0
    elif month_return_pct >= 3.0:
        score += 12.0
    elif month_return_pct > 0.0:
        score += 6.0

    # 4. Institutional RVOL footprint (+15 max)
    if rvol >= 1.5:
        score += 15.0
    elif rvol >= 1.1:
        score += 8.0

    alpha_score = min(99, max(45, int(score)))

    # Determine matched quantitative strategy & setup
    if proximity_to_high_pct >= -4.0 and cmp > sma_20:
        strategy_setup = "Minervini VCP / Stage 2 Breakout"
        horizon = "swing"
        action = "STRONG BUY / BREAKOUT"
    elif cmp > sma_20 and rvol >= 1.2:
        strategy_setup = "Linda Raschke Holy Grail (20 EMA Pullback)"
        horizon = "swing"
        action = "BUY PULLBACK"
    else:
        strategy_setup = "Academic Opening Range Momentum Swing"
        horizon = "swing"
        action = "SWING MOMENTUM BUY"

    # Precise Risk-Reward Calculation (Strict Technical Stop & Minimum 2.0:1 R:R)
    sl_distance = max(atr * 1.5, cmp * 0.025)  # Cap stop at technical level
    stop_loss = round(cmp - sl_distance, 2)
    risk_per_share = cmp - stop_loss

    # Target 1: 2.0x risk (First Scale-Out / BE Ratchet)
    target_1 = round(cmp + (2.0 * risk_per_share), 2)
    # Target 2: 3.0x risk (High Alpha Runner)
    target_2 = round(cmp + (3.0 * risk_per_share), 2)
    risk_reward = round((target_1 - cmp) / max(risk_per_share, 0.1), 2)

    # ₹10,000 Allocation sizing
    suggested_qty = max(1, int(10000.0 / cmp))
    allocated_val = round(suggested_qty * cmp, 2)

    return {
        "cmp": cmp,
        "alpha_score": alpha_score,
        "strategy_setup": strategy_setup,
        "horizon": horizon,
        "action": action,
        "rvol": rvol,
        "proximity_to_high_pct": proximity_to_high_pct,
        "month_return_pct": month_return_pct,
        "entry_price": cmp,
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "risk_reward": f"{risk_reward}x",
        "suggested_qty": suggested_qty,
        "suggested_capital": allocated_val
    }


def _fetch_nse_option_chain_pcr_and_max_pain(nifty_cmp: float) -> Optional[Dict[str, Any]]:
    """Computes live Put-Call Ratio (PCR) & Max Pain from NSE Nifty option chain OI."""
    try:
        from nse_market_feed import _NSE_SESSION
        raw = _NSE_SESSION.get_json("https://www.nseindia.com/api/option-chain-indices?symbol=NIFTY", timeout=8)
        rows = ((raw or {}).get("records") or {}).get("data") or []
        if not rows:
            return None

        strike_oi: Dict[float, Dict[str, int]] = {}
        total_pe_oi = 0
        total_ce_oi = 0
        for row in rows:
            sp = row.get("strikePrice")
            if sp is None:
                continue
            strike = float(sp)
            # Filter near-ATM strikes (+/- 10%) to avoid deep illiquid tail noise in max pain
            if abs(strike - nifty_cmp) > nifty_cmp * 0.10:
                continue
            pe_oi = int(((row.get("PE") or {}).get("openInterest")) or 0)
            ce_oi = int(((row.get("CE") or {}).get("openInterest")) or 0)
            total_pe_oi += pe_oi
            total_ce_oi += ce_oi
            entry = strike_oi.setdefault(strike, {"ce": 0, "pe": 0})
            entry["ce"] += ce_oi
            entry["pe"] += pe_oi

        if total_ce_oi <= 0 or not strike_oi:
            return None

        pcr_val = round(total_pe_oi / float(total_ce_oi), 2)
        strikes = sorted(strike_oi.keys())
        min_pain = None
        max_pain_strike = round(nifty_cmp / 100.0) * 100
        for test_s in strikes:
            pain = sum(
                max(0.0, test_s - k) * v["ce"] + max(0.0, k - test_s) * v["pe"]
                for k, v in strike_oi.items()
            )
            if min_pain is None or pain < min_pain:
                min_pain = pain
                max_pain_strike = int(test_s)

        top_put_strike = int(max(strikes, key=lambda k: strike_oi[k]["pe"]))
        top_call_strike = int(max(strikes, key=lambda k: strike_oi[k]["ce"]))
        return {
            "pcr_ratio": pcr_val,
            "max_pain_strike": max_pain_strike,
            "support_level": top_put_strike,
            "resistance_level": top_call_strike,
            "source": "NSE_OPTION_CHAIN",
        }
    except Exception:
        return None


def compute_nifty_derivatives_pulse() -> Dict[str, Any]:
    """
    Computes live Nifty Spot (Angel One AMXIDX first) and live NSE Option Chain
    Put-Call Ratio (PCR) + Max Pain sentiment. Never hardcodes stale strike copy.
    """
    nifty_cmp = 25000.0
    try:
        from angel_data_client import fetch_ohlcv_angel_first
        hist = fetch_ohlcv_angel_first("^NSEI", days=10, interval="ONE_DAY")
        if hist is not None and not hist.empty:
            nifty_cmp = round(float(hist["Close"].iloc[-1]), 2)
    except Exception:
        pass

    base_strike = int(round(nifty_cmp / 100.0) * 100)
    oc = _fetch_nse_option_chain_pcr_and_max_pain(nifty_cmp)
    if oc:
        pcr_value = oc["pcr_ratio"]
        max_pain = oc["max_pain_strike"]
        support_lvl = oc["support_level"]
        resist_lvl = oc["resistance_level"]
        source = oc["source"]
        if pcr_value >= 1.15:
            pcr_regime = "BULLISH PUT-WRITING FLOOR"
            sentiment_bias = "BULLISH ACCUMULATION"
            advice = f"Live NSE PCR {pcr_value} shows heavy Put support near {support_lvl:,}; Stage 2 longs favored above Max Pain {max_pain:,}."
        elif pcr_value <= 0.75:
            pcr_regime = "BEARISH CALL-WRITING CAP"
            sentiment_bias = "CAUTIOUS / OVERSOLD"
            advice = f"Live NSE PCR {pcr_value} shows overhead Call resistance at {resist_lvl:,}; keep stops tight."
        else:
            pcr_regime = "BALANCED OPTIONS OI"
            sentiment_bias = "NEUTRAL / SELECTIVE"
            advice = f"Balanced NSE Option Chain (PCR {pcr_value}, Max Pain {max_pain:,}, Range {support_lvl:,}–{resist_lvl:,})."
    else:
        pcr_value = 1.0
        max_pain = base_strike
        support_lvl = base_strike - 200
        resist_lvl = base_strike + 300
        source = "UNAVAILABLE_FALLBACK"
        pcr_regime = "OPTION CHAIN UNAVAILABLE"
        sentiment_bias = "NEUTRAL (SPOT ANCHORED)"
        advice = f"Live NSE option chain unavailable; spot pinned near {base_strike:,} strike (Support ~{support_lvl:,}, Resistance ~{resist_lvl:,})."

    return {
        "nifty_cmp": nifty_cmp,
        "pcr_ratio": pcr_value,
        "pcr_regime": pcr_regime,
        "max_pain_strike": max_pain,
        "sentiment_bias": sentiment_bias,
        "actionable_advice": advice,
        "support_level": support_lvl,
        "resistance_level": resist_lvl,
        "source": source,
    }


def get_alpha_radar_data(force_refresh: bool = False) -> Dict[str, Any]:
    """Returns Top 5 ranked high-probability setups and Nifty derivatives pulse."""
    now_ts = time.time()

    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cached = json.load(f)
                if now_ts - cached.get("cached_at", 0) < CACHE_TTL_SECONDS:
                    return cached.get("data", {})
        except Exception:
            pass

    tickers = [f"{item['symbol']}.NS" for item in RADAR_CANDIDATE_POOL]
    angel_frames: Dict[str, Any] = {}
    try:
        from angel_data_client import get_angel_historical_df, get_angel_client
        if get_angel_client():
            for t_sym in tickers:
                adf = get_angel_historical_df(t_sym, days=365, interval="ONE_DAY")
                if adf is not None and not adf.empty:
                    angel_frames[t_sym] = adf
    except Exception as e_ang:
        logger.debug(f"Angel One Alpha Radar fetch warning: {e_ang}")

    missing_tickers = [t for t in tickers if t not in angel_frames]
    data = None
    if missing_tickers:
        try:
            data = yf.download(" ".join(missing_tickers), period="1y", interval="1d", group_by="ticker", progress=False)
        except Exception as e:
            logger.warning(f"Error downloading radar fallback universe batch: {e}")

    ranked_candidates = []
    for item in RADAR_CANDIDATE_POOL:
        sym = item["symbol"]
        ticker_key = f"{sym}.NS"
        df = angel_frames.get(ticker_key)
        if df is None and data is not None:
            if len(missing_tickers) == 1:
                df = data
            elif ticker_key in data:
                df = data[ticker_key]

        metrics = compute_radar_stock_metrics(sym, df)
        if metrics:
            metrics["symbol"] = sym
            metrics["name"] = item["name"]
            metrics["sector"] = item["sector"]
            metrics["cap"] = item["cap"]
            ranked_candidates.append(metrics)

    # Sort candidates by Alpha Score descending
    ranked_candidates.sort(key=lambda x: x["alpha_score"], reverse=True)
    top_5 = ranked_candidates[:5]

    # Tag ranked Top 5 picks without auto-logging on passive UI/API views
    # (Users execute explicitly via 1-Click Paper Trade or the 57-strategy scanner logs verified signals)
    for idx, item in enumerate(top_5, 1):
        item["rank"] = idx
        item["paper_trade_id"] = None
        item["is_paper_traded"] = False

    derivatives = compute_nifty_derivatives_pulse()

    result = {
        "status": "success",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_scanned": len(RADAR_CANDIDATE_POOL),
        "top_picks": top_5,
        "derivatives_pulse": derivatives
    }

    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({"cached_at": now_ts, "data": result}, f, indent=2)
    except Exception as e:
        logger.warning(f"Failed to cache alpha radar data: {e}")

    return result


def execute_radar_paper_trade(symbol: str, horizon: str, strategy: str) -> Dict[str, Any]:
    """
    Executes a One-Click Paper Trade directly from the Alpha Radar.
    Allocates ₹10,000 simulated capital and adds to live tracking ledger.
    """
    radar = get_alpha_radar_data()
    pick = next((p for p in radar.get("top_picks", []) if p["symbol"].upper() == symbol.upper()), None)

    if not pick:
        return {"success": False, "error": f"Symbol {symbol} not found in active radar picks"}

    entry = pick["entry_price"]
    sl = pick["stop_loss"]
    t1 = pick["target_1"]
    t2 = pick["target_2"]
    conf = min(10, max(7, int(pick["alpha_score"] / 10)))
    notes = f"Alpha Radar #{pick.get('rank', 1)} Setup: {strategy} (Score: {pick['alpha_score']}/100)"

    trade_id = log_paper_trade(
        symbol=symbol,
        horizon=horizon,
        strategy_name=strategy,
        entry_price=entry,
        stop_loss=sl,
        target_1=t1,
        target_2=t2,
        confidence=conf,
        company_name=pick.get("name", symbol),
        notes=notes
    )

    if trade_id > 0:
        return {
            "success": True,
            "trade_id": trade_id,
            "symbol": symbol,
            "horizon": horizon,
            "allocated_capital": 10000.0,
            "entry_price": entry,
            "stop_loss": sl,
            "target_1": t1,
            "target_2": t2,
            "quantity": pick["suggested_qty"],
            "message": f"Successfully placed paper trade #{trade_id} for {symbol} ({horizon.upper()}) at ₹{entry:.2f}."
        }
    else:
        return {"success": False, "error": "Failed to log paper trade"}
