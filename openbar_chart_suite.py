"""
OpenBar Chart Suite, Pine Script v6 Exporter & Desktop Loopback Bridge for NSE Equities.
=======================================================================================
Ports the highest-value technical & charting primitives from `margbug01/OpenBar`:
  1. VPVR (`compute_vpvr`): Visible Range Volume Profile (POC, 70% VAH/VAL, Up/Down split)
  2. Anchored VWAP (`compute_anchored_vwap`): Cumulative VWAP + Welford weighted ±1σ bands
  3. Chart Types (`compute_heikin_ashi`, `compute_renko` with ATR(14) auto-brick)
  4. Linear Regression Channel (`compute_linreg_channel` with OLS bands & Pearson R²)
  5. RSI Divergence Detector (`detect_rsi_divergences` for Bullish & Bearish pivot divergences)
  6. Multi-Symbol % Compare (`compare_multi_symbols_pct`)
  7. Pine Script v6 Generator (`generate_pine_script` + local `%APPDATA%\\OpenBar\\indicators` sync)
  8. Loopback Desktop Bridge (`OpenBarBridgeClient` for `http://127.0.0.1:19836` agent API)
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import numpy as np
import pandas as pd
import requests

logger = logging.getLogger("openbar_chart_suite")


def _finite(v: Any, digits: int = 2) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
        return round(f, digits) if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _extract_dates_and_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize DataFrame index/columns cleanly into Date, Open, High, Low, Close, Volume."""
    work = df.copy()
    if not isinstance(work.index, pd.RangeIndex):
        work = work.reset_index()
    date_col = "Date" if "Date" in work.columns else ("Datetime" if "Datetime" in work.columns else work.columns[0])
    out = pd.DataFrame({
        "time": [str(x)[:10] for x in work[date_col]],
        "open": pd.to_numeric(work["Open"], errors="coerce"),
        "high": pd.to_numeric(work["High"], errors="coerce"),
        "low": pd.to_numeric(work["Low"], errors="coerce"),
        "close": pd.to_numeric(work["Close"], errors="coerce"),
        "volume": pd.to_numeric(work["Volume"], errors="coerce").fillna(0.0) if "Volume" in work.columns else 0.0,
    }).dropna(subset=["open", "high", "low", "close"])
    return out.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 1. Visible Range Volume Profile (ported from OpenBar/work/vpvr.go)
# ---------------------------------------------------------------------------

def compute_vpvr(df: pd.DataFrame, rows: int = 24, va_pct: float = 70.0) -> Dict[str, Any]:
    """Divide [minL, maxH] into `rows` equal price bins, allocate bar volume across [L, H],
    locate Point of Control (POC), and expand 70% Value Area (VAH/VAL)."""
    bars = _extract_dates_and_ohlcv(df)
    if bars.empty or rows <= 0:
        return {"available": False, "bins": []}

    va_pct = min(max(float(va_pct), 0.0), 100.0)
    min_l = float(bars["low"].min())
    max_h = float(bars["high"].max())
    if not math.isfinite(min_l) or not math.isfinite(max_h) or min_l >= max_h:
        return {"available": False, "bins": []}

    step = (max_h - min_l) / float(rows)
    bins = []
    for i in range(rows):
        lo = min_l if i == 0 else bins[i - 1]["hi"]
        hi = max_h if i == rows - 1 else (min_l + float(i + 1) * step)
        bins.append({"lo": lo, "hi": hi, "up": 0.0, "down": 0.0, "total": 0.0})

    for row in bars.itertuples(index=False):
        v = float(row.volume)
        if v <= 0 or not math.isfinite(v):
            continue
        is_up = row.close >= row.open
        side = "up" if is_up else "down"
        if row.high <= row.low:
            idx = min(max(int(math.floor((row.close - min_l) / step)), 0), rows - 1)
            bins[idx][side] += v
            continue
        i0 = min(max(int(math.floor((row.low - min_l) / step)), 0), rows - 1)
        i1 = min(max(int(math.floor((row.high - min_l) / step)), 0), rows - 1)
        if i0 == i1:
            bins[i0][side] += v
            continue
        span = float(row.high - row.low)
        for k in range(i0, i1 + 1):
            overlap = min(float(row.high), bins[k]["hi"]) - max(float(row.low), bins[k]["lo"])
            if overlap > 0:
                bins[k][side] += v * (overlap / span)

    total_vol = 0.0
    max_vol = -1.0
    poc_idx = 0
    mid_idx = (rows - 1) / 2.0
    for i, b in enumerate(bins):
        b["total"] = b["up"] + b["down"]
        total_vol += b["total"]
        if b["total"] > max_vol or (b["total"] == max_vol and abs(i - mid_idx) < abs(poc_idx - mid_idx)):
            max_vol = b["total"]
            poc_idx = i

    if total_vol <= 0:
        return {"available": False, "bins": []}

    lo_idx = poc_idx
    hi_idx = poc_idx
    acc = bins[poc_idx]["total"]
    target = total_vol * (va_pct / 100.0)
    while acc < target and (lo_idx > 0 or hi_idx < rows - 1):
        above_vol = sum(bins[k]["total"] for k in range(hi_idx + 1, min(rows, hi_idx + 3)))
        below_vol = sum(bins[k]["total"] for k in range(max(0, lo_idx - 2), lo_idx))
        if hi_idx < rows - 1 and (lo_idx == 0 or above_vol >= below_vol):
            step_hi = min(rows - 1, hi_idx + 2)
            for k in range(hi_idx + 1, step_hi + 1):
                acc += bins[k]["total"]
            hi_idx = step_hi
        elif lo_idx > 0:
            step_lo = max(0, lo_idx - 2)
            for k in range(step_lo, lo_idx):
                acc += bins[k]["total"]
            lo_idx = step_lo
        else:
            break

    poc_price = (bins[poc_idx]["lo"] + bins[poc_idx]["hi"]) / 2.0
    vah_price = bins[hi_idx]["hi"]
    val_price = bins[lo_idx]["lo"]

    formatted_bins = [
        {
            "lo": round(b["lo"], 2),
            "hi": round(b["hi"], 2),
            "mid": round((b["lo"] + b["hi"]) / 2.0, 2),
            "up": round(b["up"], 1),
            "down": round(b["down"], 1),
            "total": round(b["total"], 1),
            "pct_of_max": round((b["total"] / max_vol) * 100.0, 1) if max_vol > 0 else 0.0,
            "in_value_area": lo_idx <= idx <= hi_idx,
            "is_poc": idx == poc_idx,
        }
        for idx, b in enumerate(bins)
    ]

    return {
        "available": True,
        "poc": round(poc_price, 2),
        "vah": round(vah_price, 2),
        "val": round(val_price, 2),
        "va_pct": va_pct,
        "total_volume": round(total_vol, 1),
        "bins": formatted_bins,
    }


# ---------------------------------------------------------------------------
# 2. Anchored VWAP (ported from OpenBar/work/avwap.go)
# ---------------------------------------------------------------------------

def compute_anchored_vwap(
    df: pd.DataFrame,
    *,
    anchor_date: Optional[str] = None,
    lookback_swing: int = 60,
    std_mult: float = 1.0,
) -> Dict[str, Any]:
    """Compute cumulative Anchored VWAP + weighted Welford ±σ bands from anchor bar forward."""
    bars = _extract_dates_and_ohlcv(df)
    if bars.empty:
        return {"available": False, "line": [], "upper": [], "lower": []}

    anchor_idx = 0
    if anchor_date:
        matches = bars.index[bars["time"] >= str(anchor_date)[:10]].tolist()
        anchor_idx = matches[0] if matches else 0
    else:
        tail_slice = bars.tail(min(len(bars), max(20, lookback_swing)))
        anchor_idx = int(tail_slice["low"].idxmin())

    sub = bars.iloc[anchor_idx:].reset_index(drop=True)
    has_vol = bool((sub["volume"] > 0).any())

    sum_v = 0.0
    mean = 0.0
    m2 = 0.0
    stdev = 0.0
    have = False

    line: List[Dict[str, Any]] = []
    upper: List[Dict[str, Any]] = []
    lower: List[Dict[str, Any]] = []

    for row in sub.itertuples(index=False):
        tp = (float(row.high) + float(row.low) + float(row.close)) / 3.0
        w = float(row.volume) if has_vol else 1.0
        if w > 0:
            if sum_v == 0.0:
                sum_v, mean, m2, stdev = w, tp, 0.0, 0.0
            else:
                sum_v += w
                delta = tp - mean
                mean += (w / sum_v) * delta
                m2 += w * delta * (tp - mean)
                stdev = math.sqrt(max(m2 / sum_v, 0.0))
            have = True
        elif not have:
            mean, stdev = tp, 0.0

        t_str = row.time
        line.append({"time": t_str, "value": round(mean, 2)})
        upper.append({"time": t_str, "value": round(mean + std_mult * stdev, 2)})
        lower.append({"time": t_str, "value": round(mean - std_mult * stdev, 2)})

    return {
        "available": True,
        "anchor_date": sub["time"].iloc[0],
        "std_mult": float(std_mult),
        "latest_vwap": line[-1]["value"] if line else None,
        "line": line,
        "upper": upper,
        "lower": lower,
    }


# ---------------------------------------------------------------------------
# 3. Chart Types: Heikin Ashi & ATR(14) Renko (ported from OpenBar charttypes.go)
# ---------------------------------------------------------------------------

def compute_heikin_ashi(df: pd.DataFrame) -> List[Dict[str, Any]]:
    bars = _extract_dates_and_ohlcv(df)
    if bars.empty:
        return []
    out: List[Dict[str, Any]] = []
    prev_ha_open = (float(bars["open"].iloc[0]) + float(bars["close"].iloc[0])) / 2.0
    prev_ha_close = (float(bars["open"].iloc[0]) + float(bars["high"].iloc[0]) + float(bars["low"].iloc[0]) + float(bars["close"].iloc[0])) / 4.0

    for i, row in enumerate(bars.itertuples(index=False)):
        ha_close = (float(row.open) + float(row.high) + float(row.low) + float(row.close)) / 4.0
        ha_open = prev_ha_open if i == 0 else (prev_ha_open + prev_ha_close) / 2.0
        ha_high = max(float(row.high), ha_open, ha_close)
        ha_low = min(float(row.low), ha_open, ha_close)
        out.append({
            "time": row.time,
            "open": round(ha_open, 2),
            "high": round(ha_high, 2),
            "low": round(ha_low, 2),
            "close": round(ha_close, 2),
        })
        prev_ha_open, prev_ha_close = ha_open, ha_close
    return out


def compute_renko(df: pd.DataFrame, brick_size: Optional[float] = None) -> Dict[str, Any]:
    """Compute time-ordered Renko bricks using ATR(14) default box size (OpenBar convention)."""
    bars = _extract_dates_and_ohlcv(df)
    if len(bars) < 5:
        return {"brick_size": 0.0, "bricks": []}

    if brick_size is None or brick_size <= 0:
        prev_c = bars["close"].shift(1).fillna(bars["close"])
        tr = pd.concat([
            bars["high"] - bars["low"],
            (bars["high"] - prev_c).abs(),
            (bars["low"] - prev_c).abs(),
        ], axis=1).max(axis=1)
        atr14 = float(tr.tail(min(len(tr), 14)).mean())
        brick_size = max(round(atr14, 2), round(float(bars["close"].iloc[-1]) * 0.005, 2), 0.05)

    anchor = round(float(bars["close"].iloc[0]) / brick_size) * brick_size
    bricks: List[Dict[str, Any]] = []
    seen_dates: Dict[str, int] = {}

    for row in bars.itertuples(index=False):
        c = float(row.close)
        while c >= anchor + brick_size:
            o_px = anchor
            c_px = anchor + brick_size
            anchor = c_px
            if row.time not in seen_dates:
                bricks.append({"time": row.time, "open": round(o_px, 2), "high": round(c_px, 2), "low": round(o_px, 2), "close": round(c_px, 2)})
                seen_dates[row.time] = len(bricks) - 1
            else:
                # Merge same-day bricks cleanly so Lightweight Charts' strictly ascending date rule holds
                idx = seen_dates[row.time]
                bricks[idx]["close"] = round(c_px, 2)
                bricks[idx]["high"] = round(max(bricks[idx]["high"], c_px), 2)
                bricks[idx]["low"] = round(min(bricks[idx]["low"], o_px), 2)
        while c <= anchor - brick_size:
            o_px = anchor
            c_px = anchor - brick_size
            anchor = c_px
            if row.time not in seen_dates:
                bricks.append({"time": row.time, "open": round(o_px, 2), "high": round(o_px, 2), "low": round(c_px, 2), "close": round(c_px, 2)})
                seen_dates[row.time] = len(bricks) - 1
            else:
                idx = seen_dates[row.time]
                bricks[idx]["close"] = round(c_px, 2)
                bricks[idx]["high"] = round(max(bricks[idx]["high"], o_px), 2)
                bricks[idx]["low"] = round(min(bricks[idx]["low"], c_px), 2)

    return {"brick_size": round(float(brick_size), 2), "bricks": bricks}


# ---------------------------------------------------------------------------
# 4. Linear Regression Channel + R² (ported from OpenBar linreg.pine)
# ---------------------------------------------------------------------------

def compute_linreg_channel(df: pd.DataFrame, length: int = 100, mult: float = 2.0) -> Dict[str, Any]:
    bars = _extract_dates_and_ohlcv(df)
    n = min(len(bars), max(15, length))
    if n < 15:
        return {"available": False}
    sub = bars.tail(n).reset_index(drop=True)
    y = sub["close"].to_numpy(dtype=float)
    x = np.arange(n, dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    fitted = intercept + slope * x
    resid = y - fitted
    res_dev = float(np.sqrt(np.mean(resid ** 2)))
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = max(0.0, min(1.0, 1.0 - (ss_res / ss_tot))) if ss_tot > 1e-12 else 0.0
    band = float(mult) * res_dev

    mid = [{"time": sub["time"].iloc[i], "value": round(float(fitted[i]), 2)} for i in range(n)]
    upper = [{"time": sub["time"].iloc[i], "value": round(float(fitted[i] + band), 2)} for i in range(n)]
    lower = [{"time": sub["time"].iloc[i], "value": round(float(fitted[i] - band), 2)} for i in range(n)]
    slope_pct = ((fitted[-1] / fitted[0]) - 1.0) * 100.0 if fitted[0] > 0 else 0.0

    return {
        "available": True,
        "length": n,
        "r2": round(r2, 3),
        "slope_total_pct": round(float(slope_pct), 2),
        "mid": mid,
        "upper": upper,
        "lower": lower,
    }


# ---------------------------------------------------------------------------
# 5. RSI Divergence Detector (ported from OpenBar rsi_div.pine)
# ---------------------------------------------------------------------------

def detect_rsi_divergences(df: pd.DataFrame, rsi_len: int = 14, left: int = 5, right: int = 5, max_bars: int = 60) -> List[Dict[str, Any]]:
    bars = _extract_dates_and_ohlcv(df)
    if len(bars) < rsi_len + left + right + 6:
        return []

    delta = bars["close"].diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / rsi_len, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / rsi_len, adjust=False).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0).to_numpy(dtype=float)

    lows = bars["low"].to_numpy(dtype=float)
    highs = bars["high"].to_numpy(dtype=float)
    times = bars["time"].tolist()
    events: List[Dict[str, Any]] = []

    prev_pl: Optional[Tuple[int, float, float]] = None
    prev_ph: Optional[Tuple[int, float, float]] = None

    for i in range(left, len(bars) - right):
        win_rsi = rsi[i - left:i + right + 1]
        cur_rsi = rsi[i]
        if cur_rsi == np.min(win_rsi):
            if prev_pl is not None:
                span = i - prev_pl[0]
                if 5 <= span <= max_bars and lows[i] < prev_pl[1] and cur_rsi > prev_pl[2]:
                    events.append({"time": times[i], "type": "BULL_DIV", "price": round(float(lows[i]), 2), "rsi": round(float(cur_rsi), 1)})
            prev_pl = (i, float(lows[i]), float(cur_rsi))

        if cur_rsi == np.max(win_rsi):
            if prev_ph is not None:
                span = i - prev_ph[0]
                if 5 <= span <= max_bars and highs[i] > prev_ph[1] and cur_rsi < prev_ph[2]:
                    events.append({"time": times[i], "type": "BEAR_DIV", "price": round(float(highs[i]), 2), "rsi": round(float(cur_rsi), 1)})
            prev_ph = (i, float(highs[i]), float(cur_rsi))

    return events[-8:]


# ---------------------------------------------------------------------------
# 6. Multi-Symbol Normalized % Compare (ported from OpenBar compare.go)
# ---------------------------------------------------------------------------

def compare_multi_symbols_pct(symbols: List[str], days: int = 185) -> Dict[str, Any]:
    """Compute percentage return curves indexed at 0% on the first common trading day."""
    from angel_data_client import fetch_ohlcv_angel_first

    clean_syms = []
    for s in symbols:
        c = s.strip().upper().replace(".NS", "").replace(".BO", "")
        if c and c not in clean_syms:
            clean_syms.append(c)
    if "^NSEI" not in clean_syms and len(clean_syms) < 5:
        clean_syms.append("^NSEI")

    series_map: Dict[str, pd.Series] = {}
    for sym in clean_syms[:5]:
        q_sym = sym if sym.startswith("^") else f"{sym}.NS"
        df = fetch_ohlcv_angel_first(q_sym, days=days)
        if df is not None and not df.empty and "Close" in df:
            s = df["Close"].squeeze().dropna().astype(float)
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if len(s) >= 10:
                series_map[sym] = s

    if not series_map:
        return {"status": "error", "error": "No valid NSE series found for comparison."}

    aligned = pd.DataFrame(series_map).dropna(how="any")
    if aligned.empty:
        return {"status": "error", "error": "No overlapping dates across selected symbols."}

    norm = ((aligned / aligned.iloc[0]) - 1.0) * 100.0
    series_out: Dict[str, List[Dict[str, Any]]] = {}
    summary: List[Dict[str, Any]] = []
    for col in norm.columns:
        pts = [{"time": str(idx)[:10], "value": round(float(val), 2)} for idx, val in norm[col].items()]
        series_out[col] = pts
        summary.append({
            "symbol": col,
            "return_pct": round(float(norm[col].iloc[-1]), 2),
            "start_price": round(float(aligned[col].iloc[0]), 2),
            "end_price": round(float(aligned[col].iloc[-1]), 2),
        })
    summary.sort(key=lambda r: r["return_pct"], reverse=True)

    return {
        "status": "ok",
        "start_date": str(aligned.index[0])[:10],
        "end_date": str(aligned.index[-1])[:10],
        "summary": summary,
        "series": series_out,
    }


# ---------------------------------------------------------------------------
# 7. Pine Script v6 Generator & OpenBar Folder Sync
# ---------------------------------------------------------------------------

def generate_pine_script(strategy_key: str = "minervini_vcp", symbol: str = "MCX") -> Dict[str, str]:
    """Generate TradingView / OpenBar Desktop Pine Script v6 (`//@version=6`)."""
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip() or "MCX"
    key = (strategy_key or "minervini_vcp").lower().strip()

    if key == "raschke_pullback":
        title = f"Raschke 20 EMA Pullback ({clean_sym})"
        filename = f"NSE_Raschke_Pullback_{clean_sym}.pine"
        code = f"""//@version=6
strategy("{title}", overlay = true, initial_capital = 100000, default_qty_type = strategy.percent_of_equity, default_qty_value = 10, commission_type = strategy.commission.percent, commission_value = 0.25)

ema20 = ta.ema(close, 20)
sma50 = ta.sma(close, 50)
[diPlus, diMinus, adx] = ta.dmi(14, 14)
atr14 = ta.atr(14)

plot(ema20, "EMA 20", color = #3b82f6, linewidth = 2)
plot(sma50, "SMA 50", color = #f59e0b, linewidth = 2)

trendUp = ema20 > sma50 and adx >= 25
pullbackBuy = trendUp and low <= ema20 * 1.015 and close > ema20 and close > open

if pullbackBuy and strategy.position_size == 0
    strategy.entry("RaschkeBuy", strategy.long)

if strategy.position_size > 0
    stopPx = strategy.position_avg_price - 2.0 * atr14
    t1Px = strategy.position_avg_price + 4.0 * atr14
    strategy.exit("ExitT1", "RaschkeBuy", stop = stopPx, limit = t1Px)
"""
    elif key == "nse_quant_overlay":
        title = f"NSE Quant Overlay: 8/20 EMA + Supertrend ({clean_sym})"
        filename = f"NSE_Quant_Overlay_{clean_sym}.pine"
        code = f"""//@version=6
indicator("{title}", overlay = true)

ema8 = ta.ema(close, 8)
ema20 = ta.ema(close, 20)
sma50 = ta.sma(close, 50)
[stVal, stDir] = ta.supertrend(3.0, 10)

plot(ema8, "8 EMA", color = #3b82f6, linewidth = 2)
plot(ema20, "20 EMA", color = #f59e0b, linewidth = 2)
plot(sma50, "50 SMA", color = #8b5cf6, linewidth = 1)
plot(stVal, "SuperTrend", color = stDir < 0 ? #10b981 : #ef4444, linewidth = 2)
bgcolor(stDir < 0 and ema8 > ema20 ? color.new(#10b981, 92) : na)
"""
    else:
        title = f"Minervini VCP Stage 2 ({clean_sym})"
        filename = f"NSE_Minervini_VCP_{clean_sym}.pine"
        code = f"""//@version=6
strategy("{title}", overlay = true, initial_capital = 100000, default_qty_type = strategy.percent_of_equity, default_qty_value = 10, commission_type = strategy.commission.percent, commission_value = 0.25)

sma50 = ta.sma(close, 50)
sma150 = ta.sma(close, 150)
sma200 = ta.sma(close, 200)
high52w = ta.highest(high, 252)
atr14 = ta.atr(14)
volAvg20 = ta.sma(volume, 20)
pivotHigh = ta.highest(high[1], 20)

plot(sma50, "50 SMA", color = #3b82f6, linewidth = 2)
plot(sma200, "200 SMA", color = #ef4444, linewidth = 2)
plot(pivotHigh, "20D Pivot", color = #10b981, style = plot.style_stepline)

stage2 = close > sma50 and sma50 > sma150 and sma150 > sma200 and close >= high52w * 0.75
breakout = stage2 and close > pivotHigh and volume >= volAvg20 * 1.4

if breakout and strategy.position_size == 0
    strategy.entry("VCPBreakout", strategy.long)

if strategy.position_size > 0
    sl = strategy.position_avg_price - 1.5 * atr14
    t2 = strategy.position_avg_price + 3.5 * atr14
    strategy.exit("VCPExit", "VCPBreakout", stop = sl, limit = t2)
"""

    return {
        "strategy_key": key,
        "title": title,
        "filename": filename,
        "pine_version": "6",
        "code": code.strip() + "\n",
    }


def sync_pine_scripts_to_openbar(
    symbols: Optional[List[str]] = None,
    indicators_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Write NSE Pine v6 scripts + OpenBar `NSE:<SYM>` watchlist directly into
    `%APPDATA%\\OpenBar\\indicators` (Windows) or `~/.config/OpenBar/indicators`.
    """
    if indicators_dir:
        target_dir = Path(indicators_dir)
    elif os.name == "nt":
        appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        target_dir = Path(appdata) / "OpenBar" / "indicators"
    else:
        target_dir = Path.home() / ".config" / "OpenBar" / "indicators"

    target_dir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []
    for skey in ("minervini_vcp", "raschke_pullback", "nse_quant_overlay"):
        script = generate_pine_script(skey, symbol="NSE")
        out_path = target_dir / script["filename"]
        out_path.write_text(script["code"], encoding="utf-8")
        written.append(str(out_path))

    # Build NSE:SYM watchlist matching OpenBar nsedir.go symbol convention
    syms = symbols or ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "MCX", "DIXON", "TRENT", "HAL", "BEL", "NIFTY"]
    wl_lines = [f"NSE:{s.upper().replace('.NS', '').replace('.BO', '').strip()}" for s in syms if s.strip()]
    wl_path = target_dir.parent / "nse_quant_watchlist.txt"
    wl_path.write_text("\n".join(wl_lines) + "\n", encoding="utf-8")

    return {
        "status": "ok",
        "indicators_dir": str(target_dir),
        "scripts_written": written,
        "watchlist_path": str(wl_path),
        "watchlist_count": len(wl_lines),
    }


# ---------------------------------------------------------------------------
# 8. OpenBar Desktop Loopback Agent Bridge (http://127.0.0.1:19836)
# ---------------------------------------------------------------------------

class OpenBarBridgeClient:
    """
    Safe loopback-only bridge to OpenBar Desktop (`agent_api.go` on 127.0.0.1:19836).
    Never connects to external hosts; fails gracefully when running on cloud (Embarko).
    """

    def __init__(self, base_url: Optional[str] = None, timeout: float = 2.0):
        raw = (base_url or os.getenv("OPENBAR_API_URL") or "http://127.0.0.1:19836").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"OpenBarBridgeClient allows loopback hosts only, got {parsed.hostname!r}")
        self.base_url = raw
        self.timeout = float(timeout)

    @staticmethod
    def to_openbar_symbol(symbol: str) -> str:
        clean = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
        if clean in ("^NSEI", "NIFTY50", "NIFTY"):
            return "NSE:NIFTY"
        if clean.startswith(("NSE:", "BSE:", "US:", "CME:", "FX:")):
            return clean
        return f"NSE:{clean}"

    def get_state(self) -> Dict[str, Any]:
        try:
            r = requests.get(f"{self.base_url}/api/state", timeout=self.timeout)
            r.raise_for_status()
            return {"connected": True, "state": r.json()}
        except Exception as exc:
            return {"connected": False, "error": str(exc)}

    def push_trade_setup(
        self,
        symbol: str,
        *,
        entry_price: Optional[float] = None,
        stop_loss: Optional[float] = None,
        target_1: Optional[float] = None,
        target_2: Optional[float] = None,
        strategy: str = "Quant Signal",
        interval: str = "1d",
        add_alert: bool = False,
    ) -> Dict[str, Any]:
        """Switch OpenBar Desktop chart to NSE:<SYM>, draw Entry/SL/T1/T2 lines, and log a chart note."""
        ob_sym = self.to_openbar_symbol(symbol)
        actions: List[Dict[str, Any]] = []
        try:
            rc = requests.post(
                f"{self.base_url}/api/chart",
                json={"symbol": ob_sym, "interval": interval},
                timeout=self.timeout,
            )
            rc.raise_for_status()
            actions.append({"chart": rc.json()})

            lines = [
                (entry_price, f"ENTRY {strategy}", "#3b82f6"),
                (stop_loss, "STOP LOSS", "#ef4444"),
                (target_1, "TARGET 1 (50%)", "#10b981"),
                (target_2, "TARGET 2", "#22c55e"),
            ]
            for px, lbl, col in lines:
                if px and float(px) > 0:
                    rd = requests.post(
                        f"{self.base_url}/api/drawing",
                        json={"kind": "hline", "price": round(float(px), 2), "text": lbl, "color": col},
                        timeout=self.timeout,
                    )
                    if rd.ok:
                        actions.append({"drawing": lbl, "price": round(float(px), 2)})

            note_parts = [f"{strategy}:"]
            if entry_price:
                note_parts.append(f"Entry ₹{float(entry_price):,.2f}")
            if stop_loss:
                note_parts.append(f"SL ₹{float(stop_loss):,.2f}")
            if target_1:
                note_parts.append(f"T1 ₹{float(target_1):,.2f}")
            requests.post(
                f"{self.base_url}/api/notes",
                json={"symbol": ob_sym, "text": " | ".join(note_parts), "author": "quant-terminal"},
                timeout=self.timeout,
            )

            if add_alert and entry_price and float(entry_price) > 0:
                requests.post(
                    f"{self.base_url}/api/alert",
                    json={"symbol": ob_sym, "price": round(float(entry_price), 2), "cond": "up", "note": strategy},
                    timeout=self.timeout,
                )

            return {"status": "ok", "connected": True, "openbar_symbol": ob_sym, "actions": actions}
        except Exception as exc:
            return {
                "status": "offline",
                "connected": False,
                "openbar_symbol": ob_sym,
                "message": "OpenBar Desktop local API (127.0.0.1:19836) is not reachable. Enable it under Settings -> Data source on your desktop.",
                "error": str(exc),
            }
