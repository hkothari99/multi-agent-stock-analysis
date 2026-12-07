"""
NSE Official Market Calendar & Trading Session Engine.
Strictly excludes weekends (Saturday & Sunday) and official NSE/BSE holidays
from trading day counters, paper-trading trials, and automated scanners.
"""

from datetime import datetime, date, timedelta
from typing import Tuple, Dict, Any, List, Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")

# Official NSE / BSE Equity Trading Holidays (2024 - 2027)
# Grounded in official NSE circulars and gazetted market calendars.
NSE_HOLIDAYS: Dict[str, str] = {
    # 2024
    "2024-01-22": "Special Holiday (Ayodhya Pran Pratishtha)",
    "2024-01-26": "Republic Day",
    "2024-03-08": "Mahashivratri",
    "2024-03-25": "Holi",
    "2024-03-29": "Good Friday",
    "2024-04-11": "Id-Ul-Fitr (Ramadan Eid)",
    "2024-04-17": "Shri Ram Navami",
    "2024-05-01": "Maharashtra Day",
    "2024-05-20": "General Parliamentary Elections (Mumbai)",
    "2024-06-17": "Bakri Id (Eid ul-Adha)",
    "2024-07-17": "Muharram",
    "2024-08-15": "Independence Day",
    "2024-10-02": "Mahatma Gandhi Jayanti",
    "2024-11-01": "Diwali Laxmi Pujan (Muhurat Trading Only)",
    "2024-11-15": "Guru Nanak Jayanti",
    "2024-11-20": "Maharashtra Assembly Elections",
    "2024-12-25": "Christmas",

    # 2025
    "2025-02-26": "Mahashivratri",
    "2025-03-14": "Holi",
    "2025-03-31": "Id-Ul-Fitr (Ramadan Eid)",
    "2025-04-10": "Shri Mahavir Jayanti",
    "2025-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2025-04-18": "Good Friday",
    "2025-05-01": "Maharashtra Day",
    "2025-08-15": "Independence Day",
    "2025-08-27": "Ganesh Chaturthi",
    "2025-10-02": "Mahatma Gandhi Jayanti / Dussehra",
    "2025-10-21": "Diwali Laxmi Pujan (Muhurat Trading Only)",
    "2025-10-22": "Diwali-Balipratipada",
    "2025-11-05": "Prakash Gurpurb Sri Guru Nanak Dev Jayanti",
    "2025-12-25": "Christmas",

    # 2026 (Official NSE Circular Grounded)
    "2026-01-15": "Municipal Corporation Election - Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id (Eid ul-Adha)",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan (Muhurat Trading Only)",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev Jayanti",
    "2026-12-25": "Christmas",

    # 2027
    "2027-01-26": "Republic Day",
    "2027-03-23": "Holi",
    "2027-03-26": "Good Friday",
    "2027-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2027-05-01": "Maharashtra Day",
    "2027-08-15": "Independence Day",
    "2027-10-02": "Mahatma Gandhi Jayanti",
    "2027-10-09": "Dussehra",
    "2027-10-29": "Diwali Laxmi Pujan",
    "2027-11-14": "Prakash Gurpurb Sri Guru Nanak Dev Jayanti",
    "2027-12-25": "Christmas",
}


def to_date_object(d: Any) -> date:
    """Converts string, datetime, or date to a date object."""
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    if isinstance(d, str):
        # Support formats like YYYY-MM-DD or YYYY-MM-DD HH:MM:SS
        return datetime.strptime(d[:10], "%Y-%m-%d").date()
    raise ValueError(f"Unsupported date format: {d}")


def is_weekend(d: Any) -> bool:
    """Returns True if date is Saturday (5) or Sunday (6)."""
    dt = to_date_object(d)
    return dt.weekday() in (5, 6)


def get_holiday_name(d: Any) -> Optional[str]:
    """Returns official NSE holiday name if date is an exchange holiday, else None."""
    dt = to_date_object(d)
    date_str = dt.strftime("%Y-%m-%d")
    return NSE_HOLIDAYS.get(date_str)


def is_market_trading_day(d: Any) -> Tuple[bool, str]:
    """
    Evaluates whether a given date is an active NSE market trading day.
    Returns:
        (is_trading_day: bool, description: str)
    """
    dt = to_date_object(d)
    weekday_num = dt.weekday()

    if weekday_num == 5:
        return False, "Weekend (Saturday - Market Closed)"
    if weekday_num == 6:
        # Check if special Muhurat trading day (e.g. Diwali Sunday)
        date_str = dt.strftime("%Y-%m-%d")
        if "Muhurat" in NSE_HOLIDAYS.get(date_str, ""):
            return False, f"Weekend (Sunday - {NSE_HOLIDAYS[date_str]} - Non-Regular Session)"
        return False, "Weekend (Sunday - Market Closed)"

    date_str = dt.strftime("%Y-%m-%d")
    if date_str in NSE_HOLIDAYS:
        return False, f"NSE Official Holiday ({NSE_HOLIDAYS[date_str]})"

    return True, "Active Market Trading Session"


def get_next_trading_day(start_date: Any) -> date:
    """Returns the next active trading session date strictly after start_date."""
    curr = to_date_object(start_date) + timedelta(days=1)
    while True:
        is_td, _ = is_market_trading_day(curr)
        if is_td:
            return curr
        curr += timedelta(days=1)


def get_target_completion_date(start_date: Any, total_target_market_days: int = 30) -> date:
    """
    Calculates the exact calendar date of the Nth trading day from start_date.
    Properly skips all weekends and NSE holidays.
    """
    curr = to_date_object(start_date)
    trading_days_found = 0

    while True:
        is_td, _ = is_market_trading_day(curr)
        if is_td:
            trading_days_found += 1
            if trading_days_found >= total_target_market_days:
                return curr
        curr += timedelta(days=1)


def calculate_trial_market_days(
    start_date: Any,
    total_target_days: int = 30,
    as_of_date: Optional[Any] = None
) -> Dict[str, Any]:
    """
    Calculates accurate market trading day progression from start_date to as_of_date.
    Strictly excludes weekends (Saturdays, Sundays) and all official NSE holidays.
    """
    start_dt = to_date_object(start_date)
    as_of_dt = to_date_object(as_of_date) if as_of_date is not None else datetime.now(IST).date()

    if as_of_dt < start_dt:
        as_of_dt = start_dt

    curr = start_dt
    trading_days_counted: List[str] = []
    off_market_days_skipped: List[Dict[str, str]] = []

    while curr <= as_of_dt:
        is_td, reason = is_market_trading_day(curr)
        date_str = curr.strftime("%Y-%m-%d")
        if is_td:
            trading_days_counted.append(date_str)
        else:
            off_market_days_skipped.append({
                "date": date_str,
                "reason": reason
            })
        curr += timedelta(days=1)

    # Current market day is the count of trading days elapsed, at least 1, max total_target_days
    current_market_day = max(1, len(trading_days_counted))
    if current_market_day > total_target_days:
        current_market_day = total_target_days

    # Determine status of as_of_date (today)
    is_today_trading, today_desc = is_market_trading_day(as_of_dt)
    target_end_date = get_target_completion_date(start_dt, total_target_days)
    next_session = as_of_dt if is_today_trading else get_next_trading_day(as_of_dt)

    return {
        "current_market_day": current_market_day,
        "total_market_days": total_target_days,
        "remaining_market_days": max(0, total_target_days - current_market_day),
        "pct_complete": round((current_market_day / total_target_days) * 100, 1),
        "start_date": start_dt.strftime("%Y-%m-%d"),
        "today_date": as_of_dt.strftime("%Y-%m-%d"),
        "is_today_trading_day": is_today_trading,
        "today_status_desc": today_desc,
        "target_completion_date": target_end_date.strftime("%Y-%m-%d"),
        "next_trading_session": next_session.strftime("%Y-%m-%d"),
        "trading_days_elapsed": trading_days_counted,
        "off_market_days_skipped": off_market_days_skipped,
        "total_off_days_skipped": len(off_market_days_skipped)
    }
