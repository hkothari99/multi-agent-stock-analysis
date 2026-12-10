"""
Market-Lab 24-Strategy Quantitative Swing Backtesting & Live Screening Engine
=============================================================================
Integrates the complete quantitative strategy suite from Sanjeev's Market-Lab
(https://github.com/heysanjeevv/market-lab) into our institutional trading terminal.

Features:
- 24 Pure Quantitative Swing Strategies (23 from Market-Lab + 1 Triple RSI 90% Win-Rate Engine).
- Vectorized, zero-lookahead feature extraction and forward trade execution simulation.
- Realistic statutory friction under Indian Finance Act 2024:
    * STT (0.10% buy + 0.10% sell = 0.20% roundtrip)
    * Stamp duty (0.015% on buy)
    * NSE transaction charges (0.00297% x 2)
    * SEBI turnover charges (0.0001% x 2)
    * Flat ₹14.75 Dhan/CDSL DP fee on delivery sell
    * 18% GST on fees
    * 0.05% slippage per side (0.10% roundtrip)
- 7 Execution & Exit Modes: Chandelier 3x ATR Trail, 20 EMA Trail, 1:2 R:R (20-day), 1:3 R:R (40-day), Time-5, Time-10, Mean-Reversion 5-SMA.
- Live Scanner: Screens today's live quotes for real-time swing setups.
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone
import numpy as np
import pandas as pd
from angel_data_client import fetch_ohlcv_angel_first

logger = logging.getLogger("market_lab_engine")


def _period_to_days(period: str) -> int:
    p = (period or "1y").strip().lower()
    mapping = {
        "5d": 10,
        "1mo": 35,
        "3mo": 95,
        "6mo": 185,
        "1y": 370,
        "2y": 740,
        "5y": 1825,
    }
    return mapping.get(p, 370)


# -----------------------------------------------------------------------------
# 1. Statutory Friction & Fee Calculations (Finance Act 2024)
# -----------------------------------------------------------------------------
def get_statutory_friction_pct(notional: float = 100000.0) -> float:
    """Returns statutory delivery friction as a percentage of trade turnover."""
    brokerage = 0.0  # Zero delivery brokerage on Dhan/Zerodha
    stt = 0.0020     # 0.10% on buy + 0.10% on sell
    stamp = 0.00015  # 0.015% on buy
    txn = 2 * 0.0000297  # NSE turnover charges
    sebi = 2 * 0.000001  # SEBI turnover charges
    dp = 14.75 / max(notional, 1.0)  # Flat ₹14.75 Dhan/CDSL fee (₹12.50 + 18% GST already included)
    slip = 0.0010    # 0.05% per side execution slippage
    gst = 0.18 * (brokerage + txn + sebi)
    return float(brokerage + stt + stamp + txn + sebi + dp + gst + slip)


# -----------------------------------------------------------------------------
# 2. Vectorized Math & Technical Indicators
# -----------------------------------------------------------------------------
def ema(x: np.ndarray, n: int) -> np.ndarray:
    return pd.Series(x).ewm(span=n, adjust=False).mean().values


def rma(x: np.ndarray, n: int) -> np.ndarray:
    return pd.Series(x).ewm(alpha=1.0 / n, adjust=False).mean().values


def shift(x: np.ndarray, k: int = 1, fill: float = np.nan) -> np.ndarray:
    out = np.empty_like(x, dtype=float)
    if k > 0:
        out[:k] = fill
        out[k:] = x[:-k]
    else:
        out[:] = x
    return out


def supertrend(h: np.ndarray, l: np.ndarray, c: np.ndarray, atr_arr: np.ndarray, mult: float = 3.0) -> Tuple[np.ndarray, np.ndarray]:
    hl2 = (h + l) / 2.0
    up, dn = hl2 - mult * atr_arr, hl2 + mult * atr_arr
    n = len(c)
    fu, fd, d = up.copy(), dn.copy(), np.ones(n)
    for i in range(1, n):
        fu[i] = max(up[i], fu[i - 1]) if c[i - 1] > fu[i - 1] else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if c[i - 1] < fd[i - 1] else dn[i]
        d[i] = 1 if c[i] > fd[i - 1] else -1 if c[i] < fu[i - 1] else d[i - 1]
    return d, np.where(d > 0, fu, fd)


def X(cond: Any) -> np.ndarray:
    """Safe boolean conversion from numerical / boolean condition."""
    return np.nan_to_num(np.asarray(cond, float), nan=0.0) > 0


# -----------------------------------------------------------------------------
# 3. Vectorized Feature Extraction
# -----------------------------------------------------------------------------
def extract_swing_features(df: pd.DataFrame, nifty_df: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
    """Calculates all 35+ technical features needed by Market-Lab strategies without lookahead."""
    df_clean = df.copy()
    col_map = {c.lower(): c for c in df_clean.columns}
    o = df_clean[col_map.get("open", "Open")].values.astype(float)
    h = df_clean[col_map.get("high", "High")].values.astype(float)
    l = df_clean[col_map.get("low", "Low")].values.astype(float)
    c = df_clean[col_map.get("close", "Close")].values.astype(float)
    v = df_clean[col_map.get("volume", "Volume")].values.astype(float)
    n = len(c)

    f = {
        "o": o, "h": h, "l": l, "c": c, "v": v, "n": n,
        "date": np.array([x.date() if hasattr(x, "date") else x for x in df_clean.index])
    }

    # True Range & ATR(14)
    tr = np.maximum(h - l, np.maximum(abs(h - shift(c, 1, c[0])), abs(l - shift(c, 1, c[0]))))
    f["atr"] = rma(tr, 14)

    s = pd.Series(c)
    # Moving Averages
    for k in (5, 10, 20, 50, 100, 200):
        f[f"sma{k}"] = s.rolling(k).mean().values
    for k in (10, 20, 50):
        f[f"ema{k}"] = ema(c, k)

    # RSI(2), RSI(5), RSI(14)
    dlt = np.diff(c, prepend=c[0])
    for k in (2, 5, 14):
        f[f"rsi{k}"] = 100.0 - 100.0 / (1.0 + rma(np.maximum(dlt, 0), k) / np.maximum(rma(np.maximum(-dlt, 0), k), 1e-12))

    # Bollinger Bands (20, 2) & Squeeze
    sd = s.rolling(20).std().values
    f["bbu"] = f["sma20"] + 2.0 * sd
    f["bbl"] = f["sma20"] - 2.0 * sd
    f["bbw"] = 4.0 * sd / np.maximum(f["sma20"], 1e-12)
    f["bbw_min"] = pd.Series(f["bbw"]).rolling(120).min().values

    # Multi-period Highs / Lows (Shifted by 1 to prevent lookahead)
    f["hh20"] = shift(pd.Series(h).rolling(20).max().values)
    f["hh55"] = shift(pd.Series(h).rolling(55).max().values)
    f["hh252"] = shift(pd.Series(h).rolling(252).max().values)
    f["ll10"] = pd.Series(l).rolling(10).min().values
    f["ll20"] = pd.Series(l).rolling(20).min().values
    f["vavg"] = shift(pd.Series(v).rolling(50).mean().values)

    # MACD (12, 26, 9)
    m = ema(c, 12) - ema(c, 26)
    f["macd"] = m
    f["macds"] = ema(m, 9)

    # Supertrend (10, 3)
    f["st"], f["stl"] = supertrend(h, l, c, rma(tr, 10), 3.0)

    # ADX(14)
    up = h - shift(h, 1, h[0])
    dn = shift(l, 1, l[0]) - l
    pdm = np.where((up > dn) & (up > 0), up, 0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0)
    a = np.maximum(f["atr"], 1e-12)
    pdi = 100.0 * rma(pdm, 14) / a
    mdi = 100.0 * rma(mdm, 14) / a
    f["adx"] = rma(100.0 * abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12), 14)
    f["pdi"], f["mdi"] = pdi, mdi

    # Candlestick Formations & Price Action
    rng = h - l
    f["nr7"] = rng <= pd.Series(rng).rolling(7).min().values
    f["inside"] = (h < shift(h)) & (l > shift(l))
    f["roc63"] = s.pct_change(63).values * 100.0
    f["gap"] = (o / np.maximum(shift(c), 1e-12) - 1.0) * 100.0
    f["chg"] = (c / np.maximum(shift(c), 1e-12) - 1.0) * 100.0

    body = abs(c - o)
    f["bull_engulf"] = (c > o) & (shift(c) < shift(o)) & (c >= shift(o)) & (o <= shift(c))
    f["hammer"] = ((np.minimum(o, c) - l) >= 2.0 * body) & ((h - np.maximum(o, c)) <= 0.3 * np.maximum(rng, 1e-9))

    # Market Regime & Relative Strength vs NIFTY
    if nifty_df is not None and not nifty_df.empty:
        n_c = nifty_df["Close"].values.astype(float) if "Close" in nifty_df else nifty_df["close"].values.astype(float)
        n_idx = [x.date() if hasattr(x, "date") else x for x in nifty_df.index]
        nt = pd.DataFrame({
            "c": n_c,
            "sma200": pd.Series(n_c).rolling(200).mean().values,
            "roc63": pd.Series(n_c).pct_change(63).values * 100.0
        }, index=n_idx)
        nt = nt[~nt.index.duplicated(keep="last")]
        nx = nt.reindex(f["date"])
        f["mkt_up"] = (nx["c"] > nx["sma200"]).fillna(False).values
        f["mkt_roc63"] = nx["roc63"].fillna(0.0).values
        f["rs63"] = f["roc63"] - f["mkt_roc63"]
    else:
        f["mkt_up"] = np.ones(n, dtype=bool)
        f["mkt_roc63"] = np.zeros(n)
        f["rs63"] = f["roc63"]

    # Structural Stage 2 Uptrend Filter
    f["uptrend"] = (c > f["sma200"]) & (f["sma50"] > f["sma200"]) & (f["ema20"] > f["sma50"])
    return f


# -----------------------------------------------------------------------------
# 4. The 24 Swing Strategy Setup Definitions: (signal, stop)
# -----------------------------------------------------------------------------
def s_breakout20(f):
    return X(f["c"] > f["hh20"]) & f["uptrend"], f["c"] - 2.0 * f["atr"]

def s_breakout55(f):
    return X(f["c"] > f["hh55"]) & f["uptrend"], f["c"] - 2.5 * f["atr"]

def s_52wk(f):
    return X(f["c"] > f["hh252"]) & X(f["v"] > 1.5 * f["vavg"]) & f["uptrend"], f["c"] - 2.5 * f["atr"]

def s_pullback20(f):
    touch = X(f["l"] <= f["ema20"]) & X(f["c"] > f["ema20"]) & X(f["c"] > f["o"])
    return touch & f["uptrend"], np.fmin(f["l"], shift(f["l"])) - 0.5 * f["atr"]

def s_pullback50(f):
    touch = X(f["l"] <= f["sma50"] * 1.01) & X(f["c"] > f["sma50"]) & X(f["c"] > f["o"])
    return touch & X(f["c"] > f["sma200"]) & X(f["sma50"] > f["sma200"]), f["l"] - 0.5 * f["atr"]

def s_rsi2(f):
    return X(f["rsi2"] < 10.0) & X(f["c"] > f["sma200"]), f["c"] - 2.5 * f["atr"]

def s_3down(f):
    d3 = X(f["c"] < shift(f["c"])) & X(shift(f["c"]) < shift(f["c"], 2)) & X(shift(f["c"], 2) < shift(f["c"], 3))
    return d3 & f["uptrend"], f["c"] - 2.5 * f["atr"]

def s_bb_low(f):
    return X(f["c"] < f["bbl"]) & X(f["c"] > f["sma200"]), f["c"] - 2.5 * f["atr"]

def s_squeeze(f):
    tight = X(shift(f["bbw"]) <= shift(f["bbw_min"]) * 1.1)
    return tight & X(f["c"] > f["bbu"]) & X(f["c"] > f["sma200"]), f["sma20"] - 0.5 * f["atr"]

def s_nr7(f):
    was = shift(f["nr7"].astype(float), 1, 0) > 0
    return was & X(f["c"] > shift(f["h"])) & f["uptrend"], shift(f["l"]) - 0.3 * f["atr"]

def s_inside(f):
    was = shift(f["inside"].astype(float), 1, 0) > 0
    return was & X(f["c"] > shift(f["h"], 2)) & f["uptrend"], shift(f["l"]) - 0.3 * f["atr"]

def s_flag(f):
    pole = (shift(f["c"], 5) / np.maximum(shift(f["c"], 15), 1e-12) - 1.0) * 100.0
    fh = shift(pd.Series(f["h"]).rolling(5).max().values)
    fl = shift(pd.Series(f["l"]).rolling(5).min().values)
    ok = X(pole > 12.0) & X((fh - fl) < 2.0 * f["atr"]) & X(f["c"] > fh)
    return ok & X(f["c"] > f["sma50"]), fl - 0.3 * f["atr"]

def s_ema_cross(f):
    x = X(f["ema20"] > f["sma50"]) & X(shift(f["ema20"]) <= shift(f["sma50"]))
    return x & X(f["c"] > f["sma200"]), f["c"] - 2.5 * f["atr"]

def s_golden(f):
    x = X(f["sma50"] > f["sma200"]) & X(shift(f["sma50"]) <= shift(f["sma200"]))
    return x, f["c"] - 3.0 * f["atr"]

def s_macd(f):
    x = X(f["macd"] > f["macds"]) & X(shift(f["macd"]) <= shift(f["macds"])) & X(f["macd"] > 0)
    return x & f["uptrend"], f["c"] - 2.5 * f["atr"]

def s_supertrend(f):
    return (f["st"] > 0) & (shift(f["st"]) < 0) & X(f["c"] > f["sma200"]), f["stl"]

def s_adx(f):
    strong = X(f["adx"] > 25.0) & X(f["pdi"] > f["mdi"])
    dip = X(f["c"] > f["ema10"]) & X(shift(f["c"]) <= shift(f["ema10"]))
    return strong & dip & f["uptrend"], f["ll10"] - 0.3 * f["atr"]

def s_engulf(f):
    near = X(f["l"] <= f["ema20"] * 1.01)
    return f["bull_engulf"] & near & f["uptrend"], np.fmin(f["l"], shift(f["l"])) - 0.3 * f["atr"]

def s_hammer(f):
    near = X(f["l"] <= f["sma50"] * 1.01) | X(f["l"] <= f["ema20"])
    return f["hammer"] & near & f["uptrend"], f["l"] - 0.3 * f["atr"]

def s_pocket(f):
    v, c = f["v"], f["c"]
    down_v = np.where(c < shift(c), v, 0)
    mx = shift(pd.Series(down_v).rolling(10).max().values)
    return X(c > shift(c)) & X(v > mx) & X(c > f["ema10"]) & f["uptrend"] & X(f["l"] <= f["sma50"] * 1.05), f["c"] - 2.0 * f["atr"]

def s_gap_go(f):
    return X(f["gap"] > 3.0) & X(f["v"] > 2.5 * f["vavg"]) & X(f["c"] > f["o"]) & X(f["c"] > f["sma50"]), f["l"] - 0.3 * f["atr"]

def s_vcp(f):
    r10 = shift(pd.Series(f["h"]).rolling(10).max().values) - shift(pd.Series(f["l"]).rolling(10).min().values)
    near = X(f["c"] >= 0.92 * f["hh252"])
    hh10 = shift(pd.Series(f["h"]).rolling(10).max().values)
    return X(r10 < 1.8 * f["atr"] * 2.0) & near & X(f["c"] > hh10) & f["uptrend"] & X(f["v"] > 1.3 * f["vavg"]), \
        shift(pd.Series(f["l"]).rolling(10).min().values) - 0.3 * f["atr"]

def s_rs_leader(f):
    dip = X(f["c"] > f["ema10"]) & X(shift(f["c"]) <= shift(f["ema10"]))
    return dip & X(f["rs63"] > 15.0) & f["uptrend"], f["ll10"] - 0.3 * f["atr"]

def s_triple_rsi(f):
    """Triple RSI (5-Day Washout): RSI5 < 30, down 3 sessions, prior 3d < 60, Close > 200 SMA."""
    c, r5 = f["c"], f["rsi5"]
    down_3d = X(r5 < shift(r5)) & X(shift(r5) < shift(r5, 2))
    prior_60 = X(shift(r5, 3) < 60.0)
    return X(r5 < 30.0) & down_3d & prior_60 & X(c > f["sma200"]), f["c"] - 2.0 * f["atr"]


# Complete Registry of 24 Strategies: (function, category)
MARKET_LAB_STRATEGIES = {
    "20-day breakout": (s_breakout20, "trend"),
    "55-day breakout (Turtle)": (s_breakout55, "trend"),
    "52-week high + volume": (s_52wk, "trend"),
    "Pullback to 20 EMA": (s_pullback20, "trend"),
    "Pullback to 50 SMA": (s_pullback50, "trend"),
    "RSI(2) dip": (s_rsi2, "mr"),
    "3 down days in uptrend": (s_3down, "mr"),
    "Close under lower Bollinger": (s_bb_low, "mr"),
    "Volatility squeeze break": (s_squeeze, "trend"),
    "NR7 breakout": (s_nr7, "trend"),
    "Inside-day breakout": (s_inside, "trend"),
    "Bull flag": (s_flag, "trend"),
    "EMA20/SMA50 cross": (s_ema_cross, "trend"),
    "Golden cross": (s_golden, "trend"),
    "MACD cross > 0": (s_macd, "trend"),
    "Supertrend flip": (s_supertrend, "trend"),
    "ADX trend dip-buy": (s_adx, "trend"),
    "Bullish engulfing @EMA": (s_engulf, "trend"),
    "Hammer @MA": (s_hammer, "trend"),
    "Pocket pivot": (s_pocket, "trend"),
    "Earnings-style gap & go": (s_gap_go, "trend"),
    "VCP tightening break": (s_vcp, "trend"),
    "RS leader dip-buy": (s_rs_leader, "trend"),
    "Triple RSI 5-Day Washout": (s_triple_rsi, "mr"),
}


# -----------------------------------------------------------------------------
# 5. Forward Execution & Exit Simulation Engine
# -----------------------------------------------------------------------------
def simulate_forward_trade(f: Dict[str, Any], ie: int, stop: float, mode: str = "trail3") -> Tuple[int, float, int]:
    """
    Simulates forward execution from day ie's open.
    Returns: (exit_index, exit_price, holding_days)
    """
    o, h, l, c, atr = f["o"], f["h"], f["l"], f["c"], f["atr"]
    entry_price = o[ie]
    risk = entry_price - stop
    n = f["n"]

    target = {"rr2_20": entry_price + 2.0 * risk, "rr3_40": entry_price + 3.0 * risk}.get(mode)
    max_days = {"rr2_20": 20, "rr3_40": 40, "time5": 5, "time10": 10, "mr5": 10, "trail3": 120, "ema20": 120}.get(mode, 60)

    cur_stop, peak = stop, entry_price

    for j in range(ie, min(n, ie + max_days)):
        # Check gap through stop at open
        if j > ie and o[j] <= cur_stop:
            return j, o[j], j - ie
        # Check stop loss hit
        if l[j] <= cur_stop:
            return j, cur_stop, j - ie
        # Check target hit
        if target is not None and h[j] >= target:
            fill_price = max(target, o[j]) if j > ie else target
            return j, fill_price, j - ie
        # Mean reversion exit: close above 5 SMA or RSI > 50
        if mode == "mr5" and (c[j] > f["sma5"][j] or f["rsi5"][j] > 50.0):
            return j, c[j], j - ie
        # Trend exit: close below 20 EMA
        if mode == "ema20" and c[j] < f["ema20"][j] and j > ie:
            return j, c[j], j - ie
        # Chandelier Trail: 3 ATR below highest high, ratchet to breakeven at 1R
        if mode == "trail3":
            peak = max(peak, c[j])
            if peak >= entry_price + risk:
                cur_stop = max(cur_stop, entry_price)
            cur_stop = max(cur_stop, peak - 3.0 * atr[j])

    j = min(n - 1, ie + max_days - 1)
    return j, c[j], j - ie


# -----------------------------------------------------------------------------
# 6. Full Suite Multi-Symbol Backtester
# -----------------------------------------------------------------------------
def run_market_lab_backtest(
    symbols: Optional[List[str]] = None,
    period: str = "2y",
    exit_mode: str = "trail3",
    notional_per_trade: float = 100000.0,
    strategy_names: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Executes backtest across all 24 strategies on real historical NSE data.
    Applies exact statutory delivery friction (STT, GST, DP fee, slippage).
    """
    if not symbols:
        symbols = ["MCX", "DIXON", "TRENT", "RELIANCE", "TCS", "INFY", "POLYCAB", "HAL"]

    active_strategies = {
        k: v for k, v in MARKET_LAB_STRATEGIES.items()
        if (strategy_names is None or k in strategy_names)
    }

    logger.info(f"Running Market-Lab 24-strategy backtest for {len(symbols)} symbols over {period} (exit={exit_mode})...")

    days = _period_to_days(period)

    # Fetch Nifty benchmark (Angel One SmartAPI primary, Yahoo fallback)
    nifty_df = None
    try:
        nifty_df = fetch_ohlcv_angel_first("^NSEI", days=days)
    except Exception as e:
        logger.warning(f"Could not fetch ^NSEI: {e}")

    cost_pct = get_statutory_friction_pct(notional_per_trade)

    # Strategy result accumulators
    strat_results = {
        name: {
            "name": name,
            "category": kind,
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "gross_returns": [],
            "net_returns": [],
            "holding_days": [],
            "win_rate_pct": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "net_expectancy_pct": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_pct": 0.0
        }
        for name, (_, kind) in active_strategies.items()
    }

    for sym in symbols:
        clean_s = sym.strip().upper().replace(".NS", "").replace(".BO", "")
        try:
            hist = fetch_ohlcv_angel_first(clean_s, days=days)
            if hist is None or hist.empty or len(hist) < 60:
                continue

            f = extract_swing_features(hist, nifty_df)

            for name, (strat_fn, _) in active_strategies.items():
                sig, stop = strat_fn(f)
                sig_indices = np.where(sig)[0]

                # Prevent overlapping trades in the same stock for the same strategy
                last_exit = -1
                for idx in sig_indices:
                    if idx < 20 or idx <= last_exit or idx + 1 >= f["n"]:
                        continue

                    entry_bar = idx + 1
                    initial_stop = stop[idx]
                    if not np.isfinite(initial_stop) or initial_stop >= f["o"][entry_bar]:
                        continue

                    exit_bar, exit_p, hold_d = simulate_forward_trade(f, entry_bar, initial_stop, mode=exit_mode)
                    last_exit = exit_bar

                    entry_p = f["o"][entry_bar]
                    gross_ret = ((exit_p - entry_p) / entry_p) * 100.0
                    net_ret = gross_ret - (cost_pct * 100.0)

                    acc = strat_results[name]
                    acc["trades"] += 1
                    acc["gross_returns"].append(gross_ret)
                    acc["net_returns"].append(net_ret)
                    acc["holding_days"].append(hold_d)

                    if net_ret > 0:
                        acc["wins"] += 1
                    else:
                        acc["losses"] += 1

        except Exception as e:
            logger.warning(f"Error backtesting {sym}: {e}")

    # Compile institutional statistics
    final_strategies = []
    for name, acc in strat_results.items():
        total_tr = acc["trades"]
        if total_tr > 0:
            w_rets = [r for r in acc["net_returns"] if r > 0]
            l_rets = [r for r in acc["net_returns"] if r <= 0]

            acc["win_rate_pct"] = round((acc["wins"] / total_tr) * 100.0, 1)
            acc["avg_win_pct"] = round(float(np.mean(w_rets)), 2) if w_rets else 0.0
            acc["avg_loss_pct"] = round(float(abs(np.mean(l_rets))), 2) if l_rets else 0.0

            p_w = acc["wins"] / total_tr
            p_l = acc["losses"] / total_tr
            acc["net_expectancy_pct"] = round((p_w * acc["avg_win_pct"]) - (p_l * acc["avg_loss_pct"]), 2)

            sum_gains = sum(w_rets)
            sum_losses = abs(sum(l_rets))
            acc["profit_factor"] = round(sum_gains / sum_losses, 2) if sum_losses > 0 else (9.99 if sum_gains > 0 else 0.0)

            # Max drawdown calculation
            cum_returns = np.cumsum(acc["net_returns"])
            running_max = np.maximum.accumulate(cum_returns)
            drawdowns = running_max - cum_returns
            acc["max_drawdown_pct"] = round(float(np.max(drawdowns)), 2) if len(drawdowns) > 0 else 0.0
        else:
            acc["win_rate_pct"] = 0.0
            acc["profit_factor"] = 0.0

        # Strip bulky raw arrays from output JSON
        clean_strat = dict(acc)
        clean_strat.pop("gross_returns", None)
        clean_strat.pop("net_returns", None)
        clean_strat.pop("holding_days", None)
        final_strategies.append(clean_strat)

    # Sort strategies by Profit Factor descending
    final_strategies.sort(key=lambda s: (s["profit_factor"], s["net_expectancy_pct"]), reverse=True)

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "universe_size": len(symbols),
        "symbols_tested": symbols,
        "period": period,
        "exit_mode": exit_mode,
        "statutory_friction_pct": round(cost_pct * 100.0, 3),
        "total_strategies": len(final_strategies),
        "ranked_strategies": final_strategies
    }


# -----------------------------------------------------------------------------
# 7. Live Market Scanner (Evaluates Today's Latest Candle across Universe)
# -----------------------------------------------------------------------------
def scan_live_market_lab_setups(symbols: List[str]) -> List[Dict[str, Any]]:
    """
    Scans the latest market candle across all 24 strategies for live triggers.
    Returns list of active actionable swing setups.
    """
    active_setups = []

    for sym in symbols:
        clean_s = sym.strip().upper().replace(".NS", "").replace(".BO", "")
        try:
            hist = fetch_ohlcv_angel_first(clean_s, days=365)
            if hist is None or hist.empty or len(hist) < 50:
                continue

            f = extract_swing_features(hist)
            last_idx = f["n"] - 1

            for name, (strat_fn, kind) in MARKET_LAB_STRATEGIES.items():
                sig, stop = strat_fn(f)
                if sig[last_idx]:
                    entry_p = float(f["c"][last_idx])
                    sl_p = float(stop[last_idx])
                    if not np.isfinite(sl_p):
                        sl_p = round(entry_p * 0.965, 2)
                    risk = entry_p - sl_p
                    t1_p = round(entry_p + (risk * 2.0), 2)
                    t2_p = round(entry_p + (risk * 3.5), 2)

                    active_setups.append({
                        "symbol": clean_s,
                        "strategy": name,
                        "category": kind,
                        "current_price": entry_p,
                        "stop_loss": round(sl_p, 2),
                        "target_1": t1_p,
                        "target_2": t2_p,
                        "risk_pct": round(((entry_p - sl_p) / entry_p) * 100.0, 2),
                        "atr": round(float(f["atr"][last_idx]), 2),
                        "timestamp": datetime.now(timezone.utc).isoformat()
                    })
        except Exception as e:
            logger.warning(f"Error scanning live setup for {sym}: {e}")

    return active_setups
