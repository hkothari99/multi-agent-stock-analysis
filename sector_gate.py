"""
Sector Gating Filter (sector_gate.py)
======================================
Before any strategy BUY signal passes the risk gate, confirms the stock's sector
index is above its 20-week EMA (uptrend). Suppresses signals in downtrending sectors.

Usage:
    from sector_gate import get_sector_gate_verdict, screen_signals_through_sector_gate

    # Check a single stock
    is_ok, reason = get_sector_gate_verdict("RELIANCE.NS", "Energy")

    # Filter a list of strategy signals
    filtered = screen_signals_through_sector_gate(signals, sector="IT")
"""

import os
import re
import time
import logging
from typing import Tuple, Optional, List, Dict, Any

logger = logging.getLogger("sector_gate")

# In-process cache for sector uptrend status (30-min TTL)
_SECTOR_CACHE: Dict[str, dict] = {}
_CACHE_TTL = 1800  # 30 minutes

# Maps sector name strings (from data_sources bundle) to NSE sectoral index tickers
SECTOR_INDEX_MAP = {
    "Bank": "^NSEBANK",
    "Banking": "^NSEBANK",
    "Financial Services": "^CNXFIN",
    "NBFC": "^CNXFIN",
    "IT": "^CNXIT",
    "Technology": "^CNXIT",
    "Software": "^CNXIT",
    "Pharma": "^CNXPHARMA",
    "Healthcare": "^CNXPHARMA",
    "Drugs": "^CNXPHARMA",
    "Auto": "^CNXAUTO",
    "Automobile": "^CNXAUTO",
    "Vehicle": "^CNXAUTO",
    "FMCG": "^CNXFMCG",
    "Consumer": "^CNXFMCG",
    "Realty": "^CNXREALTY",
    "Real Estate": "^CNXREALTY",
    "Metal": "^CNXMETAL",
    "Steel": "^CNXMETAL",
    "Mining": "^CNXMETAL",
    "Energy": "^CNXENERGY",
    "Power": "^CNXENERGY",
    "Oil": "^CNXENERGY",
    "Gas": "^CNXENERGY",
    "PSU": "^CNXPSUBANK",
    "Media": "^CNXMEDIA",
    "Infra": "^CNXINFRA",
    "Infrastructure": "^CNXINFRA",
    "Capital Goods": "^CNXINFRA",   # ^CNXCAPITALGD not on yfinance; use Infra as proxy
    "Defence": "^CNXINFRA",
    "Commodity": "^CNXMETAL",
    "Chemicals": "^CNXPHARMA",
}


def _get_sector_ticker(sector: str) -> Optional[str]:
    """Find the NSE sectoral index ticker for a given sector string using word-boundary matching."""
    if not sector:
        return None
    sector_clean = sector.strip()
    if sector_clean in SECTOR_INDEX_MAP:
        return SECTOR_INDEX_MAP[sector_clean]
    # Word-boundary scan (prevents 'IT' matching 'Utilities'/'Capital')
    sector_lower = sector_clean.lower()
    for key, ticker in SECTOR_INDEX_MAP.items():
        if re.search(rf"\b{re.escape(key.lower())}\b", sector_lower):
            return ticker
    return None


def is_sector_in_uptrend(sector: str) -> Tuple[bool, str]:
    """
    Check if the given sector's index is above its 20-week EMA (uptrend confirmed).

    Returns:
        (bool, str): (is_uptrend, reason_string)

    Pass-through cases (returns True):
        - Sector not in map (unknown sector)
        - yfinance data unavailable
        - Any exception during fetch
    """
    ticker = _get_sector_ticker(sector)
    if not ticker:
        return True, f"Sector '{sector}' not mapped — gate bypassed (allow)"

    # Check cache
    cache_key = ticker
    cached = _SECTOR_CACHE.get(cache_key)
    if cached and (time.time() - cached["ts"]) < _CACHE_TTL:
        return cached["uptrend"], cached["reason"]

    try:
        close = None
        # Primary: Angel One AMXIDX daily candles resampled to weekly
        try:
            from angel_data_client import fetch_ohlcv_angel_first
            df_daily = fetch_ohlcv_angel_first(ticker, days=365, interval="ONE_DAY", fallback_to_yahoo=False)
            if df_daily is not None and not df_daily.empty and "Close" in df_daily:
                weekly = df_daily["Close"].resample("W-FRI").last().dropna()
                if len(weekly) >= 20:
                    close = weekly
        except Exception:
            close = None

        if close is None or len(close) < 20:
            import yfinance as yf
            df = yf.download(ticker, period="52wk", interval="1wk",
                             auto_adjust=True, progress=False, timeout=10)
            if df is not None and not df.empty and len(df) >= 20:
                close = df["Close"].squeeze().dropna()

        if close is None or len(close) < 20:
            result = (True, f"Sector data unavailable for {ticker} — gate bypassed")
        else:
            ema_20w = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
            last_close = float(close.iloc[-1])
            is_up = last_close > ema_20w
            pct_vs_ema = ((last_close - ema_20w) / ema_20w) * 100
            if is_up:
                result = (True,
                          f"{ticker} is {pct_vs_ema:+.1f}% above 20W EMA — sector UPTREND confirmed")
            else:
                result = (False,
                          f"{ticker} is {pct_vs_ema:+.1f}% below 20W EMA — sector DOWNTREND, BUY suppressed")

    except Exception as e:
        logger.debug(f"Sector gate check failed for {ticker}: {e}")
        result = (True, f"Sector gate error ({type(e).__name__}) — gate bypassed")

    # Cache result
    _SECTOR_CACHE[cache_key] = {
        "uptrend": result[0],
        "reason": result[1],
        "ts": time.time()
    }
    return result


def get_sector_gate_verdict(symbol: str, sector: str) -> Tuple[bool, str]:
    """
    Full sector gate check for a stock symbol.

    Args:
        symbol: Stock ticker e.g. "RELIANCE.NS"
        sector: Sector name from the evidence bundle e.g. "Energy"

    Returns:
        (should_allow_buy: bool, reason: str)
    """
    is_up, reason = is_sector_in_uptrend(sector)
    if not is_up:
        logger.info(f"[SECTOR GATE] {symbol} ({sector}): BLOCKED — {reason}")
    else:
        logger.debug(f"[SECTOR GATE] {symbol} ({sector}): PASS — {reason}")
    return is_up, reason


def screen_signals_through_sector_gate(signals: List[Dict[str, Any]],
                                        sector: str) -> List[Dict[str, Any]]:
    """
    Filter a list of strategy signal dicts through the sector gate.
    BUY signals in a downtrending sector are downgraded (triggered=False).
    WATCH/AVOID signals pass through unchanged.

    Args:
        signals: List of strategy signal dicts (from default_registry.evaluate_all())
        sector: Sector name string

    Returns:
        Filtered/annotated list of signal dicts
    """
    is_up, reason = is_sector_in_uptrend(sector)
    if is_up:
        return signals  # Sector uptrending — all signals pass through

    # Sector is in downtrend — downgrade triggered BUY signals to blocked
    filtered = []
    for sig in signals:
        if sig.get("triggered", False):
            sig = dict(sig)  # don't mutate original
            sig["triggered"] = False
            sig["sector_gate_blocked"] = True
            sig["sector_gate_reason"] = reason
            sig["confidence"] = max(0, sig.get("confidence", 5) - 3)
        filtered.append(sig)
    return filtered


def get_sector_summary() -> Dict[str, dict]:
    """
    Returns a summary of all tracked sectors and their uptrend status.
    Useful for the dashboard sector heatmap.
    """
    unique_tickers = {}
    for sector_name, ticker in SECTOR_INDEX_MAP.items():
        if ticker not in unique_tickers:
            unique_tickers[ticker] = sector_name

    summary = {}
    for ticker, sector_name in unique_tickers.items():
        is_up, reason = is_sector_in_uptrend(sector_name)
        summary[ticker] = {
            "sector": sector_name,
            "uptrend": is_up,
            "reason": reason,
        }
    return summary
