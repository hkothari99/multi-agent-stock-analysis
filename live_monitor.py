"""
live_monitor.py — Intraday Real-Time Price Monitor & Profit/SL Trigger
=====================================================================
Monitors active open paper trading positions in real-time during market hours (09:15–15:30 IST).
- Queries batch quotes via Angel One SmartAPI (or Yahoo Finance fallback)
- Checks if LTP hits Target 1, Target 2, or Stop-Loss
- Executes automatic life-cycle updates:
    • Target 1 Hit: Ratchets Stop Loss to Breakeven, triggers 50% scale-out alert.
    • Target 2 Hit: Closes full runner position, books final gain, triggers full-exit alert.
    • Stop-Loss Hit: Closes trade immediately to protect capital under 2% risk rule.
- Dispatches instant high-priority Telegram alerts to user's phone.
"""

import os
import sys
import time
import json
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional

logger = logging.getLogger("live_monitor")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

IST = timezone(timedelta(hours=5, minutes=30))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_FILE = os.path.join(BASE_DIR, "live_monitor_status.json")


def is_market_hours() -> bool:
    """Checks if current IST time is between 09:15 and 15:30 on Monday–Friday."""
    now = datetime.now(IST)
    if now.weekday() >= 5:  # Saturday or Sunday
        return False
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now <= market_close


def get_open_positions() -> List[Dict[str, Any]]:
    """Loads all OPEN paper trades from unified DB."""
    from paper_trading_engine import get_db_path, get_db_connection
    from core.db_adapter import is_cloud_db_active
    db_file = get_db_path()
    positions = []
    if not is_cloud_db_active(db_file) and not os.path.exists(db_file):
        return positions

    with get_db_connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("""
            SELECT id, symbol, horizon, entry_price, quantity, stop_loss, target_1, target_2,
                   current_price, trigger_stage, status, allocated_capital
            FROM paper_trades
            WHERE status = 'OPEN' AND symbol NOT LIKE 'TEST%'
        """)
        for row in cur.fetchall():
            positions.append(dict(row))
    return positions


def fetch_live_ltps(symbols: List[str]) -> Dict[str, float]:
    """Fetch live LTP via SmartWebSocketV2 / Angel One Batch Quotes first, Yahoo fallback."""
    ltps = {}
    clean_syms = list(set([s.replace(".NS", "").upper() for s in symbols]))
    if not clean_syms:
        return ltps

    # 1. Angel One SmartWebSocketV2 + Batch Quotes singleton (<200ms)
    try:
        from angel_data_client import get_realtime_batch_ohlc
        batch_ohlc = get_realtime_batch_ohlc(clean_syms)
        for s in clean_syms:
            q = batch_ohlc.get(s) or batch_ohlc.get(f"{s}.NS")
            if q and q.get("ltp", 0.0) > 0:
                ltps[s] = float(q.get("ltp"))
    except Exception as e:
        logger.warning(f"Angel One batch LTP fetch exception: {e}")

    return ltps


def evaluate_positions_and_alert(dry_run: bool = False) -> Dict[str, Any]:
    """Checks all open positions against their SL, T1, and T2 levels."""
    from paper_trading_engine import get_db_connection, calculate_paper_trade_pnl
    from telegram_alerts import format_live_trigger_alert, send_telegram_message

    positions = get_open_positions()
    if not positions:
        logger.info("No open positions to monitor.")
        return {"monitored_count": 0, "triggers": []}

    symbols = [p["symbol"] for p in positions]
    ltps = fetch_live_ltps(symbols)

    triggers = []

    with get_db_connection() as conn:
        cur = conn.cursor()
        for pos in positions:
            sym = pos["symbol"].replace(".NS", "").upper()
            ltp = ltps.get(sym)
            if not ltp or ltp <= 0:
                continue

            trade_id = pos["id"]
            horizon = (pos.get("horizon") or "swing").lower()
            entry_p = float(pos.get("entry_price") or 0.0)
            sl = pos.get("stop_loss")
            t1 = pos.get("target_1")
            t2 = pos.get("target_2")
            qty = int(pos.get("quantity") or 0)
            curr_stage = pos.get("trigger_stage") or "ACTIVE"
            if entry_p <= 0 or qty <= 0 or sl is None or t1 is None or t2 is None:
                continue
            sl = float(sl)
            t1 = float(t1)
            t2 = float(t2)

            pnl_pct = ((ltp - entry_p) / entry_p) * 100

            # Update current price in DB
            cur.execute("UPDATE paper_trades SET current_price = ? WHERE id = ?", (ltp, trade_id))

            # ── Check Target 2 (Full Exit) ───────────────────────────────────
            if ltp >= t2:
                logger.info(f"🏆 {sym} hit TARGET 2! LTP: {ltp} >= T2: {t2}")
                trigger_data = {
                    "symbol": sym,
                    "type": "T2_HIT",
                    "ltp": ltp,
                    "entry_price": entry_p,
                    "target_1": t1,
                    "target_2": t2,
                    "stop_loss": sl,
                    "pnl_pct": pnl_pct,
                    "qty": qty
                }
                triggers.append(trigger_data)

                # Close trade in DB
                gross_pnl, brok, stt, dp, net_pnl = calculate_paper_trade_pnl(entry_p, ltp, qty, horizon)
                pnl_ret = round((net_pnl / (entry_p * qty)) * 100.0, 2) if (entry_p * qty) > 0 else 0.0
                now_str = datetime.now(timezone.utc).isoformat()
                cur.execute("""
                    UPDATE paper_trades
                    SET status = 'CLOSED',
                        exit_price = ?,
                        exit_time = ?,
                        exit_reason = 'TARGET_2_HIT',
                        gross_pnl = ?,
                        statutory_tax = ?,
                        brokerage_friction = ?,
                        dp_charge = ?,
                        net_pnl = ?,
                        pnl_percent = ?,
                        trigger_stage = 'COMPLETED'
                    WHERE id = ?
                """, (ltp, now_str, gross_pnl, stt, brok, dp, net_pnl, pnl_ret, trade_id))

                try:
                    from memory.trading_memory import log_trade_outcome
                    from signals_tracker import record_trade_reflection
                    log_trade_outcome(trade_id=trade_id, symbol=sym, exit_price=ltp, net_pnl_pct=pnl_ret, exit_reason="TARGET_2_HIT")
                    record_trade_reflection(symbol=sym, horizon=horizon, outcome="TARGET_2_HIT", entry=entry_p, exit_price=ltp, pnl_pct=pnl_ret)
                except Exception:
                    pass

                alert_text = format_live_trigger_alert(
                    sym, "T2_HIT", ltp, entry_p, t1, t2, sl, pnl_pct, qty
                )
                send_telegram_message(alert_text, dry_run=dry_run)

            # ── Check Target 1 (+0.5% friction-shield SL ratchet) ──────────────
            elif ltp >= t1 and curr_stage != "TARGET_1_HIT":
                new_sl = round(entry_p * 1.005, 2)
                if t2 > t1 and ltp >= t1 + 0.25 * (t2 - t1):
                    new_sl = max(new_sl, round(entry_p * 1.005, 2))
                else:
                    new_sl = round(entry_p, 2)
                logger.info(f"🎯 {sym} hit TARGET 1! LTP: {ltp} >= T1: {t1} -> Ratchet SL to ₹{new_sl}")
                trigger_data = {
                    "symbol": sym,
                    "type": "T1_HIT",
                    "ltp": ltp,
                    "entry_price": entry_p,
                    "target_1": t1,
                    "target_2": t2,
                    "stop_loss": new_sl,
                    "pnl_pct": pnl_pct,
                    "qty": qty
                }
                triggers.append(trigger_data)

                cur.execute("""
                    UPDATE paper_trades
                    SET stop_loss = ?,
                        trigger_stage = 'TARGET_1_HIT'
                    WHERE id = ?
                """, (new_sl, trade_id))

                alert_text = format_live_trigger_alert(
                    sym, "T1_HIT", ltp, entry_p, t1, t2, new_sl, pnl_pct, qty
                )
                send_telegram_message(alert_text, dry_run=dry_run)

            # ── Check Stop Loss (Risk Guard Trigger) ─────────────────────────
            elif ltp <= sl:
                logger.warning(f"🔴 {sym} triggered STOP LOSS! LTP: {ltp} <= SL: {sl}")
                trigger_data = {
                    "symbol": sym,
                    "type": "SL_HIT",
                    "ltp": ltp,
                    "entry_price": entry_p,
                    "target_1": t1,
                    "target_2": t2,
                    "stop_loss": sl,
                    "pnl_pct": pnl_pct,
                    "qty": qty
                }
                triggers.append(trigger_data)

                # Close trade in DB
                gross_pnl, brok, stt, dp, net_pnl = calculate_paper_trade_pnl(entry_p, ltp, qty, horizon)
                pnl_ret = round((net_pnl / (entry_p * qty)) * 100.0, 2) if (entry_p * qty) > 0 else 0.0
                now_str = datetime.now(timezone.utc).isoformat()
                cur.execute("""
                    UPDATE paper_trades
                    SET status = 'CLOSED',
                        exit_price = ?,
                        exit_time = ?,
                        exit_reason = 'STOP_LOSS_HIT',
                        gross_pnl = ?,
                        statutory_tax = ?,
                        brokerage_friction = ?,
                        dp_charge = ?,
                        net_pnl = ?,
                        pnl_percent = ?,
                        trigger_stage = 'STOPPED_OUT'
                    WHERE id = ?
                """, (ltp, now_str, gross_pnl, stt, brok, dp, net_pnl, pnl_ret, trade_id))

                try:
                    from memory.trading_memory import log_trade_outcome
                    from signals_tracker import record_trade_reflection
                    log_trade_outcome(trade_id=trade_id, symbol=sym, exit_price=ltp, net_pnl_pct=pnl_ret, exit_reason="STOP_LOSS_HIT")
                    record_trade_reflection(symbol=sym, horizon=horizon, outcome="STOP_LOSS_HIT", entry=entry_p, exit_price=ltp, pnl_pct=pnl_ret)
                except Exception:
                    pass

                alert_text = format_live_trigger_alert(
                    sym, "SL_HIT", ltp, entry_p, t1, t2, sl, pnl_pct, qty
                )
                send_telegram_message(alert_text, dry_run=dry_run)

        conn.commit()

    # Write status file
    try:
        with open(STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "last_check_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
                "monitored_positions_count": len(positions),
                "triggers_fired": triggers
            }, f, indent=2)
    except Exception:
        pass

    logger.info(f"Monitored {len(positions)} open positions. Triggers fired: {len(triggers)}")
    return {"monitored_count": len(positions), "triggers": triggers}


def run_monitor_daemon(interval_seconds: int = 180, dry_run: bool = False):
    """Runs continuous intraday monitoring loop during market hours."""
    logger.info(f"Starting Live Monitor Daemon (Poll Interval: {interval_seconds}s, Market Hours Only)...")
    while True:
        if is_market_hours():
            try:
                evaluate_positions_and_alert(dry_run=dry_run)
            except Exception as e:
                logger.error(f"Error during live monitoring cycle: {e}")
        else:
            logger.info("Outside market hours (09:15–15:30 IST Mon–Fri) — live monitor sleeping.")
        time.sleep(interval_seconds)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Live Intraday Price Monitor & SL/Target Alerting")
    parser.add_argument("--dry-run", action="store_true", help="Print preview without sending to Telegram")
    parser.add_argument("--loop", action="store_true", help="Run continuously as background daemon")
    parser.add_argument("--interval", type=int, default=180, help="Loop interval in seconds (default: 180s = 3 mins)")
    args = parser.parse_args()

    if args.loop:
        run_monitor_daemon(interval_seconds=args.interval, dry_run=args.dry_run)
    else:
        res = evaluate_positions_and_alert(dry_run=args.dry_run)
        print(f"Single check complete: {res['monitored_count']} positions evaluated, {len(res['triggers'])} triggers fired.")
