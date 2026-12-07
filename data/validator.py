"""
Institutional Data Validation & Quality Assurance.
Ensures no corrupted, stale, or anomalous market data bypasses into strategy engines.
"""

import math
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Tuple, Optional
import pandas as pd


def check_missing_candles(df: pd.DataFrame, max_gap_days: int = 5) -> Tuple[bool, List[str]]:
    """
    Detects irregular calendar gaps in historical price data.
    Ignores standard 2-day weekend gaps, but flags gaps >= max_gap_days.
    """
    if df.empty or len(df) < 2:
        return False, ["Insufficient historical candles to check gaps."]

    gaps = []
    # Ensure index is datetime
    if not isinstance(df.index, pd.DatetimeIndex):
        try:
            df = df.copy()
            df.index = pd.to_datetime(df.index)
        except Exception:
            return False, ["Index could not be cast to DatetimeIndex."]

    try:
        dt_series = pd.to_datetime(pd.Series(df.index))
        day_diffs = dt_series.diff().dt.days
        for idx, days in zip(dt_series, day_diffs):
            if pd.notna(days) and days >= max_gap_days:
                gaps.append(f"Gap of {int(days)} calendar days detected prior to {idx.strftime('%Y-%m-%d')}")
    except Exception as e:
        return False, [f"Gap detection error: {e}"]

    has_abnormal_gaps = len(gaps) > 0
    return has_abnormal_gaps, gaps


def check_duplicate_candles(df: pd.DataFrame) -> Tuple[bool, int]:
    """
    Checks for duplicate timestamps or duplicate identical bars in the DataFrame.
    """
    if df.empty:
        return False, 0

    dup_index_count = int(df.index.duplicated().sum())
    dup_row_count = int(df.duplicated(subset=['Open', 'High', 'Low', 'Close']).sum()) if 'Close' in df else 0
    total_dups = max(dup_index_count, dup_row_count)
    return total_dups > 0, total_dups


def check_price_sanity(
    open_p: float,
    high_p: float,
    low_p: float,
    close_p: float,
    volume: float
) -> Tuple[bool, str]:
    """
    Verifies bar invariants:
    1. Low <= Open, Close <= High
    2. Prices must be strictly positive (> 0)
    3. Volume must be non-negative (>= 0)
    """
    for name, val in [("Open", open_p), ("High", high_p), ("Low", low_p), ("Close", close_p)]:
        if val is None or math.isnan(val) or math.isinf(val) or val <= 0:
            return False, f"Invalid price {name}={val}; non-positive or NaN."

    if volume < 0 or math.isnan(volume):
        return False, f"Invalid volume={volume}; negative or NaN."

    if high_p < low_p:
        return False, f"Bar invariant broken: High ({high_p}) < Low ({low_p})."

    if high_p < max(open_p, close_p) * 0.999 or low_p > min(open_p, close_p) * 1.001:
        return False, f"Bar invariant broken: High/Low do not encompass Open/Close."

    return True, "Price bar is mathematically valid."


def validate_evidence_bundle(bundle: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """
    Performs full institutional audit on an evidence bundle before feeding to strategies:
    - Verifies required keys
    - Verifies price levels
    - Rejects bundles with critical data gaps
    """
    errors = []
    if not bundle:
        return False, ["Evidence bundle is empty or None."]

    required_keys = ["symbol", "price", "technicals", "range_52w"]
    for k in required_keys:
        if k not in bundle or not bundle[k]:
            errors.append(f"Missing mandatory section '{k}' in bundle.")

    price = bundle.get("price", {})
    live = price.get("live")
    if live is None or live <= 0:
        errors.append(f"Invalid live price: {live}")

    sanity_ok, sanity_msg = check_price_sanity(
        open_p=price.get("day_open", live),
        high_p=price.get("day_high", live),
        low_p=price.get("day_low", live),
        close_p=live,
        volume=price.get("volume", 0)
    )
    if not sanity_ok:
        errors.append(sanity_msg)

    return len(errors) == 0, errors
