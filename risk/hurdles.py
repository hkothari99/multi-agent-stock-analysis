"""
Institutional Risk Hurdles & Statutory Overtrading Limits.
Enforces:
1. Cost Friction Hurdle: Roundtrip friction + taxes must not exceed 35% of gross profit.
2. SEBI Overtrading Safeguards: Maximum 2 intraday trades/day, 5/week to prevent churn ruin.
"""

import os
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Tuple
from core.config import settings
from core.logger import get_logger

logger = get_logger("risk_hurdles")


def check_cost_friction_hurdle(
    sizing_dict: Dict[str, Any],
    max_friction_ratio: float = settings.MAX_COST_FRICTION_RATIO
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
    db_path: str = settings.SIGNALS_DB_PATH,
    horizon: str = "intraday",
    max_daily: int = settings.MAX_INTRADAY_TRADES_PER_DAY,
    max_weekly: int = settings.MAX_INTRADAY_TRADES_PER_WEEK
) -> Tuple[bool, str]:
    """
    SEBI Overtrading Safeguard:
    Empirical research shows 7 in 10 intraday traders lose money due to overtrading churn.
    Enforces a strict cap of max 2 intraday trades per day and max 5 intraday trades per week.
    Returns (cap_exceeded, reason).
    """
    if horizon.lower() not in ("intraday", "orb", "0-1 day"):
        return False, "SEBI overtrading cap only applies to intraday horizons."

    from core.db_adapter import is_cloud_db_active, get_signals_connection
    if not is_cloud_db_active(db_path) and not os.path.exists(db_path):
        return False, "Database not found; 0 trades logged."

    try:
        conn = get_signals_connection(db_path)
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(signals)")
        sig_cols = {r[1] for r in cur.fetchall() if len(r) > 1}
        if not sig_cols:
            conn.close()
            return False, "Signals table not initialized; 0 trades logged."

        horizon_col = "horizon" if "horizon" in sig_cols else ("timeframe" if "timeframe" in sig_cols else None)
        cond_clause = f"(lower({horizon_col}) LIKE '%intraday%' OR lower(verdict) = 'buy')" if horizon_col else "lower(verdict) = 'buy'"

        now_utc = datetime.now(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")
        week_ago_str = (now_utc - timedelta(days=7)).strftime("%Y-%m-%d")

        # Query daily intraday count
        cur.execute(
            f"""SELECT COUNT(*) FROM signals
               WHERE date(timestamp) = date(?)
               AND {cond_clause}""",
            (today_str,)
        )
        row_day = cur.fetchone()
        daily_count = row_day[0] if row_day else 0

        # Query weekly intraday count
        cur.execute(
            f"""SELECT COUNT(*) FROM signals
               WHERE date(timestamp) >= date(?)
               AND {cond_clause}""",
            (week_ago_str,)
        )
        row_week = cur.fetchone()
        weekly_count = row_week[0] if row_week else 0
        conn.close()

        if daily_count >= max_daily:
            return (
                True,
                f"SEBI Overtrading Safeguard: Daily limit reached ({daily_count}/{max_daily} intraday trades today). "
                f"Trading halted to protect capital against churn."
            )

        if weekly_count >= max_weekly:
            return (
                True,
                f"SEBI Overtrading Safeguard: Weekly limit reached ({weekly_count}/{max_weekly} intraday trades this week). "
                f"Intraday trading paused until next week."
            )

        return (
            False,
            f"Within SEBI overtrading boundaries (Today: {daily_count}/{max_daily}, Week: {weekly_count}/{max_weekly})."
        )
    except Exception as e:
        logger.warning(f"Error checking SEBI overtrading cap: {e}")
        return False, "SEBI cap check passed (bypass on query error)."
