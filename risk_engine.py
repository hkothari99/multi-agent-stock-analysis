"""
Risk Engine & Risk Officer Veto Agent (#9).
Enforces:
1. Accurate Capital Budget Position Sizing & Tax Math:
   - Intraday (ORB): Speculative Business Income (Sec 43(5) - 30% slab rate), 0.025% STT (Sell only), ₹0 DP fee, 0.10% slippage.
   - Swing (Minervini / Delivery): Section 111A STCG (20%), 0.20% STT, flat ₹14.75 Dhan/CDSL DP fee, 0.25% slippage.
   - Plain 1-line ROI summary with zero mental math required.
2. Risk Filters:
   - Earnings Announcement Blackout (<48h)
   - Circuit Band & Liquidity Lock Check
   - ASM / GSM Surveillance Check
   - Sector Concentration Cap (Max 2 positions/sector)
   - Data Staleness Check (>20m delay during market hours)
3. Global Macro / War / Crude Oil / India VIX regime monitoring.
4. Pre-mortem analysis (top 3 failure modes).
5. Strict VETO power to downgrade or block trades with high uncertainty.
"""

import os
import math
import time
import threading
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Tuple, List, Optional
import yfinance as yf
from data_sources import fetch_google_news_rss, analyze_headline_sentiment
from fii_dii_tracker import get_fii_dii_summary
from market_breadth import get_market_breadth_score

logger = logging.getLogger("risk_engine")
_MACRO_CACHE_LOCK = threading.Lock()
_MACRO_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_MACRO_CACHE_TTL_SEC = 300

DEFAULT_TEST_CAPITAL = float(os.getenv("DEFAULT_CAPITAL_INR", "20000.0"))  # Default ₹20,000 capital
DEFAULT_RISK_PER_TRADE_PCT = 2.0  # Max 2% capital risk per trade (₹400 risk on ₹20,000)
FLAT_DP_FEE_INR = 14.75        # Dhan/CDSL flat DP fee (₹12.50 + 18% GST) on delivery sell
SLIPPAGE_INTRADAY_PCT = 0.10   # 0.10% intraday slippage
SLIPPAGE_SWING_PCT = 0.25      # 0.25% swing slippage
INTRADAY_TAX_SLAB_PCT = 30.0   # Speculative Business Income (Sec 43(5)) marginal slab rate
SWING_STCG_TAX_PCT = 20.0      # Section 111A Short-Term Capital Gains tax


def calculate_statutory_friction_and_tax(
    entry_price: float,
    exit_price: float,
    quantity: int,
    horizon: str = "swing"
) -> Tuple[float, float, float, float, float]:
    """
    Unified Single Source of Truth for Indian Statutory Taxes & Trading Friction (Finance Act 2024).
    Used consistently across Paper Trading, Backtesting, Risk Sizing, and Live Alerts.
    Returns:
        (gross_pnl, brokerage_friction, statutory_tax, dp_charge, net_pnl)
    """
    clean_entry = max(float(entry_price), 0.01)
    clean_exit = max(float(exit_price), 0.01)
    qty = max(int(quantity), 0)

    turnover = (clean_entry + clean_exit) * qty
    gross_pnl = round((clean_exit - clean_entry) * qty, 2)

    is_intraday = horizon.lower() in ("intraday", "orb", "0-1 day")

    if is_intraday:
        # Section 43(5): Speculative Business Income (30% marginal slab)
        # STT is 0.025% on sell side only, ₹0 DP fee, 0.10% slippage
        stt = round((clean_exit * qty) * 0.00025, 2)
        exchange_charges = round(turnover * 0.0003, 2)
        slippage = round(turnover * (SLIPPAGE_INTRADAY_PCT / 100.0), 2)
        friction = round(stt + exchange_charges + slippage, 2)
        dp_charge = 0.0

        taxable_profit = max(0.0, gross_pnl - friction)
        tax = round(taxable_profit * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
        net_pnl = round(gross_pnl - friction - tax, 2)
    else:
        # Swing / Delivery: Section 111A STCG (20%) + Flat ₹14.75 Dhan/CDSL DP fee on sell
        stt = round(turnover * 0.0010, 2)  # 0.10% buy + 0.10% sell = 0.20% roundtrip
        exchange_charges = round(turnover * 0.0003, 2)
        slippage = round(turnover * (SLIPPAGE_SWING_PCT / 100.0), 2)
        friction = round(stt + exchange_charges + slippage, 2)
        dp_charge = FLAT_DP_FEE_INR if qty > 0 else 0.0

        taxable_profit = max(0.0, gross_pnl - friction - dp_charge)
        tax = round(taxable_profit * (SWING_STCG_TAX_PCT / 100.0), 2)
        net_pnl = round(gross_pnl - friction - dp_charge - tax, 2)

    return gross_pnl, friction, tax, dp_charge, net_pnl


def calculate_position_size(
    entry: float,
    stop_loss: float,
    target_1: float,
    capital: float = DEFAULT_TEST_CAPITAL,
    risk_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
    symbol: str = "",
    horizon: str = "swing"
) -> Dict[str, Any]:
    """
    Budget-aware institutional position sizer with statutory tax & fee accuracy.
    - Intraday: Taxed as Speculative Business Income under Section 43(5) at 30% slab,
      0.025% STT on sell only, 0.10% slippage, ₹0 DP fee.
    - Swing / Delivery: Taxed under Section 111A at 20% STCG, 0.20% STT roundtrip,
      flat ₹14.75 Dhan/CDSL DP fee, 0.25% slippage.
    Produces a single-line summary without requiring any calculator.
    """
    clean_entry = max(entry, 0.01)
    clean_sl = max(stop_loss, 0.01)
    clean_t1 = max(target_1, clean_entry)

    risk_per_share = max(clean_entry - clean_sl, clean_entry * 0.005)
    max_capital_risk = capital * (risk_pct / 100.0)

    # 1. Theoretical risk-based share count
    risk_shares = math.floor(max_capital_risk / risk_per_share)

    # 2. Hard budget ceiling (never exceed user's available capital)
    cash_shares = math.floor(capital / clean_entry)

    # 3. Final shares (if affordable and >= 1, otherwise 1 test share if entry <= capital)
    if cash_shares >= 1:
        qty = max(1, min(risk_shares, cash_shares))
    else:
        qty = 0  # Share price exceeds total budget

    position_value = round(qty * clean_entry, 2)
    risk_inr = round(qty * risk_per_share, 2)
    gross_profit_inr = round(qty * (clean_t1 - clean_entry), 2)
    gross_return_pct = round(((clean_t1 - clean_entry) / clean_entry) * 100.0, 2)
    risk_to_reward = round((clean_t1 - clean_entry) / risk_per_share, 2) if risk_per_share > 0 else 1.8

    is_intraday = horizon.lower() in ("intraday", "orb", "0-1 day")

    if is_intraday:
        # Intraday: STT is 0.025% on sell only + Exchange/SEBI/GST ~0.03% on roundtrip
        roundtrip_val = position_value + (qty * clean_t1)
        stt_inr = round((qty * clean_t1) * 0.00025, 2)
        exchange_charges_inr = round(roundtrip_val * 0.0003, 2)
        statutory_charges_inr = round(stt_inr + exchange_charges_inr, 2)
        dp_charges_inr = 0.0  # Zero DP fee for intraday equity
        slippage_inr = round(roundtrip_val * (SLIPPAGE_INTRADAY_PCT / 100.0), 2)
        total_friction_inr = round(statutory_charges_inr + dp_charges_inr + slippage_inr, 2)

        net_gain_before_tax = max(0.0, round(gross_profit_inr - total_friction_inr, 2))
        # Speculative Business Income (30% marginal slab rate under Sec 43(5))
        tax_inr = round(net_gain_before_tax * (INTRADAY_TAX_SLAB_PCT / 100.0), 2)
        tax_regime_label = "30% Speculative Business Slab (Sec 43(5))"
    else:
        # Swing / Delivery: STT is 0.10% buy + 0.10% sell + Exchange/GST ~0.03% on roundtrip
        roundtrip_val = position_value + (qty * clean_t1)
        stt_inr = round(roundtrip_val * 0.0010, 2)
        exchange_charges_inr = round(roundtrip_val * 0.0003, 2)
        statutory_charges_inr = round(stt_inr + exchange_charges_inr, 2)
        # Flat Dhan/CDSL DP fee on delivery sell
        dp_charges_inr = FLAT_DP_FEE_INR if qty > 0 else 0.0
        slippage_inr = round(roundtrip_val * (SLIPPAGE_SWING_PCT / 100.0), 2)
        total_friction_inr = round(statutory_charges_inr + dp_charges_inr + slippage_inr, 2)

        net_gain_before_tax = max(0.0, round(gross_profit_inr - total_friction_inr, 2))
        # Section 111A STCG Tax = 20%
        tax_inr = round(net_gain_before_tax * (SWING_STCG_TAX_PCT / 100.0), 2)
        tax_regime_label = "20% STCG Tax (Sec 111A) + Flat ₹14.75 DP Fee"

    net_in_hand_inr = round(gross_profit_inr - total_friction_inr - tax_inr, 2)
    net_after_tax_pct = round((net_in_hand_inr / position_value) * 100.0, 2) if position_value > 0 else 0.0

    clean_sym = symbol.replace(".NS", "").replace(".BO", "")
    if qty > 0:
        summary_line = (
            f"💡 <b>₹{capital:,.0f} Budget Plan ({horizon.title()}):</b> Buy <b>{qty} shares</b> of {clean_sym} "
            f"@ ₹{clean_entry:,.2f} (Total: ₹{position_value:,.2f}) ➔ "
            f"Net in Hand (Post {tax_regime_label} & Slippage): <b>+₹{net_in_hand_inr:,.2f} (+{net_after_tax_pct}%)</b> "
            f"[Gross: +₹{gross_profit_inr:,.2f}, Tax: -₹{tax_inr:,.2f}, DP: ₹{dp_charges_inr:.2f}] | Max Risk: <b>₹{risk_inr:,.2f}</b>"
        )
    else:
        summary_line = (
            f"⚠️ <b>Budget Note:</b> 1 share of {clean_sym} (₹{clean_entry:,.2f}) "
            f"exceeds your ₹{capital:,.0f} test budget. Requires minimum capital of ₹{clean_entry:,.2f}."
        )

    ca_advisory = (
        "Statutory Note: Tax amounts are estimates under Finance Act 2024. "
        "Intraday equity is treated as Speculative Business Income (taxed at slab rates u/s 43(5)); "
        "Swing delivery is taxed as STCG u/s 111A (20%). Consult your Chartered Accountant for exact tax filing."
    )

    return {
        "capital": capital,
        "quantity": qty,
        "position_value": position_value,
        "risk_per_share": round(risk_per_share, 2),
        "total_risk_inr": risk_inr,
        "gross_profit_inr": gross_profit_inr,
        "expected_profit_inr": gross_profit_inr,
        "expected_return_pct": gross_return_pct,
        "statutory_charges_inr": statutory_charges_inr,
        "dp_charges_inr": dp_charges_inr,
        "slippage_inr": slippage_inr,
        "total_friction_inr": total_friction_inr,
        "tax_inr": tax_inr,
        "stcg_tax_inr": tax_inr,  # Backward compatibility key
        "tax_regime": tax_regime_label,
        "net_in_hand_inr": net_in_hand_inr,
        "net_after_tax_pct": net_after_tax_pct,
        "risk_reward_ratio": f"1 : {risk_to_reward}",
        "risk_to_reward": risk_to_reward,
        "affordable": qty > 0,
        "one_line_summary": summary_line,
        "ca_advisory": ca_advisory,
        "horizon": horizon
    }


def get_external_research_links(symbol: str) -> Dict[str, str]:
    """Generate direct deep links for external research platforms (TradingView, Screener, TickerTape, Moneycontrol, ScanX)."""
    clean = symbol.replace(".NS", "").replace(".BO", "").strip().upper()
    return {
        "tradingview": f"https://in.tradingview.com/chart/?symbol=NSE%3A{clean}",
        "screener": f"https://www.screener.in/company/{clean}/consolidated/",
        "tickertape": f"https://www.tickertape.in/stocks/{clean.lower()}-NSE",
        "moneycontrol": f"https://www.moneycontrol.com/stocks/cptmarket/compsearchnew.php?search_data={clean}",
        "scanx": f"https://scanx.trade/stock/{clean}",
        "dhan_tv": f"https://tv.dhan.co",
        "dhan_web": f"https://web.dhan.co"
    }


def is_market_hours_ist() -> bool:
    """Checks whether current time is within Indian NSE trading hours (09:15 to 15:30 IST Mon-Fri)."""
    now_utc = datetime.now(timezone.utc)
    ist = now_utc + timedelta(hours=5, minutes=30)
    # Weekday: Mon=0, Fri=4, Sat=5, Sun=6
    if ist.weekday() >= 5:
        return False
    market_open = ist.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = ist.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= ist <= market_close


def check_data_staleness(latest_candle_time: Optional[Any], max_delay_minutes: int = 20) -> Tuple[bool, int, str]:
    """
    Checks if live data feed is stale during market hours (delegates to risk.filters).
    Returns (is_stale, age_minutes, reason).
    """
    from risk.filters import check_data_staleness as _shared_staleness
    return _shared_staleness(latest_candle_time, max_delay_minutes=max_delay_minutes)


def check_earnings_blackout(
    symbol: str,
    info: Optional[Dict[str, Any]] = None,
    headlines: Optional[List[str]] = None
) -> Tuple[bool, str]:
    """
    Checks if quarterly results or board meeting are scheduled within 48 hours.
    Prevents buying into high-risk binary gap-down events.
    """
    info = info or {}
    headlines = headlines or []

    # Check info['earningsDate']
    earnings_dates = info.get("earningsDate") or info.get("earningsTimestamp")
    if earnings_dates:
        try:
            now = datetime.now(timezone.utc)
            if isinstance(earnings_dates, (list, tuple)) and len(earnings_dates) > 0:
                first_d = earnings_dates[0]
                if isinstance(first_d, (int, float)):
                    dt = datetime.fromtimestamp(first_d, tz=timezone.utc)
                else:
                    dt = datetime.fromisoformat(str(first_d))
                diff_hours = (dt - now).total_seconds() / 3600.0
                if 0 <= diff_hours <= 48:
                    return True, f"Earnings announcement in {int(diff_hours)} hours. Binary event risk."
        except Exception:
            pass

    # Check news headlines for keywords
    alert_keywords = ["q3 results", "q4 results", "q2 results", "q1 results", "quarterly results", "board meeting to consider financial", "financial results today", "board meeting on"]
    for h in headlines:
        h_low = h.lower()
        if any(kw in h_low for kw in alert_keywords):
            return True, f"Earnings / board meeting headline detected: '{h[:60]}...'. Binary event risk."

    return False, "No imminent earnings blackout detected."


def check_circuit_band(
    day_change_pct: float,
    day_high: float,
    day_low: float,
    live_price: float
) -> Tuple[bool, str]:
    """
    Checks if stock is locked in upper/lower circuit limit (5%, 10%, or 20%).
    Buying at upper circuit risks liquidity trap and instant mean reversion.
    """
    abs_chg = abs(day_change_pct)
    # Check if price reached standard NSE circuit bands
    near_circuit = (abs_chg >= 4.85 and abs_chg <= 5.15) or \
                   (abs_chg >= 9.80 and abs_chg <= 10.20) or \
                   (abs_chg >= 19.70 and abs_chg <= 20.20)

    # If high == low and volume locked
    flat_range = (day_high > 0 and day_low > 0 and abs(day_high - day_low) / day_high < 0.002)

    if near_circuit and flat_range:
        return True, f"Stock is locked in Circuit Band ({day_change_pct:+.2f}%). Trapped liquidity risk."
    if abs_chg >= 19.8:
        return True, f"Upper circuit reached ({day_change_pct:+.2f}%). Buying prohibited."

    return False, "Normal liquidity band."


def check_asm_gsm_status(symbol: str, info: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """
    Checks if the stock is under SEBI Additional Surveillance Measure (ASM)
    or Graded Surveillance Measure (GSM) with 100% margin requirements.
    """
    info = info or {}
    warning = info.get("exchangeNotice") or info.get("specialSurveillance") or ""
    if "ASM" in str(warning).upper() or "GSM" in str(warning).upper():
        return True, f"SEBI Surveillance List (ASM/GSM) active for {symbol}."
    return False, "Not on surveillance list."


def check_sector_concentration(
    sector: str,
    open_positions: List[Dict[str, Any]],
    max_per_sector: int = 2
) -> Tuple[bool, str]:
    """
    Ensures portfolio does not exceed maximum concurrent positions in any single sector.
    """
    if not sector or sector.lower() in ("unknown", "n/a", "other"):
        return False, "Sector unconstrained."

    same_sector_count = 0
    for p in open_positions:
        p_sec = p.get("sector") or p.get("notes", "")
        if sector.lower() in p_sec.lower():
            same_sector_count += 1

    if same_sector_count >= max_per_sector:
        return True, f"Sector concentration limit reached ({same_sector_count}/{max_per_sector} in {sector})."
    return False, f"Sector exposure safe ({same_sector_count}/{max_per_sector})."


def check_cost_friction_hurdle(
    sizing_dict: Dict[str, Any],
    max_friction_ratio: float = 0.35
) -> Tuple[bool, float, str]:
    """
    Cost friction hurdle (Zarattini et al. 2024 / QuantConnect):
    Rejects trades where roundtrip friction (slippage, STT, exchange, DP charges) + taxes
    exceed 35% of the expected gross profit.
    Returns (violates_hurdle, friction_ratio, reason).
    """
    gross_profit = float(sizing_dict.get("gross_profit_inr", sizing_dict.get("expected_profit_inr", 0.0)))
    total_friction = float(sizing_dict.get("total_friction_inr", 0.0))
    tax = float(sizing_dict.get("tax_inr", sizing_dict.get("stcg_tax_inr", 0.0)))
    total_cost = total_friction + tax

    if gross_profit <= 0.0:
        return True, 1.0, "Zero or negative expected profit. Trade rejected by cost hurdle."

    friction_ratio = round(total_cost / gross_profit, 4)
    if friction_ratio > max_friction_ratio:
        return (
            True,
            friction_ratio,
            f"Cost friction hurdle violated: Roundtrip costs & taxes (₹{total_cost:.2f}) consume {friction_ratio*100:.1f}% "
            f"of expected gross profit (₹{gross_profit:.2f}), exceeding the institutional {max_friction_ratio*100:.0f}% hurdle. Trade rejected."
        )

    return (
        False,
        friction_ratio,
        f"Cost friction within institutional threshold ({friction_ratio*100:.1f}% <= {max_friction_ratio*100:.0f}%)."
    )


def check_sebi_overtrading_cap(
    db_path: str = "signals.db",
    horizon: str = "intraday",
    max_daily: int = 2,
    max_weekly: int = 5
) -> Tuple[bool, str]:
    """
    SEBI Overtrading Safeguard (delegates to shared implementation in risk.hurdles):
    Enforces a strict cap of max 2 intraday trades per day and max 5 intraday trades per week.
    Returns (cap_exceeded, reason).
    """
    from risk.hurdles import check_sebi_overtrading_cap as _shared_sebi_cap
    return _shared_sebi_cap(
        db_path=db_path,
        horizon=horizon,
        max_daily=max_daily,
        max_weekly=max_weekly,
    )


def get_global_macro_and_market_regime(force_refresh: bool = False) -> Dict[str, Any]:
    """
    Pulls live macro indicators with 5-minute TTL cache (Angel One AMXIDX first):
    - India VIX (^INDIAVIX) -> Angel One AMXIDX primary, yfinance fallback
    - Nifty 50 vs 200-DMA (^NSEI) -> Angel One AMXIDX primary, yfinance fallback
    - Brent Crude Oil (BZ=F) -> yfinance external commodity feed
    - World news & war/geopolitical sentiment + FII/DII + NSE Market Breadth
    """
    now_ts = time.time()
    if not force_refresh:
        with _MACRO_CACHE_LOCK:
            if _MACRO_CACHE["data"] is not None and (now_ts - _MACRO_CACHE["ts"]) < _MACRO_CACHE_TTL_SEC:
                return dict(_MACRO_CACHE["data"])

    vix = 14.2
    crude = 74.5
    nifty_trend = "NEUTRAL"
    nifty_vs_200dma = 0.0
    vix_source = "FALLBACK"
    nifty_source = "FALLBACK"

    try:
        from angel_data_client import fetch_ohlcv_angel_first
        h_vix = fetch_ohlcv_angel_first("^INDIAVIX", days=15, interval="ONE_DAY")
        if h_vix is not None and not h_vix.empty:
            vix = round(float(h_vix["Close"].iloc[-1]), 2)
            vix_source = "ANGEL_ONE" if len(h_vix) > 0 else "FALLBACK"
    except Exception as e_vix:
        logger.debug(f"VIX fetch failed (using fallback): {e_vix}")

    try:
        t_oil = yf.Ticker("BZ=F")
        h_oil = t_oil.history(period="5d")
        if not h_oil.empty:
            crude = round(float(h_oil["Close"].iloc[-1]), 2)
    except Exception as e_oil:
        logger.debug(f"Crude BZ=F fetch failed (using fallback): {e_oil}")

    try:
        from angel_data_client import fetch_ohlcv_angel_first
        h_nifty = fetch_ohlcv_angel_first("^NSEI", days=260, interval="ONE_DAY")
        if h_nifty is not None and not h_nifty.empty and len(h_nifty) >= 50:
            last_nifty = float(h_nifty["Close"].iloc[-1])
            sma_200 = float(h_nifty["Close"].tail(200).mean()) if len(h_nifty) >= 200 else float(h_nifty["Close"].mean())
            nifty_vs_200dma = round(((last_nifty - sma_200) / sma_200) * 100.0, 2)
            nifty_trend = "BULLISH" if nifty_vs_200dma > 0 else "BEARISH"
            nifty_source = "ANGEL_ONE"
    except Exception as e_nf:
        logger.debug(f"Nifty macro fetch failed (using fallback): {e_nf}")

    # Global World Media & Geopolitics Sentiment
    world_news = fetch_google_news_rss("crude oil OR war tensions OR middle east OR Indian stock market", limit=5)
    pos = sum(1 for n in world_news if n.get("sentiment") == "positive")
    neg = sum(1 for n in world_news if n.get("sentiment") == "negative")

    # Institutional Money Flow (FII / DII) & NSE Market Breadth
    try:
        fii_dii_data = get_fii_dii_summary()
    except Exception:
        fii_dii_data = {}

    try:
        breadth_data = get_market_breadth_score()
    except Exception:
        breadth_data = {}

    macro_tone = "Positive / Stable" if pos > neg else ("Elevated Tension / Risk Off" if neg > pos else "Neutral")
    regime = "NORMAL"
    regime_warning = None

    if vix >= 22.0:
        regime = "CASH MODE"
        regime_warning = f"India VIX elevated at {vix} (High Volatility Regime). Capital preservation active."
    elif crude >= 90.0:
        regime = "CRUDE ALERT"
        regime_warning = f"Brent Crude elevated at ${crude}/bbl. Inflation & margin pressure risk on Indian equities."
    elif nifty_vs_200dma < -2.0:
        regime = "CASH MODE"
        regime_warning = f"Nifty 50 below 200-DMA ({nifty_vs_200dma}%). Downward macroeconomic trend."
    elif breadth_data.get("is_hostile", False):
        regime = "CASH MODE"
        regime_warning = f"NSE Market Breadth Hostile ({breadth_data.get('composite_score')}/100). {breadth_data.get('description')}"

    result = {
        "india_vix": vix,
        "crude_oil_usd": crude,
        "nifty_vs_200dma_pct": nifty_vs_200dma,
        "nifty_trend": nifty_trend,
        "vix_source": vix_source,
        "nifty_source": nifty_source,
        "macro_degraded": (vix_source == "FALLBACK" and nifty_source == "FALLBACK"),
        "global_macro_tone": macro_tone,
        "regime": regime,
        "regime_warning": regime_warning,
        "fii_dii": fii_dii_data,
        "market_breadth": breadth_data,
        "world_headlines": [n.get("title") for n in world_news[:3]]
    }
    with _MACRO_CACHE_LOCK:
        _MACRO_CACHE["ts"] = now_ts
        _MACRO_CACHE["data"] = dict(result)
    return result


def triage_macro_regime_v4(
    index_close: float,
    index_ema50: float,
    index_sma200: float,
    index_ema20: Optional[float] = None,
    sma200_slope: str = "rising"
) -> Dict[str, Any]:
    """
    Macro Market Regime Triage per System Architecture v4:
    - Bull Market: Index > 50 EMA AND Rising 200 EMA -> Deploy Breakout, VCP, CRS, High Delivery, 3 Green Lights.
    - Choppy / Range-Bound: Index crisscrossing 20/50 EMAs -> Deploy 20 EMA Support (Trend Short), 44 SMA, Shakeout/Bear Trap; Avoid ATH breakouts.
    - Bear Market: Index < 200 EMA AND Falling 50 EMA -> Deploy Short Swings via SLBM/Futures, 2-Week Inside Bar Fakeouts, Capital Preservation.
    """
    index_ema20 = index_ema20 or index_ema50
    is_rising_200 = ("ris" in sma200_slope.lower() or "up" in sma200_slope.lower())

    if index_close > index_ema50 and (index_close > index_sma200 or is_rising_200):
        regime = "BULL_MARKET"
        eligible_strategies = [
            "Breakout", "Minervini VCP", "ScanX CRS Momentum", "3:15 PM Delivery",
            "BullTrack 3 Green Lights", "Thakkar Trend Breakout", "Himanshu Market Leaders"
        ]
        guidance = "Deploy Breakout, VCP, Relative Strength (CRS), 3 Green Lights, and High Delivery setups."
    elif index_close < index_sma200 and index_ema50 < index_sma200:
        regime = "BEAR_MARKET"
        eligible_strategies = [
            "Trend Short (20 EMA)", "SLBM / Futures Short", "2-Week Inside Bar Fakeout",
            "Capital Preservation"
        ]
        guidance = "Deploy Short Swings via SLBM/Futures, 2-Week Inside Bar Fakeouts, or Preserve Cash."
    else:
        regime = "CHOPPY_RANGE_BOUND"
        eligible_strategies = [
            "Trend Short (20 EMA)", "44 SMA Pullback", "Weekly Support Retest Dry-Up",
            "MTF Crowd Trap & MSS", "Shakeout Reclaim"
        ]
        guidance = "Deploy Pullback, Shakeout / Bear Trap, 44 SMA, and 20 EMA Support ('Trend Short') setups; avoid ATH breakouts."

    return {
        "regime": regime,
        "eligible_strategies": eligible_strategies,
        "guidance": guidance,
        "index_close": index_close,
        "index_ema50": index_ema50,
        "index_sma200": index_sma200
    }


def check_portfolio_heat_v4(
    open_positions: List[Dict[str, Any]],
    candidate_risk_inr: float,
    account_capital: float,
    max_heat_pct: float = 4.0
) -> Tuple[bool, float, str]:
    """
    Max Portfolio Heat Safeguard (v4):
    Total open risk across all active swing trades MUST NOT exceed 4.0% of total account equity.
    """
    open_risk_inr = sum(float(p.get("total_risk_inr", 0.0) or p.get("risk_inr", 0.0)) for p in open_positions)
    total_projected_risk = open_risk_inr + candidate_risk_inr
    total_heat_pct = round((total_projected_risk / max(account_capital, 1.0)) * 100.0, 2)

    if total_heat_pct > max_heat_pct:
        return False, total_heat_pct, (
            f"Portfolio Heat Exceeded: Active risk {total_heat_pct:.2f}% exceeds the 4.0% maximum risk cap. "
            f"Active Risk: ₹{open_risk_inr:,.2f}, New Risk: ₹{candidate_risk_inr:,.2f}, Capital: ₹{account_capital:,.2f}."
        )
    return True, total_heat_pct, f"Portfolio Heat within limits: {total_heat_pct:.2f}% <= {max_heat_pct:.1f}%."


def check_execution_kill_switch_v4(
    daily_drawdown_pct: float,
    total_drawdown_pct: float
) -> Tuple[bool, str]:
    """
    Execution Kill-Switch Safeguard (v4):
    Halt all trading bot operations if daily portfolio drawdown reaches 3.0%
    or overall account drawdown reaches 10.0%.
    """
    if daily_drawdown_pct >= 3.0:
        return True, f"KILL-SWITCH ACTIVATED: Daily Drawdown {daily_drawdown_pct:.2f}% reached/exceeded 3.0% limit. Trading halted."
    if total_drawdown_pct >= 10.0:
        return True, f"KILL-SWITCH ACTIVATED: Maximum Account Drawdown {total_drawdown_pct:.2f}% reached/exceeded 10.0% limit. Trading halted."
    return False, "Kill-switch dormant: Drawdown levels within acceptable risk tolerance."


def risk_officer_evaluation(
    evidence: Dict[str, Any],
    eval_result: Dict[str, Any],
    macro_data: Optional[Dict[str, Any]] = None,
    open_positions: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """
    Agent #9: Institutional Risk Officer (Gatekeeper).
    Primary mission: Find reasons NOT to trade.
    - Pre-Mortem: 3 precise reasons this trade could fail within 15 days.
    - Risk Filters: Earnings blackout, Circuit bands, Sector limits, Staleness.
    - Strategy Separation: Evaluates Minervini Swing independent of SMC intraday patterns.
    - Veto power: Can veto a BUY verdict down to WATCH or AVOID.
    - High Conviction Verification: 10/10 confidence certification checkpoint.
    """
    if not macro_data:
        macro_data = get_global_macro_and_market_regime()

    open_positions = open_positions or []
    price = evidence.get("price", {})
    technicals = evidence.get("technicals", {})
    scores = eval_result.get("scores", {})
    verdict_dict = eval_result.get("verdict", {})
    symbol = evidence.get("symbol", "")
    sector = evidence.get("profile", {}).get("sector", "Unknown")

    bull_score = scores.get("bull", {}).get("score", 50)
    bear_score = scores.get("bear", {}).get("score", 50)
    proposed_verdict = verdict_dict.get("verdict", "WATCH")
    confidence = verdict_dict.get("confidence", 5)

    rvol = float(technicals.get("rvol") or 1.0)
    pos_52w = float(evidence.get("range_52w", {}).get("position_pct") or 50.0)
    day_chg = float(price.get("day_change_pct") or 0.0)
    live_p = float(price.get("live") or 100.0)
    day_high = float(price.get("day_high") or live_p)
    day_low = float(price.get("day_low") or live_p)

    # 1. Pre-Mortem Analysis: Top 3 realistic failure modes
    failure_reasons = []

    # Failure Mode 1: Technical & Volume exhaust
    if rvol < 1.2:
        failure_reasons.append(f"Volume participation is light ({rvol}x avg). Lack of institutional sponsorship could lead to fake breakout.")
    elif day_chg > 5.0:
        failure_reasons.append(f"Stock has already surged {day_chg:+.2f}% today; high probability of intraday profit booking.")
    else:
        failure_reasons.append("Overhead supply near 52-week swing resistance could stall upward momentum.")

    # Failure Mode 2: Macro / Sectoral / Crude headwind
    crude = macro_data.get("crude_oil_usd", 75.0)
    vix = macro_data.get("india_vix", 14.0)
    if crude > 80.0:
        failure_reasons.append(f"Elevated Brent crude (${crude}/bbl) creates input cost pressure and potential margin compression.")
    elif vix > 16.0:
        failure_reasons.append(f"India VIX at {vix} creates wider intraday swings and higher risk of stop-loss hunt.")
    else:
        failure_reasons.append("Broader market sector rotation could trigger temporary pullbacks to 20-day SMA.")

    # Failure Mode 3: Valuation / Earnings gap risk
    upside = evidence.get("analyst", {}).get("upside_pct")
    if upside is not None and upside < 5.0:
        failure_reasons.append(f"Consensus analyst upside is narrow ({upside}%); risk/reward is skewed toward downside.")
    else:
        failure_reasons.append("Unexpected corporate announcements or regulatory scrutiny could trigger gap-down open.")

    # 2. Risk Filters Execution
    veto_applied = False
    veto_reason = None
    final_verdict = proposed_verdict
    final_confidence = confidence

    # Filter A: Earnings Blackout Check
    raw_news = evidence.get("news", {})
    if isinstance(raw_news, dict):
        raw_items = raw_news.get("items") or raw_news.get("recent") or []
    elif isinstance(raw_news, list):
        raw_items = raw_news
    else:
        raw_items = []
    news_titles = [
        item.get("title", "") if isinstance(item, dict) else str(item)
        for item in raw_items
    ]
    is_earnings_blackout, earnings_msg = check_earnings_blackout(symbol, info=evidence.get("fundamentals"), headlines=news_titles)
    if is_earnings_blackout and proposed_verdict == "BUY":
        veto_applied = True
        veto_reason = f"VETO: {earnings_msg}"
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # Filter B: Circuit Band / Liquidity Trap Check & ASM/GSM Surveillance
    is_circuit_locked, circuit_msg = check_circuit_band(day_chg, day_high, day_low, live_p)
    if is_circuit_locked and proposed_verdict == "BUY":
        veto_applied = True
        veto_reason = f"VETO: {circuit_msg}"
        final_verdict = "AVOID"
        final_confidence = min(final_confidence, 4)

    is_surveillance, surv_msg = check_asm_gsm_status(symbol, info=evidence.get("fundamentals"))
    if is_surveillance and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: {surv_msg}"
        final_verdict = "AVOID"
        final_confidence = min(final_confidence, 4)

    # Filter C: Sector Concentration Cap (Max 2 positions/sector)
    is_sector_overload, sector_msg = check_sector_concentration(sector, open_positions, max_per_sector=2)
    if is_sector_overload and proposed_verdict == "BUY":
        veto_applied = True
        veto_reason = f"VETO: {sector_msg}"
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 6)

    # Filter D: Data Staleness Check
    last_candle_time = evidence.get("data_timestamp")
    is_stale, staleness_min, stale_msg = check_data_staleness(last_candle_time, max_delay_minutes=20)
    if is_stale and proposed_verdict == "BUY":
        veto_applied = True
        veto_reason = f"VETO: {stale_msg}"
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # Filter E: Macro Cash Mode (only downgrade BUY, never upgrade AVOID)
    if macro_data.get("regime") == "CASH MODE" and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: Market regime is in CASH MODE ({macro_data.get('regime_warning')})."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # Filter F: Agent Disagreement / Uncertainty
    disagreement = abs(bull_score - bear_score)
    is_high_uncertainty = (bull_score > 60 and bear_score > 40) or (disagreement < 15)
    if is_high_uncertainty and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = "VETO: High disagreement between Bull and Bear panels. Conviction not unanimous."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 6)

    # Filter G: Volume Participation
    if rvol < 1.0 and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: Volume below average ({rvol}x). Institutional buying not verified."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 6)

    # Filter H: Cost Friction Hurdle (Roundtrip friction & tax > 35% of gross profit)
    levels = eval_result.get("horizons", {}).get("swing", {}).get("levels") or eval_result.get("horizons", {}).get("intraday", {}).get("levels")
    friction_hurdle_violated = False
    friction_hurdle_ratio = 0.0
    if levels and proposed_verdict == "BUY":
        entry_lvl = float(levels.get("entry", live_p))
        sl_lvl = float(levels.get("stop_loss", live_p * 0.96))
        t1_lvl = float(levels.get("target_1", live_p * 1.05))
        sizing_sample = calculate_position_size(entry_lvl, sl_lvl, t1_lvl, capital=DEFAULT_TEST_CAPITAL, horizon="swing", symbol=symbol)
        hurdle_violated, f_ratio, f_msg = check_cost_friction_hurdle(sizing_sample, max_friction_ratio=0.35)
        friction_hurdle_violated = hurdle_violated
        friction_hurdle_ratio = f_ratio
        if hurdle_violated and not veto_applied:
            veto_applied = True
            veto_reason = f"VETO: {f_msg}"
            final_verdict = "WATCH"
            final_confidence = min(final_confidence, 5)

    # Filter I: NSE Market Breadth Hostile Check
    breadth_info = macro_data.get("market_breadth", {})
    if breadth_info.get("is_hostile", False) and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: Market Breadth Hostile ({breadth_info.get('composite_score')}/100 - {breadth_info.get('description')})."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # Filter J: Institutional Liquidity Drain Check
    fii_dii_info = macro_data.get("fii_dii", {})
    if fii_dii_info.get("sentiment") == "AGGRESSIVE DISTRIBUTION" and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: Institutional liquidity drain ({fii_dii_info.get('verdict')})."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # Filter K: Social Retail Trap vs Smart Money Exit Check
    social_data = macro_data.get("social_divergence", {})
    if social_data.get("bias") == "AVOID_TRAP" and proposed_verdict == "BUY" and not veto_applied:
        veto_applied = True
        veto_reason = f"VETO: Social Retail Trap ({social_data.get('explanation')})."
        final_verdict = "WATCH"
        final_confidence = min(final_confidence, 5)

    # 3. Strategy Separation & 10/10 Conviction Check
    # (Note: SMC is de-weighted from Minervini swing trades; swing conviction relies on Stage 2 momentum)
    is_10_out_of_10 = (
        not veto_applied and
        final_verdict == "BUY" and
        rvol >= 1.4 and
        pos_52w >= 65.0 and
        macro_data.get("india_vix", 15.0) < 18.0 and
        bull_score >= 70
    )

    if is_10_out_of_10:
        final_confidence = 10
        certification = "PASSED: UNANIMOUS 10/10 INSTITUTIONAL CONVICTION"
    elif final_verdict == "BUY" and not veto_applied:
        final_confidence = max(8, final_confidence)
        certification = f"APPROVED: HIGH CONVICTION ({final_confidence}/10)"
    else:
        certification = f"CAUTION: {veto_reason or 'Risk profile requires patience'}"

    return {
        "veto_applied": veto_applied,
        "veto_reason": veto_reason,
        "original_verdict": proposed_verdict,
        "final_verdict": final_verdict,
        "final_confidence": final_confidence,
        "certification": certification,
        "agent_disagreement_score": disagreement,
        "is_high_uncertainty": is_high_uncertainty,
        "pre_mortem_failure_modes": failure_reasons[:3],
        "macro_context": macro_data,
        "risk_filters": {
            "earnings_blackout": is_earnings_blackout,
            "circuit_locked": is_circuit_locked,
            "sector_overload": is_sector_overload,
            "data_stale": is_stale,
            "staleness_minutes": staleness_min,
            "cost_friction_violated": friction_hurdle_violated,
            "cost_friction_ratio": friction_hurdle_ratio
        }
    }
