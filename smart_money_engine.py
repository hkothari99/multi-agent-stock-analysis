"""
Smart Money Concepts (SMC) & Institutional Market Structure Engine
==================================================================
Ported from Sanjeev's Market-Lab (sm/smc.py, sm/structure.py).
Integrates:
- Fractal Pivot Detection (Highs/Lows, HH/HL/LH/LL labeling).
- Market Structure Events: Break of Structure (BOS) & Change of Character (CHoCH).
- Institutional Order Blocks (Bullish & Bearish, tested/untested status, distance %).
- Fair Value Gaps (FVGs: 3-candle imbalance gaps, filled/unfilled).
- Liquidity Sweeps: Previous Day High (PDH), Previous Day Low (PDL), Opening Range.
- Support & Resistance Clustering within 0.5x ATR.
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import yfinance as yf

logger = logging.getLogger("smart_money_engine")


def _calc_atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - pc).abs(),
        (df["Low"] - pc).abs()
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False).mean()


def _calc_swings(df: pd.DataFrame, n: int = 2) -> pd.DataFrame:
    """Fractal pivots: High higher than n bars each side (and mirror for lows)."""
    h = df["High"].values
    l = df["Low"].values
    times = df.index
    out = []
    total = len(df)
    for i in range(n, total - n):
        if h[i] == np.max(h[i - n:i + n + 1]):
            out.append({"time": times[i], "kind": "H", "price": float(h[i]), "confirmed_at": times[min(i + n, total - 1)]})
        if l[i] == np.min(l[i - n:i + n + 1]):
            out.append({"time": times[i], "kind": "L", "price": float(l[i]), "confirmed_at": times[min(i + n, total - 1)]})
    return pd.DataFrame(out) if out else pd.DataFrame(columns=["time", "kind", "price", "confirmed_at"])


def _structure_events(df: pd.DataFrame, sw: pd.DataFrame) -> Tuple[List[Dict[str, Any]], int]:
    """Detects Break of Structure (BOS) and Change of Character (CHoCH)."""
    if sw.empty:
        return [], 0
    events, trend = [], 0
    hi = lo = None
    used_hi = used_lo = None
    sw = sw.sort_values("confirmed_at")
    j = 0
    times = df.index
    closes = df["Close"].values

    for i, t in enumerate(times):
        while j < len(sw) and sw["confirmed_at"].iloc[j] <= t:
            r = sw.iloc[j]
            if r["kind"] == "H":
                hi = r
            else:
                lo = r
            j += 1
        c = float(closes[i])
        if hi is not None and c > hi["price"] and used_hi != hi["time"]:
            events.append({
                "time": str(t),
                "type": "CHoCH" if trend < 0 else "BOS",
                "dir": "bull",
                "level": round(float(hi["price"]), 2)
            })
            trend, used_hi = 1, hi["time"]
        elif lo is not None and c < lo["price"] and used_lo != lo["time"]:
            events.append({
                "time": str(t),
                "type": "CHoCH" if trend > 0 else "BOS",
                "dir": "bear",
                "level": round(float(lo["price"]), 2)
            })
            trend, used_lo = -1, lo["time"]
    return events, trend


def _calc_fvgs(df: pd.DataFrame, lookback: int = 150) -> List[Dict[str, Any]]:
    """Three-candle Fair Value Gaps with filled/unfilled tracking."""
    d = df.iloc[-lookback:] if len(df) > lookback else df
    h, l, c = d["High"].values, d["Low"].values, d["Close"].values
    times = d.index
    out = []
    for i in range(2, len(d)):
        if l[i] > h[i - 2]:  # Bullish FVG
            out.append({"dir": "bull", "lo": float(h[i - 2]), "hi": float(l[i]), "i": i, "time": str(times[i])})
        elif h[i] < l[i - 2]:  # Bearish FVG
            out.append({"dir": "bear", "lo": float(h[i]), "hi": float(l[i - 2]), "i": i, "time": str(times[i])})

    last_p = float(c[-1])
    for g in out:
        after = slice(g["i"] + 1, len(d))
        lo_after, hi_after = l[after], h[after]
        if g["dir"] == "bull":
            g["touched"] = bool((lo_after <= g["hi"]).any()) if len(lo_after) else False
            g["filled"] = bool((lo_after <= g["lo"]).any()) if len(lo_after) else False
        else:
            g["touched"] = bool((hi_after >= g["lo"]).any()) if len(hi_after) else False
            g["filled"] = bool((hi_after >= g["hi"]).any()) if len(hi_after) else False
        g["status"] = "filled" if g["filled"] else ("touched" if g["touched"] else "untouched")
        g["dist_pct"] = round(((g["lo"] - last_p) / last_p) * 100.0, 2)
    return [g for g in out if not g["filled"]]


def _calc_order_blocks(df: pd.DataFrame, events: List[Dict[str, Any]], lookback: int = 150) -> List[Dict[str, Any]]:
    """Identifies the origin order block (last opposite-color candle before an impulsive BOS/CHoCH break)."""
    d = df.iloc[-lookback:] if len(df) > lookback else df
    o, h, l, c = d["Open"].values, d["High"].values, d["Low"].values, d["Close"].values
    times = [str(t) for t in d.index]
    time_map = {t: idx for idx, t in enumerate(times)}

    out = []
    last_p = float(c[-1])
    for e in events:
        k = time_map.get(e["time"])
        if k is None:
            continue
        is_bull = (e["dir"] == "bull")
        j = None
        for m in range(k - 1, max(k - 12, 0), -1):
            if (c[m] < o[m]) if is_bull else (c[m] > o[m]):
                j = m
                break
        if j is None:
            continue
        ob = {
            "dir": "bull" if is_bull else "bear",
            "lo": round(float(l[j]), 2),
            "hi": round(float(h[j]), 2),
            "time": times[j],
            "formed_at": times[k],
            "type": e["type"]
        }
        after = slice(k + 1, len(d))
        if is_bull:
            ob["tested"] = bool((l[after] <= ob["hi"]).any()) if len(l[after]) else False
            ob["broken"] = bool((c[after] < ob["lo"]).any()) if len(c[after]) else False
        else:
            ob["tested"] = bool((h[after] >= ob["lo"]).any()) if len(h[after]) else False
            ob["broken"] = bool((c[after] > ob["hi"]).any()) if len(c[after]) else False

        ob["dist_pct"] = round(((ob["hi"] - last_p) / last_p) * 100.0, 2)
        if not ob["broken"]:
            out.append(ob)
    return out


def _calc_liquidity(df: pd.DataFrame) -> Dict[str, Any]:
    """Calculates Previous Day High/Low liquidity sweeps and intraday ranges."""
    if len(df) < 2:
        return {}
    prev_bar = df.iloc[-2]
    curr_bar = df.iloc[-1]
    pdh = float(prev_bar["High"])
    pdl = float(prev_bar["Low"])
    pdc = float(prev_bar["Close"])

    curr_h = float(curr_bar["High"])
    curr_l = float(curr_bar["Low"])
    curr_c = float(curr_bar["Close"])

    swept_pdh = bool(curr_h > pdh and curr_c < pdh)
    swept_pdl = bool(curr_l < pdl and curr_c > pdl)

    return {
        "pdh": round(pdh, 2),
        "pdl": round(pdl, 2),
        "pdc": round(pdc, 2),
        "curr_high": round(curr_h, 2),
        "curr_low": round(curr_l, 2),
        "swept_pdh": swept_pdh,
        "swept_pdl": swept_pdl,
        "sweep_signal": "BULLISH_SWEEP_PDL" if swept_pdl else ("BEARISH_SWEEP_PDH" if swept_pdh else "NONE")
    }


def analyze_smart_money(symbol: str, period: str = "6mo", interval: str = "1d") -> Dict[str, Any]:
    """
    Main entry point for Institutional Smart Money Concepts (SMC) Analysis.
    Evaluates market structure bias, swings, order blocks, fair value gaps, and liquidity sweeps.
    """
    clean_sym = symbol.strip().upper()
    ticker_sym = clean_sym if ("." in clean_sym or clean_sym.startswith("^")) else f"{clean_sym}.NS"

    try:
        from angel_data_client import fetch_ohlcv_angel_first
        days_map = {"1mo": 35, "3mo": 95, "6mo": 190, "1y": 365, "2y": 730}
        hist = fetch_ohlcv_angel_first(ticker_sym, days=days_map.get(period, 190), interval="ONE_DAY" if interval == "1d" else "FIFTEEN_MINUTE")
        if hist is None or hist.empty or len(hist) < 30:
            t = yf.Ticker(ticker_sym)
            hist = t.history(period=period, interval=interval)
        if hist is None or hist.empty or len(hist) < 30:
            return {"status": "error", "message": f"Insufficient data for {symbol}"}

        atr_series = _calc_atr(hist)
        hist["atr"] = atr_series

        swings_df = _calc_swings(hist, n=2)
        events, trend = _structure_events(hist, swings_df)
        fvgs = _calc_fvgs(hist)
        obs = _calc_order_blocks(hist, events)
        liq = _calc_liquidity(hist)

        last_p = float(hist["Close"].iloc[-1])
        bias = "BULLISH" if trend > 0 else ("BEARISH" if trend < 0 else "NEUTRAL")

        # Sort Order Blocks and FVGs by proximity to current market price
        obs_sorted = sorted(obs, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - last_p))[:4]
        fvgs_sorted = sorted(fvgs, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - last_p))[:4]

        # Recent structure break event
        last_event = events[-1] if events else None

        return {
            "status": "success",
            "symbol": clean_sym,
            "period": period,
            "interval": interval,
            "current_price": round(last_p, 2),
            "atr_14": round(float(atr_series.iloc[-1]), 2),
            "bias": bias,
            "last_structure_event": last_event,
            "total_structure_breaks": len(events),
            "liquidity": liq,
            "order_blocks": obs_sorted,
            "fair_value_gaps": fvgs_sorted,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        logger.error(f"Error analyzing SMC for {symbol}: {e}")
        return {"status": "error", "message": str(e)}
