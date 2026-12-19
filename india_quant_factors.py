"""
NSE Cross-Sectional Quant Alpha Factors, Delivery Execution Guard & NIFTY 100 Sync.
===================================================================================
Adapted cleanly from HKUDS/Vibe-Trading (`src/factors/zoo/academic/`,
`src/factors/universes/nifty100.py`, and `backtest/engines/india_equity.py`) for
Indian NSE/BSE equities using Angel One SmartAPI primary data + Yahoo `.NS` fallback.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

logger = logging.getLogger("india_quant_factors")

_NIFTY100_URLS = (
    "https://archives.nseindia.com/content/indices/ind_nifty100list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_nifty100list.csv",
)
_ROSTER_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_BENCH_CACHE: Dict[tuple, Tuple[float, Dict[str, Any]]] = {}

FACTOR_CATALOG: List[Dict[str, str]] = [
    {
        "id": "academic_high52w",
        "name": "52-Week High Proximity",
        "reference": "George & Hwang (2004)",
        "theme": "momentum",
        "description": "Close / 252-day high cross-sectional z-score; captures institutional anchoring near highs.",
    },
    {
        "id": "academic_carhart_mom",
        "name": "Carhart 12M-1M Momentum",
        "reference": "Carhart (1997)",
        "theme": "momentum",
        "description": "Skip-month 252D-to-21D return avoiding short-term reversal noise.",
    },
    {
        "id": "academic_bab",
        "name": "Betting Against Beta (BAB)",
        "reference": "Frazzini & Pedersen (2014)",
        "theme": "low_volatility",
        "description": "Inverse 252D beta vs basket; rewards steady risk-adjusted compounders.",
    },
    {
        "id": "academic_strev",
        "name": "Short-Term 21D Reversal",
        "reference": "Jegadeesh (1990)",
        "theme": "mean_reversion",
        "description": "Inverse 21D return highlighting oversold pullback bounce candidates.",
    },
    {
        "id": "academic_retskew",
        "name": "Inverse Return Skewness",
        "reference": "Harvey & Siddique (2000)",
        "theme": "skewness",
        "description": "Negative 60D return skew favoring non-lottery steady trenders.",
    },
    {
        "id": "academic_illiq",
        "name": "Amihud Liquidity/Impact",
        "reference": "Amihud (2002)",
        "theme": "liquidity",
        "description": "Trailing 21D |daily return| per INR Crore traded volume (institutional impact score).",
    },
]


def _finite(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _cross_sectional_zscore(df: pd.DataFrame) -> pd.DataFrame:
    mean = df.mean(axis=1, skipna=True)
    std = df.std(axis=1, ddof=1, skipna=True)
    centered = df.sub(mean, axis=0)
    res = centered.div(std.where(std > 1e-12), axis=0)
    return res.replace([np.inf, -np.inf], np.nan)


# ---------------------------------------------------------------------------
# Strict NSE Cash-Equity Delivery Rule Checker (adapted from india_equity.py)
# ---------------------------------------------------------------------------

def can_execute_nse_delivery(
    *,
    direction: int,
    bar_date: Any,
    entry_date: Any = None,
    close_price: Optional[float] = None,
    prev_close: Optional[float] = None,
    pct_change: Optional[float] = None,
    price_limit: Optional[float] = 0.20,
    allow_short: bool = False,
) -> Tuple[bool, str]:
    """
    Enforce NSE cash-equity delivery rules matching SEBI/NSE spot market mechanics:
      1. Retail delivery cannot hold overnight short positions (`direction == -1`).
      2. T+1 settlement lock: shares bought today (`entry_date == bar_date`) cannot be
         closed as delivery on the same bar (`direction == 0`).
      3. Upper/lower circuit limit lock: buys blocked at upper band, sells blocked at lower band.
    Returns (allowed, reason).
    """
    if direction == -1 and not allow_short:
        return False, "nse_delivery_short_blocked"

    if direction == 0 and entry_date is not None and bar_date is not None:
        b_d = bar_date.date() if hasattr(bar_date, "date") else pd.Timestamp(bar_date).date()
        e_d = entry_date.date() if hasattr(entry_date, "date") else pd.Timestamp(entry_date).date()
        if b_d == e_d:
            return False, "nse_t1_settlement_same_day_exit_blocked"

    if price_limit and price_limit > 0:
        move = pct_change
        if move is None and close_price is not None and prev_close is not None and prev_close > 0:
            move = (close_price - prev_close) / prev_close
        if move is not None and math.isfinite(move):
            tol = float(price_limit) - 0.002
            if direction > 0 and move >= tol:
                return False, f"upper_circuit_lock ({move * 100:.2f}%)"
            if direction == 0 and move <= -tol:
                return False, f"lower_circuit_lock ({move * 100:.2f}%)"

    return True, "ok"


# ---------------------------------------------------------------------------
# Cross-Sectional Quant Factors Engine
# ---------------------------------------------------------------------------

def compute_academic_factor_scores(
    closes: pd.DataFrame,
    volumes: Optional[pd.DataFrame] = None,
    benchmark_closes: Optional[pd.Series] = None,
    min_history_override: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compute latest cross-sectional Vibe-Trading academic quant factor scores across NSE tickers.
    Expects wide Close (and optional Volume) DataFrames indexed by trading date.
    Supports graceful shorter windows (>= 65 bars) while tagging full 252D canonical coverage.
    """
    if closes is None or closes.empty:
        return {"status": "error", "error": "Close panel is empty", "rows": []}

    close = closes.dropna(axis=1, how="all").sort_index()
    if close.shape[1] < 2:
        return {"status": "error", "error": "Need at least 2 symbols for cross-sectional ranking", "rows": []}

    n_bars = len(close)
    win_252 = min(252, max(60, n_bars - 1)) if min_history_override is None else min_history_override
    canonical_252 = n_bars >= 253

    returns = close.pct_change(fill_method=None)

    # 1. George-Hwang 52W-High proximity: close / rolling_max(window)
    rolling_high = close.rolling(window=win_252, min_periods=min(40, win_252)).max()
    f_high52w = _cross_sectional_zscore(close.div(rolling_high.where(rolling_high > 0)))

    # 2. Carhart 12M-1M Skip-Month Momentum: (close[t-21] - close[t-win]) / close[t-win]
    c_21 = close.shift(21)
    c_long = close.shift(win_252)
    mom_raw = (c_21 - c_long).div(c_long.where(c_long > 0))
    f_carhart = _cross_sectional_zscore(mom_raw)

    # 3. Frazzini-Pedersen Betting-Against-Beta: -Cov(r_i, r_m) / Var(r_m)
    if benchmark_closes is not None and len(benchmark_closes.dropna()) > 30:
        mkt_ret = benchmark_closes.reindex(close.index).pct_change(fill_method=None)
    else:
        mkt_ret = returns.mean(axis=1, skipna=True)
    mkt_var = mkt_ret.rolling(window=min(win_252, 120), min_periods=30).var()
    betas = {}
    for col in returns.columns:
        cov = returns[col].rolling(window=min(win_252, 120), min_periods=30).cov(mkt_ret)
        betas[col] = cov.div(mkt_var.where(mkt_var > 1e-12))
    beta_df = pd.DataFrame(betas, index=close.index)
    f_bab = _cross_sectional_zscore(-beta_df)

    # 4. Jegadeesh Short-Term 21D Reversal: -(close[t] - close[t-21]) / close[t-21]
    ret_21 = (close - c_21).div(c_21.where(c_21 > 0))
    f_strev = _cross_sectional_zscore(-ret_21)

    # 5. Harvey-Siddique Inverse 60D Return Skewness
    skew_60 = returns.rolling(window=min(60, max(25, n_bars // 2)), min_periods=20).skew()
    f_retskew = _cross_sectional_zscore(-skew_60)

    # 6. Amihud 21D Illiquidity: mean(|r_t| / (turnover in INR Cr))
    f_illiq = pd.DataFrame(np.nan, index=close.index, columns=close.columns)
    turnover_cr_last = pd.Series(np.nan, index=close.columns)
    if volumes is not None and not volumes.empty:
        vol_aligned = volumes.reindex_like(close).replace(0, np.nan)
        turnover_cr = (close * vol_aligned) / 1e7  # 1 Crore = 1e7 INR
        illiq_raw = returns.abs().div(turnover_cr.where(turnover_cr > 0))
        f_illiq = _cross_sectional_zscore(illiq_raw.rolling(window=21, min_periods=10).mean())
        turnover_cr_last = turnover_cr.tail(20).mean(axis=0)

    # Latest snapshot row
    rows: List[Dict[str, Any]] = []
    for sym in close.columns:
        s_high = _finite(f_high52w[sym].iloc[-1])
        s_mom = _finite(f_carhart[sym].iloc[-1])
        s_bab = _finite(f_bab[sym].iloc[-1])
        s_rev = _finite(f_strev[sym].iloc[-1])
        s_skew = _finite(f_retskew[sym].iloc[-1])
        s_ill = _finite(f_illiq[sym].iloc[-1])
        raw_beta = _finite(beta_df[sym].iloc[-1])
        raw_21d = _finite(ret_21[sym].iloc[-1] * 100.0 if _finite(ret_21[sym].iloc[-1]) is not None else None)
        raw_high_prox = _finite((close[sym].iloc[-1] / rolling_high[sym].iloc[-1] - 1.0) * 100.0) if rolling_high[sym].iloc[-1] > 0 else None
        adtv_cr = _finite(turnover_cr_last.get(sym))

        # Balanced composite prioritizing persistent momentum + 52W-high + low-beta + steady skew
        weighted_parts = [
            (s_high, 0.30),
            (s_mom, 0.30),
            (s_bab, 0.20),
            (s_skew, 0.10),
            (s_rev, 0.10),
        ]
        valid_pairs = [(v, w) for v, w in weighted_parts if v is not None]
        if valid_pairs:
            tot_w = sum(w for _, w in valid_pairs)
            comp_z = sum(v * w for v, w in valid_pairs) / tot_w
        else:
            comp_z = 0.0

        # Smooth 0-100 logistic rank score around z=0 -> 50
        alpha_score = round(100.0 / (1.0 + math.exp(-0.85 * comp_z)), 1)

        if (s_high or 0) > 0.5 and (s_mom or 0) > 0.5:
            profile = "Trend Momentum Leader"
        elif (s_bab or 0) > 0.6 and (raw_beta or 1.0) < 0.85:
            profile = "Low-Beta Compounder"
        elif (s_rev or 0) > 0.7:
            profile = "Short-Term Pullback Value"
        else:
            profile = "Balanced Cross-Sectional"

        rows.append({
            "symbol": sym.replace(".NS", "").replace(".BO", ""),
            "last_close": _finite(round(float(close[sym].iloc[-1]), 2)),
            "alpha_score": alpha_score,
            "composite_z": _finite(round(comp_z, 3)),
            "profile": profile,
            "factors": {
                "high52w_z": _finite(round(s_high, 2)) if s_high is not None else None,
                "carhart_mom_z": _finite(round(s_mom, 2)) if s_mom is not None else None,
                "bab_z": _finite(round(s_bab, 2)) if s_bab is not None else None,
                "strev_z": _finite(round(s_rev, 2)) if s_rev is not None else None,
                "retskew_z": _finite(round(s_skew, 2)) if s_skew is not None else None,
                "amihud_illiq_z": _finite(round(s_ill, 2)) if s_ill is not None else None,
            },
            "raw_metrics": {
                "dist_from_high_pct": round(raw_high_prox, 2) if raw_high_prox is not None else None,
                "ret_21d_pct": round(raw_21d, 2) if raw_21d is not None else None,
                "beta_252d": round(raw_beta, 2) if raw_beta is not None else None,
                "avg_turnover_cr": round(adtv_cr, 2) if adtv_cr is not None else None,
            },
        })

    rows.sort(key=lambda r: r["alpha_score"], reverse=True)
    for rank_i, row in enumerate(rows, start=1):
        row["rank"] = rank_i

    return {
        "status": "ok",
        "canonical_252d": canonical_252,
        "lookback_bars": n_bars,
        "universe_count": len(rows),
        "factors_catalog": FACTOR_CATALOG,
        "rankings": rows,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def scan_live_nse_quant_factors(symbols: Optional[List[str]] = None, days: int = 400) -> Dict[str, Any]:
    """Fetch Angel-first OHLCV data for NSE stocks and compute Vibe-Trading quant rankings."""
    from angel_data_client import fetch_ohlcv_angel_first

    if not symbols:
        symbols = [
            "RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK",
            "BHARTIARTL", "LT", "MCX", "DIXON", "TRENT",
            "HAL", "BEL", "CDSL", "MOTILALOFS", "SUNPHARMA",
        ]

    close_map: Dict[str, pd.Series] = {}
    vol_map: Dict[str, pd.Series] = {}
    for sym in symbols:
        clean = sym.strip().upper().replace(".NS", "").replace(".BO", "")
        df = fetch_ohlcv_angel_first(f"{clean}.NS", days=days)
        if df is not None and not df.empty and "Close" in df and len(df) >= 65:
            c = df["Close"].squeeze().dropna()
            c.index = pd.to_datetime(c.index).tz_localize(None).normalize()
            c = c[~c.index.duplicated(keep="last")]
            close_map[clean] = c
            if "Volume" in df:
                v = df["Volume"].squeeze().dropna()
                v.index = pd.to_datetime(v.index).tz_localize(None).normalize()
                v = v[~v.index.duplicated(keep="last")]
                vol_map[clean] = v

    if len(close_map) < 2:
        return {"status": "error", "error": "Insufficient NSE symbols loaded for factor cross-section."}

    nifty_df = fetch_ohlcv_angel_first("^NSEI", days=days)
    bench_s = None
    if nifty_df is not None and not nifty_df.empty and "Close" in nifty_df:
        bench_s = nifty_df["Close"].squeeze().dropna()
        bench_s.index = pd.to_datetime(bench_s.index).tz_localize(None).normalize()
        bench_s = bench_s[~bench_s.index.duplicated(keep="last")]

    closes_df = pd.DataFrame(close_map).sort_index()
    vols_df = pd.DataFrame(vol_map).sort_index() if vol_map else None
    return compute_academic_factor_scores(closes_df, volumes=vols_df, benchmark_closes=bench_s)


# ---------------------------------------------------------------------------
# Official NIFTY 100 Roster Sync (adapted from Vibe-Trading nifty100.py)
# ---------------------------------------------------------------------------

def sync_nifty100_roster(timeout: int = 4) -> Dict[str, Any]:
    """
    Fetch current official NIFTY 100 constituents & Industry tags from NSE Indices CSVs
    (cached 6h in memory), falling back cleanly to `sector_rotation.SECTOR_MAP` when NSE blocks cloud IPs.
    """
    import time as _time
    now_ts = _time.time()
    if _ROSTER_CACHE["data"] is not None and (now_ts - _ROSTER_CACHE["ts"]) < 21600:
        return _ROSTER_CACHE["data"]

    failures: List[Dict[str, str]] = []
    for url in _NIFTY100_URLS:
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; QuantTerminal/1.0)"},
                timeout=timeout,
            )
            resp.raise_for_status()
            raw = resp.content
            table = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False)
            table.columns = table.columns.str.strip()
            if "Symbol" not in table.columns:
                raise ValueError("Missing Symbol column in NSE CSV")
            symbols: List[str] = []
            industries: Dict[str, str] = {}
            for _, row in table.iterrows():
                sym = str(row["Symbol"]).strip().upper().removesuffix(".NS")
                if sym:
                    symbols.append(sym)
                    if "Industry" in table.columns and str(row["Industry"]).strip():
                        industries[sym] = str(row["Industry"]).strip()
            if len(symbols) >= 90:
                res = {
                    "status": "ok",
                    "source": url,
                    "fallback_used": False,
                    "count": len(symbols),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "retrieved_at": datetime.now(timezone.utc).isoformat(),
                    "symbols": symbols,
                    "industries": industries,
                }
                _ROSTER_CACHE["ts"] = now_ts
                _ROSTER_CACHE["data"] = res
                return res
        except Exception as exc:
            failures.append({"url": url, "error": str(exc)[:120]})

    # Clean offline/cloud-blocked fallback to verified local map
    try:
        from sector_rotation import SECTOR_MAP
        fallback_syms: List[str] = []
        fallback_ind: Dict[str, str] = {}
        for sec, tickers in SECTOR_MAP.items():
            for t in tickers:
                clean = t.replace(".NS", "").strip().upper()
                if clean not in fallback_ind:
                    fallback_syms.append(clean)
                    fallback_ind[clean] = sec
        res = {
            "status": "fallback",
            "source": "local_sector_map",
            "fallback_used": True,
            "count": len(fallback_syms),
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "symbols": fallback_syms,
            "industries": fallback_ind,
            "failures": failures,
        }
        _ROSTER_CACHE["ts"] = now_ts
        _ROSTER_CACHE["data"] = res
        return res
    except Exception as exc:
        return {"status": "error", "error": str(exc), "failures": failures, "symbols": [], "industries": {}}


# ---------------------------------------------------------------------------
# Indian Alpha Zoo IC / ICIR Benchmark (Vibe-Trading `alpha bench` for NIFTY 100)
# ---------------------------------------------------------------------------

def _rank_ic_series(factor_df: pd.DataFrame, fwd_ret_df: pd.DataFrame, min_cs: int = 8) -> pd.Series:
    """Compute cross-sectional Spearman Rank IC on each date between factor[t] and fwd_ret[t]."""
    common_idx = factor_df.index.intersection(fwd_ret_df.index)
    ics: Dict[Any, float] = {}
    for dt in common_idx:
        f_row = factor_df.loc[dt]
        r_row = fwd_ret_df.loc[dt]
        pair = pd.concat([f_row.rename("f"), r_row.rename("r")], axis=1).dropna()
        if len(pair) < min_cs:
            continue
        if pair["f"].nunique() < 2 or pair["r"].nunique() < 2:
            continue
        # Pure Pandas rank correlation == exact Spearman IC with zero scipy dependency
        ic = float(pair["f"].rank().corr(pair["r"].rank()))
        if math.isfinite(ic):
            ics[dt] = ic
    return pd.Series(ics)


def build_gtja_indian_alpha_zoo(
    close: pd.DataFrame,
    high: Optional[pd.DataFrame] = None,
    low: Optional[pd.DataFrame] = None,
    open_p: Optional[pd.DataFrame] = None,
    volume: Optional[pd.DataFrame] = None,
) -> Dict[str, Tuple[str, pd.DataFrame]]:
    """
    22 causal price/volume quantitative alphas (Academic + GTJA191/Alpha101-style cross-sectional
    expressions adapted to NSE OHLCV panels with zero lookahead).
    Returns {alpha_id: (theme_desc, signal_panel)}.
    """
    ret1 = close.pct_change(fill_method=None)
    hi = high if high is not None and not high.empty else close
    lo = low if low is not None and not low.empty else close
    op = open_p if open_p is not None and not open_p.empty else close
    vol = volume if volume is not None and not volume.empty else pd.DataFrame(1.0, index=close.index, columns=close.columns)

    mkt_ret = ret1.mean(axis=1, skipna=True)
    mkt_var_60 = mkt_ret.rolling(60, min_periods=20).var()
    beta_60 = pd.DataFrame(
        {c: ret1[c].rolling(60, min_periods=20).cov(mkt_ret).div(mkt_var_60.where(mkt_var_60 > 1e-12)) for c in close.columns},
        index=close.index,
    )

    alphas: Dict[str, Tuple[str, pd.DataFrame]] = {}
    # 1-6: Vibe-Trading Academic Zoo
    alphas["academic_high52w"] = ("Momentum: Close / 252D High (George-Hwang)", close.div(close.rolling(252, min_periods=60).max()))
    alphas["academic_carhart_mom"] = ("Momentum: 12M-1M Skip-Month Return (Carhart)", (close.shift(21) - close.shift(252)).div(close.shift(252)))
    alphas["academic_bab"] = ("Low-Beta: Inverse 60D Market Beta (BAB)", -beta_60)
    alphas["academic_strev"] = ("Reversal: Inverse 21D Return (Jegadeesh)", -(close / close.shift(21) - 1.0))
    alphas["academic_retskew"] = ("Skewness: Inverse 60D Return Skew (Harvey-Siddique)", -ret1.rolling(60, min_periods=20).skew())
    turnover_cr = (close * vol.replace(0, np.nan)) / 1e7
    alphas["academic_illiq"] = ("Liquidity: Amihud |r| / INR Cr Turnover (21D)", ret1.abs().div(turnover_cr.where(turnover_cr > 0)).rolling(21, min_periods=10).mean())

    # 7-22: GTJA-191 & Alpha-101 NSE Quant Factors (causal OHLCV)
    alphas["gtja_003_vwap_gap"] = ("Mean-Rev: Close vs Typical-Price 10D Bias", -(close - (hi + lo + close) / 3.0) / close.replace(0, np.nan))
    alphas["gtja_006_open_vol_trend"] = ("Trend: 5D ROC * Relative Volume 20D", (close / close.shift(5) - 1.0) * (vol / vol.rolling(20, min_periods=5).mean()))
    alphas["gtja_012_vol_price_div"] = ("Flow: -corr(Close, Volume, 10)", -close.rolling(10, min_periods=5).corr(vol))
    alphas["gtja_018_ma_ratio_20"] = ("Trend: Close / SMA20 Deviation", close.div(close.rolling(20, min_periods=10).mean()) - 1.0)
    alphas["gtja_020_roc_6d"] = ("Reversal: Inverse 6D Price Change", -(close / close.shift(6) - 1.0))
    alphas["gtja_024_roc_60d"] = ("Momentum: 60D Risk-Adjusted Return", (close / close.shift(60) - 1.0).div(ret1.rolling(60, min_periods=20).std()))
    alphas["gtja_031_ma12_pullback"] = ("Mean-Rev: (SMA12 - Close) / SMA12", (close.rolling(12, min_periods=6).mean() - close).div(close.rolling(12, min_periods=6).mean()))
    alphas["gtja_042_hl_vol_corr"] = ("Volatility: -std(High,10) * corr(High,Vol,10)", -hi.rolling(10, min_periods=5).std() * hi.rolling(10, min_periods=5).corr(vol))
    alphas["gtja_057_stoch_k"] = ("Oscillator: 9D Stochastic Position", (close - lo.rolling(9, min_periods=5).min()).div((hi.rolling(9, min_periods=5).max() - lo.rolling(9, min_periods=5).min()).replace(0, np.nan)))
    alphas["gtja_065_ma6_ratio"] = ("Reversal: SMA6 / Close", close.rolling(6, min_periods=3).mean().div(close))
    alphas["gtja_071_dist_ma24"] = ("Mean-Rev: -(Close - SMA24) / SMA24", -(close - close.rolling(24, min_periods=10).mean()).div(close.rolling(24, min_periods=10).mean()))
    alphas["gtja_080_vol_roc5"] = ("Flow: 5D Volume Acceleration", vol.pct_change(5, fill_method=None))
    alphas["gtja_088_roc20"] = ("Momentum: 20D Trailing Return", close / close.shift(20) - 1.0)
    alphas["gtja_095_vol_cv20"] = ("Flow: 20D Volume Stability (1 / CV)", vol.rolling(20, min_periods=10).mean().div(vol.rolling(20, min_periods=10).std().replace(0, np.nan)))
    alphas["alpha101_006_ov_corr"] = ("Microstructure: -corr(Open, Volume, 10)", -op.rolling(10, min_periods=5).corr(vol))
    alphas["alpha101_101_intraday_bar"] = ("Bar Strength: (Close - Open) / ((High - Low) + 0.01)", (close - op).div((hi - lo) + 0.01))

    return alphas


def bench_indian_alpha_zoo(
    closes: Optional[pd.DataFrame] = None,
    highs: Optional[pd.DataFrame] = None,
    lows: Optional[pd.DataFrame] = None,
    opens: Optional[pd.DataFrame] = None,
    volumes: Optional[pd.DataFrame] = None,
    *,
    start_date: str = "2018-01-01",
    end_date: str = "2025-12-31",
    forward_horizon: int = 5,
    top_n: int = 20,
    max_symbols: int = 50,
) -> Dict[str, Any]:
    """
    Indian equivalent of `vibe-trading alpha bench --zoo gtja191 --universe nifty100 --period 2018-2025 --top 20`.
    Scores 22 GTJA/Academic quant alphas cross-sectionally against non-overlapping next-day forward
    returns across NIFTY 100 constituents, ranking by Information Ratio (ICIR) with zero lookahead.
    """
    universe_meta: Dict[str, Any] = {"universe": "NIFTY 100 (NSE)", "period": f"{start_date}..{end_date}"}
    import time as _time
    uses_live = closes is None
    cache_key = (start_date, end_date, int(forward_horizon), int(top_n), int(max_symbols))
    if uses_live:
        cached = _BENCH_CACHE.get(cache_key)
        if cached and (_time.time() - cached[0]) < 1800:
            return cached[1]
        roster = sync_nifty100_roster(timeout=2)
        syms = roster.get("symbols") or []
        universe_meta["roster_source"] = roster.get("source")
        universe_meta["total_roster_count"] = len(syms)
        sample_syms = syms[:max_symbols]
        ns_syms = [f"{s}.NS" for s in sample_syms]
        import tempfile
        import yfinance as yf
        try:
            yf.set_tz_cache_location(tempfile.gettempdir())
        except Exception:
            pass
        raw = yf.download(ns_syms, start=start_date, end=end_date, auto_adjust=True, progress=False, group_by="column", threads=True)
        if raw is None or raw.empty:
            return {"status": "error", "error": "Failed to load NIFTY 100 OHLCV panel."}

        def _extract(field: str) -> pd.DataFrame:
            if isinstance(raw.columns, pd.MultiIndex) and field in raw.columns.get_level_values(0):
                sub = raw[field].copy()
            elif field in raw.columns:
                sub = raw[[field]].copy()
            else:
                return pd.DataFrame()
            sub.columns = [str(c).replace(".NS", "") for c in sub.columns]
            sub.index = pd.to_datetime(sub.index).tz_localize(None).normalize()
            return sub.dropna(axis=1, how="all").sort_index()

        closes = _extract("Close")
        highs = _extract("High")
        lows = _extract("Low")
        opens = _extract("Open")
        volumes = _extract("Volume")

    if closes is None or closes.empty or closes.shape[1] < 6:
        return {"status": "error", "error": "Need at least 6 NSE symbols for IC/ICIR benchmark."}

    # Strict next-bar-to-(t+horizon) forward returns: close[t+1+horizon] / close[t+1] - 1 shifted to t
    # i.e. forward return earned starting at close[t+1] over `forward_horizon` sessions (zero overlap with t!)
    fwd_ret = (closes.shift(-(forward_horizon + 1)) / closes.shift(-1)) - 1.0
    # Rebalance at `forward_horizon` non-overlapping step dates to prevent overlapping-window t-stat inflation
    eval_dates = closes.index[::forward_horizon]
    fwd_sampled = fwd_ret.reindex(eval_dates)

    alphas = build_gtja_indian_alpha_zoo(closes, high=highs, low=lows, open_p=opens, volume=volumes)
    results: List[Dict[str, Any]] = []
    ann_scale = math.sqrt(250.0 / float(max(1, forward_horizon)))

    for aid, (desc, panel) in alphas.items():
        sampled = panel.reindex(eval_dates)
        ic_s = _rank_ic_series(sampled, fwd_sampled, min_cs=max(5, min(10, closes.shape[1] // 2)))
        if len(ic_s) < 6:
            continue
        mean_ic = float(ic_s.mean())
        std_ic = float(ic_s.std(ddof=1)) if len(ic_s) > 1 else 0.0
        icir = (mean_ic / std_ic * ann_scale) if std_ic > 1e-9 else 0.0
        t_stat = (mean_ic / (std_ic / math.sqrt(len(ic_s)))) if std_ic > 1e-9 else 0.0
        win_rate = float((ic_s > 0).mean() * 100.0)
        if mean_ic >= 0.015 and abs(t_stat) >= 1.5:
            status_tag = "ALIVE"
        elif mean_ic <= -0.015 and abs(t_stat) >= 1.5:
            status_tag = "REVERSED"
        else:
            status_tag = "WEAK"

        results.append({
            "alpha_id": aid,
            "description": desc,
            "mean_ic": round(mean_ic, 4),
            "ic_std": round(std_ic, 4),
            "icir_ann": round(icir, 3),
            "abs_icir": round(abs(icir), 3),
            "t_stat": round(t_stat, 2),
            "ic_positive_pct": round(win_rate, 1),
            "observations": int(len(ic_s)),
            "status": status_tag,
        })

    results.sort(key=lambda r: r["abs_icir"], reverse=True)
    for i, r in enumerate(results, 1):
        r["rank"] = i

    out = {
        "status": "ok",
        "universe_meta": {
            **universe_meta,
            "symbols_evaluated": int(closes.shape[1]),
            "trading_bars": int(len(closes)),
            "date_start": str(closes.index[0])[:10],
            "date_end": str(closes.index[-1])[:10],
            "forward_horizon_days": forward_horizon,
        },
        "total_factors_tested": len(results),
        "top_factors": results[:top_n],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if uses_live:
        _BENCH_CACHE[cache_key] = (_time.time(), out)
    return out
