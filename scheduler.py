"""
scheduler.py — Master Autonomous Trading Scheduler
===================================================
Coordinates the full autonomous daily lifecycle on schedule:
- 09:20 AM IST: Market Open Gap Check (gap_check.py) -> CONFIRM BUY / SKIP TODAY alert
- 09:25–15:25 IST (every 15 min): Live Intraday Price Monitor (live_monitor.py) -> T1 / T2 / SL alerts
- 12:30 PM IST: Midday Entry Zone Recheck -> Wake up at 1 PM alert
- 15:35 PM IST: EOD Automated Pipeline (run_eod_pipeline.py) -> 3:35 PM Watchlist Card & DB sync

Checks `market_calendar.is_trading_day` to automatically sleep on weekends and NSE market holidays.
"""

import os
import sys
import time
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger("master_scheduler")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

IST = timezone(timedelta(hours=5, minutes=30))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def is_active_trading_day() -> bool:
    """Verifies whether today is a valid NSE trading day (weekday and non-holiday)."""
    now = datetime.now(IST)
    if now.weekday() >= 5:  # Saturday or Sunday
        return False
    try:
        from market_calendar import is_market_trading_day
        is_td, _ = is_market_trading_day(now)
        return bool(is_td)
    except Exception:
        return now.weekday() < 5


def run_job_gap_check(dry_run: bool = False):
    """09:20 AM IST Job: Evaluates opening gap and sends Telegram GO/SKIP card."""
    logger.info("Executing 09:20 AM Market Open Gap Check...")
    try:
        from gap_check import run_market_open_gap_check
        res = run_market_open_gap_check(dry_run=dry_run)
        logger.info(f"Gap Check finished. Sent Telegram: {res.get('telegram_sent')}")
    except Exception as e:
        logger.error(f"Error executing gap check: {e}")


def run_job_live_monitor(dry_run: bool = False):
    """Every 15 min during market hours: Checks T1, T2, SL for open positions."""
    logger.info("Executing Live Price Monitor cycle...")
    try:
        from live_monitor import evaluate_positions_and_alert
        res = evaluate_positions_and_alert(dry_run=dry_run)
        logger.info(f"Monitor cycle finished. Evaluated {res.get('monitored_count')} positions.")
    except Exception as e:
        logger.error(f"Error executing live monitor: {e}")


def run_job_eod_pipeline(dry_run: bool = False):
    """15:35 PM IST Job: Runs scans, updates paper trades, dispatches Watchlist Alert."""
    logger.info("Executing 15:35 PM EOD Automated Pipeline...")
    try:
        from run_eod_pipeline import run_pipeline
        res = run_pipeline(dry_run=dry_run)
        logger.info(f"EOD Pipeline finished. Telegram sent: {res.get('telegram_sent')}")
    except Exception as e:
        logger.error(f"Error executing EOD pipeline: {e}")


def start_scheduler_daemon(dry_run: bool = False):
    """Continuous daemon that fires jobs at exact scheduled IST times."""
    logger.info("============================================================")
    logger.info(" Master Autonomous Trading Scheduler Active")
    logger.info(" Timezone: IST (UTC+5:30)")
    logger.info(" Schedule:")
    logger.info("   • 09:20 AM IST — Market Open Gap Check (CONFIRM / SKIP)")
    logger.info("   • 09:25–15:25  — Live Monitor every 15 minutes (T1/T2/SL)")
    logger.info("   • 15:35 PM IST — EOD Multi-Timeframe Scan & Watchlist Alert")
    logger.info("============================================================")

    last_minute_run = {}

    while True:
        now = datetime.now(IST)
        now_date_str = now.strftime("%Y-%m-%d")
        now_time_str = now.strftime("%H:%M")
        trading_day = is_active_trading_day()

        if trading_day:
            # 1. 09:20-09:24 AM Gap Check (window guard prevents skipping if prior task took >60s)
            if "09:20" <= now_time_str < "09:25" and last_minute_run.get("gap_check") != now_date_str:
                last_minute_run["gap_check"] = now_date_str
                run_job_gap_check(dry_run=dry_run)

            # 2. Market hours live monitor (every 15 min from 09:25 to 15:25, using minute bucket)
            if "09:25" <= now_time_str <= "15:25":
                bucket = f"{now.hour:02d}:{(now.minute // 15) * 15:02d}"
                slot_key = f"{now_date_str}_{bucket}"
                if last_minute_run.get("live_monitor") != slot_key:
                    last_minute_run["live_monitor"] = slot_key
                    run_job_live_monitor(dry_run=dry_run)

            # 3. 12:30 PM Midday Recheck
            if "12:30" <= now_time_str < "12:35" and last_minute_run.get("midday_check") != now_date_str:
                last_minute_run["midday_check"] = now_date_str
                run_job_live_monitor(dry_run=dry_run)

            # 4. 15:35-15:40 PM EOD Pipeline
            if "15:35" <= now_time_str < "15:40" and last_minute_run.get("eod_pipeline") != now_date_str:
                last_minute_run["eod_pipeline"] = now_date_str
                run_job_eod_pipeline(dry_run=dry_run)
        else:
            # Weekend or Holiday
            if now.minute == 0 and now.second < 25:
                logger.info(f"Non-trading day ({now.strftime('%A, %d %b %Y')}) — scheduler parked.")

        time.sleep(20)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Master Autonomous Scheduler")
    parser.add_argument("--daemon", action="store_true", help="Start continuous scheduling loop")
    parser.add_argument("--dry-run", action="store_true", help="Run in dry-run mode (no live Telegram alerts)")
    parser.add_argument("--status", action="store_true", help="Check current market day and scheduler status")
    args = parser.parse_args()

    if args.status:
        now_ist = datetime.now(IST)
        print(f"Current Time: {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')} ({now_ist.strftime('%A')})")
        print(f"Is Trading Day: {is_active_trading_day()}")
    else:
        start_scheduler_daemon(dry_run=args.dry_run)
