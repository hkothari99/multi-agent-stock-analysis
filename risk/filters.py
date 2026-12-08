"""
Institutional Risk Filters & Pre-Trade Sanity Checks.
Enforces:
1. Earnings Blackout (<48h window).
2. Circuit Band freeze detection (5%, 10%, 20%).
3. Sector concentration limits (max 2 positions/sector).
4. Data staleness during NSE market hours.
"""

from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Tuple, Optional


def is_market_hours_ist() -> bool:
    """Checks whether current time is within Indian NSE trading hours (09:15 to 15:30 IST Mon-Fri)."""
    now_utc = datetime.now(timezone.utc)
    ist = now_utc + timedelta(hours=5, minutes=30)
    if ist.weekday() >= 5:
        return False
    market_open = ist.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = ist.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= ist <= market_close


def check_earnings_blackout(symbol: str, headlines: Optional[List[str]] = None) -> Tuple[bool, str]:
    """Blocks entry if quarterly earnings announcement or board meeting is within 48 hours."""
    headlines = headlines or []
    alert_keywords = [
        "q3 results", "q4 results", "q2 results", "q1 results",
        "quarterly results", "board meeting to consider financial",
        "financial results today", "board meeting on"
    ]
    for h in headlines:
        h_low = str(h).lower()
        if any(kw in h_low for kw in alert_keywords):
            return True, f"Earnings / board meeting headline detected: '{h[:60]}...'. Binary event risk."

    return False, "No imminent earnings blackout detected."


def check_circuit_band(
    day_change_pct: float,
    day_high: float,
    day_low: float,
    live_price: float
) -> Tuple[bool, str]:
    """Checks if stock is locked in upper/lower circuit limit (5%, 10%, or 20%)."""
    abs_chg = abs(day_change_pct)
    near_circuit = (
        (4.85 <= abs_chg <= 5.15) or
        (9.80 <= abs_chg <= 10.20) or
        (19.70 <= abs_chg <= 20.20)
    )
    flat_range = (day_high > 0 and day_low > 0 and abs(day_high - day_low) / max(day_high, 0.01) < 0.002)

    if near_circuit and flat_range:
        return True, f"Stock is locked in Circuit Band ({day_change_pct:+.2f}%). Trapped liquidity risk."
    if abs_chg >= 19.8:
        return True, f"Upper circuit reached ({day_change_pct:+.2f}%). Buying prohibited."

    return False, "Normal liquidity band."


def check_sector_concentration(
    sector: str,
    open_positions: List[Dict[str, Any]],
    max_per_sector: int = 2
) -> Tuple[bool, str]:
    """Ensures portfolio does not exceed maximum concurrent positions in any single sector."""
    if not sector or sector.lower() in ("unknown", "n/a", "other"):
        return False, "Sector unconstrained."

    same_sector_count = 0
    for p in open_positions:
        p_sec = p.get("sector") or p.get("notes", "")
        if sector.lower() in str(p_sec).lower():
            same_sector_count += 1

    if same_sector_count >= max_per_sector:
        return True, f"Sector concentration limit reached ({same_sector_count}/{max_per_sector} in {sector})."
    return False, f"Sector exposure safe ({same_sector_count}/{max_per_sector})."


def check_data_staleness(latest_candle_time: Optional[Any], max_delay_minutes: int = 20) -> Tuple[bool, int, str]:
    """
    Checks if live data feed is delayed by > max_delay_minutes during NSE market hours.
    Handles IST naive timestamps and recognizes today's daily candles (00:00:00) as fresh.
    """
    if not is_market_hours_ist():
        return False, 0, "Market closed. EOD / historical data is valid."

    if latest_candle_time is None:
        return True, 999, "No candle timestamp present in evidence bundle."

    try:
        ist = timezone(timedelta(hours=5, minutes=30))
        now_ist = datetime.now(ist)
        if hasattr(latest_candle_time, "to_pydatetime"):
            c_time = latest_candle_time.to_pydatetime()
        elif isinstance(latest_candle_time, datetime):
            c_time = latest_candle_time
        else:
            c_time = datetime.fromisoformat(str(latest_candle_time).replace("Z", "+00:00"))

        if c_time.tzinfo is None:
            c_time = c_time.replace(tzinfo=ist)
        else:
            c_time = c_time.astimezone(ist)

        if c_time.date() == now_ist.date():
            if c_time.hour == 0 and c_time.minute == 0:
                return False, 0, "Data is fresh (Today's live market session)."
            age_seconds = (now_ist - c_time).total_seconds()
            age_minutes = int(max(0, age_seconds // 60))
            if age_minutes > max_delay_minutes:
                return True, age_minutes, f"Data is stale: latest candle is {age_minutes}m old (> {max_delay_minutes}m limit)."
            return False, age_minutes, f"Data is fresh ({age_minutes}m old)."

        days_old = (now_ist.date() - c_time.date()).days
        return True, max(1, days_old) * 1440, f"Data is {days_old} day(s) stale; today's market candle not yet received."
    except Exception as e:
        return True, 999, f"Invalid candle timestamp format: {e}"
