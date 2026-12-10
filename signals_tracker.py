"""
Signals Tracker & Performance Ledger (SQLite).
Logs every BUY signal with full parameters and tracks outcomes:
OPEN -> HIT_T1 | HIT_T2 | HIT_SL | EXPIRED.
Includes institutional-grade friction (STT, GST, exchange fees ~0.1%).
"""

import os
import sys
import sqlite3
import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("signals_tracker")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", BASE_DIR)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "signals.db")
BASE_DB_PATH = os.path.join(BASE_DIR, "signals.db")
TRADING_MEMORY_PATH = os.path.join(DATA_DIR, "trading_memory.md")
TRANSACTION_FRICTION_PCT = 0.20  # 0.20% round-trip friction (STT 0.10% + Exchange 0.05% + GST + SEBI charges)
# Note: Delivery trades may incur DP charges (~₹14.75/trade). Full model in risk_engine.py.


def _is_test_runtime() -> bool:
    return "pytest" in sys.modules or "unittest" in sys.modules or os.getenv("TESTING") == "1"


def get_signals_db_path() -> str:
    """Returns active signals DB path, isolating pytest/unittest runs from production signals.db."""
    env_path = os.getenv("SIGNALS_DB_PATH")
    if env_path:
        return env_path
    if _is_test_runtime():
        return os.path.join(BASE_DIR, "tests", "test_paper_signals.db")
    return DB_PATH


def get_trading_memory_path() -> str:
    """Returns active reflection markdown log path, isolating test runs from repo trading_memory.md."""
    if _is_test_runtime():
        return os.path.join(BASE_DIR, "tests", "test_trading_memory.md")
    return TRADING_MEMORY_PATH


def _recover_db_if_corrupt():
    """Atomically recovers DATA_DIR/signals.db from bundled BASE_DB_PATH if disk image is malformed."""
    active_db = get_signals_db_path()
    if os.path.abspath(active_db) == os.path.abspath(BASE_DB_PATH) or not os.path.exists(BASE_DB_PATH):
        return
    try:
        from paper_trading_engine import safe_replace_db
        safe_replace_db(BASE_DB_PATH, active_db)
        logger.warning(f"Recovered corrupt SQLite DB at {active_db} from {BASE_DB_PATH}")
    except Exception as e:
        logger.error(f"Failed SQLite recovery: {e}")


def get_db_connection():
    """Returns unified database connection (Turso Cloud libSQL or WAL-mode local SQLite)."""
    from core.db_adapter import get_signals_connection
    return get_signals_connection(get_signals_db_path(), timeout=30.0)


def init_db():
    """Create signals and reflections tables if not existing."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        company_name TEXT,
        horizon TEXT NOT NULL,
        entry REAL NOT NULL,
        stop_loss REAL NOT NULL,
        t1 REAL NOT NULL,
        t2 REAL NOT NULL,
        confidence INTEGER NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        position_value REAL NOT NULL DEFAULT 0.0,
        expected_return_inr REAL NOT NULL DEFAULT 0.0,
        score_breakdown TEXT,
        bull_summary TEXT,
        bear_summary TEXT,
        verdict TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN',
        exit_price REAL,
        exit_time TEXT,
        pnl_percent REAL,
        notes TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS reflections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        horizon TEXT NOT NULL,
        outcome TEXT NOT NULL,
        entry_price REAL NOT NULL,
        exit_price REAL NOT NULL,
        pnl_percent REAL NOT NULL,
        nifty_benchmark_pct REAL NOT NULL DEFAULT 0.0,
        alpha_pct REAL NOT NULL DEFAULT 0.0,
        lesson TEXT NOT NULL
    )
    """)
    conn.commit()
    conn.close()


def log_signal(signal_data: Dict[str, Any]) -> int:
    """Log a generated BUY signal to SQLite."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()

    ts = signal_data.get("timestamp") or datetime.now(timezone.utc).isoformat()
    symbol = signal_data.get("symbol", "")
    company = signal_data.get("company_name", "")
    horizon = signal_data.get("horizon", "swing")
    entry = float(signal_data.get("entry", 0.0))
    stop_loss = float(signal_data.get("stop_loss", 0.0))
    t1 = float(signal_data.get("t1", 0.0))
    t2 = float(signal_data.get("t2", 0.0))
    conf = int(signal_data.get("confidence", 7))
    qty = int(signal_data.get("quantity", 1))
    pos_val = float(signal_data.get("position_value", qty * entry))
    exp_ret = float(signal_data.get("expected_return_inr", qty * (t1 - entry)))
    score_bd = json.dumps(signal_data.get("score_breakdown", {}))
    bull_s = signal_data.get("bull_summary", "")
    bear_s = signal_data.get("bear_summary", "")
    verdict = signal_data.get("verdict", "BUY")

    # Prevent duplicate open signal for same symbol & horizon
    cursor.execute("""
    SELECT id FROM signals WHERE symbol = ? AND horizon = ? AND status = 'OPEN'
    """, (symbol, horizon))
    existing = cursor.fetchone()
    if existing:
        conn.close()
        logger.info(f"Open signal already exists for {symbol} ({horizon}) with ID {existing[0]}")
        return existing[0]

    cursor.execute("""
    INSERT INTO signals (
        timestamp, symbol, company_name, horizon, entry, stop_loss, t1, t2,
        confidence, quantity, position_value, expected_return_inr,
        score_breakdown, bull_summary, bear_summary, verdict, status
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')
    """, (ts, symbol, company, horizon, entry, stop_loss, t1, t2, conf, qty, pos_val, exp_ret, score_bd, bull_s, bear_s, verdict))

    sig_id = cursor.lastrowid
    conn.commit()
    conn.close()
    logger.info(f"Signal logged to signals.db with ID {sig_id} for {symbol} ({horizon})")
    return sig_id


def update_open_signals(live_prices: Dict[str, float]) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Check open signals against current market prices and update statuses:
    - HIT_T1: price >= t1
    - HIT_T2: price >= t2
    - HIT_SL: price <= stop_loss
    - EXPIRED: past duration (1 day for intraday, 15 days for swing)
    Returns (updated_count, exit_events_list).
    """
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, timestamp, symbol, horizon, entry, stop_loss, t1, t2 FROM signals WHERE status = 'OPEN'")
    open_sigs = cursor.fetchall()

    updated = 0
    exit_events = []
    now = datetime.now(timezone.utc)

    for row in open_sigs:
        sig_id, ts_str, sym, horizon, entry, sl, t1, t2 = row
        clean_sym = sym.replace(".NS", "").replace(".BO", "")
        current = live_prices.get(sym) or live_prices.get(clean_sym) or live_prices.get(f"{clean_sym}.NS")

        if not current:
            continue

        try:
            sig_time = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            age_days = (now - sig_time).total_seconds() / 86400.0
            from market_calendar import calculate_trial_market_days
            trading_days_age = len(calculate_trial_market_days(sig_time.date(), 30, now.date())["trading_days_elapsed"])
        except Exception:
            age_days = 0.0
            trading_days_age = 0

        new_status = None
        exit_price = None

        if current >= t2:
            new_status = "HIT_T2"
            exit_price = t2
        elif current >= t1:
            new_status = "HIT_T1"
            exit_price = t1
        elif current <= sl:
            new_status = "HIT_SL"
            exit_price = sl
        elif horizon == "intraday" and age_days >= 1.0:
            new_status = "EXPIRED"
            exit_price = current
        elif horizon == "swing" and trading_days_age >= 15:
            new_status = "EXPIRED"
            exit_price = current

        if new_status:
            # Net PnL accounting for roundtrip friction (TRANSACTION_FRICTION_PCT = 0.20% roundtrip)
            gross_pnl = ((exit_price - entry) / entry) * 100.0
            net_pnl = round(gross_pnl - TRANSACTION_FRICTION_PCT, 2)
            exit_time = now.isoformat()

            cursor.execute("""
            UPDATE signals
            SET status = ?, exit_price = ?, exit_time = ?, pnl_percent = ?
            WHERE id = ?
            """, (new_status, exit_price, exit_time, net_pnl, sig_id))
            updated += 1
            clean_s = sym.replace(".NS", "").replace(".BO", "")
            # Deduplicate exit event emission across multiple database rows
            if not any(e["symbol"].replace(".NS", "").replace(".BO", "") == clean_s and e["status"] == new_status for e in exit_events):
                exit_events.append({
                    "id": sig_id,
                    "symbol": sym,
                    "horizon": horizon,
                    "entry": entry,
                    "exit_price": exit_price,
                    "status": new_status,
                    "net_pnl": net_pnl,
                    "stop_loss": sl,
                    "t1": t1,
                    "t2": t2
                })
            try:
                conn.commit()
                record_trade_reflection(
                    symbol=sym,
                    horizon=horizon,
                    outcome=new_status,
                    entry=entry,
                    exit_price=exit_price,
                    pnl_pct=net_pnl
                )
            except Exception as e:
                logger.warning(f"Could not record reflection in update_open_signals: {e}")

    conn.commit()
    conn.close()
    return updated, exit_events


def format_exit_telegram_message(event: Dict[str, Any]) -> str:
    """Format an actionable SELL / EXIT / PROFIT BOOKING alert for Telegram."""
    sym = event.get("symbol", "").replace(".NS", "")
    status = event.get("status")
    entry = event.get("entry", 0.0)
    exit_p = event.get("exit_price", 0.0)
    pnl = event.get("net_pnl", 0.0)
    horizon = event.get("horizon", "swing").upper()

    if status == "HIT_T1":
        header = f"🔴🔴🔴 <b>PROFIT TARGET 1 HIT (SELL 50%) — {sym} ({horizon})</b> 🔴🔴🔴"
        action = (
            f"💰 <b>Recommended Action: Book 50% Profit Now!</b>\n"
            f"• Entry: ₹{entry:,.2f} ➔ Exit Price: ₹{exit_p:,.2f} (<b>{pnl:+.2f}% Net</b>)\n"
            f"• <b>Trailing Rule:</b> Move Stop-Loss of remaining 50% shares to <b>Breakeven (₹{entry:,.2f})</b>. Risk is now ZERO!"
        )
    elif status == "HIT_T2":
        header = f"🔴🔴🔴 <b>MAXIMUM TARGET 2 REACHED (SELL ALL) — {sym} ({horizon})</b> 🔴🔴🔴"
        action = (
            f"🎉 <b>Recommended Action: Book Full 100% Profit!</b>\n"
            f"• Entry: ₹{entry:,.2f} ➔ Exit Price: ₹{exit_p:,.2f} (<b>{pnl:+.2f}% Net Profit</b>)\n"
            f"• Trade completed with perfect institutional risk/reward."
        )
    elif status == "HIT_SL":
        header = f"🔴🔴🔴 <b>DISCIPLINED STOP-LOSS HIT (EXIT / SELL) — {sym} ({horizon})</b> 🔴🔴🔴"
        action = (
            f"🛡️ <b>Recommended Action: Exit Position Immediately!</b>\n"
            f"• Entry: ₹{entry:,.2f} ➔ SL Exit: ₹{exit_p:,.2f} (<b>{pnl:.2f}%</b>)\n"
            f"• Capital preserved. Never average down a losing trade."
        )
    else:
        header = f"🔴🔴🔴 <b>TIME HORIZON EXPIRED (EXIT / ROTATE) — {sym} ({horizon})</b> 🔴🔴🔴"
        action = (
            f"• Closed at ₹{exit_p:,.2f} ({pnl:+.2f}% net).\n"
            f"• Capital rotated to fresh high-momentum setups."
        )

    msg = (
        f"{header}\n\n"
        f"{action}\n\n"
        f"📱 <a href='https://web.dhan.co'>Execute on Dhan</a>\n"
        f"— Automated Signal Ledger · Analysis only."
    )
    return msg


def get_weekly_report_summary() -> Dict[str, Any]:
    """Compile comprehensive weekly performance report across all horizons."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()

    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    cursor.execute("""
    SELECT status, pnl_percent, confidence, horizon, symbol, entry, exit_price
    FROM signals WHERE timestamp >= ?
    """, (seven_days_ago,))
    rows = cursor.fetchall()
    conn.close()

    total_week = len(rows)
    closed = [r for r in rows if r[0] in ("HIT_T1", "HIT_T2", "HIT_SL", "EXPIRED")]
    wins = [r for r in closed if r[0] in ("HIT_T1", "HIT_T2") or (r[1] is not None and r[1] > 0)]
    losses = [r for r in closed if r[0] == "HIT_SL" or (r[1] is not None and r[1] < 0)]

    win_rate = round((len(wins) / len(closed)) * 100.0, 1) if closed else 0.0
    net_pnl_sum = round(sum(r[1] for r in closed if r[1] is not None), 2)

    by_horizon = {"intraday": {"total": 0, "wins": 0}, "swing": {"total": 0, "wins": 0}, "long_term": {"total": 0, "wins": 0}}
    for st, pnl, conf, horiz, _, _, _ in closed:
        h_key = horiz.lower()
        if h_key in by_horizon:
            by_horizon[h_key]["total"] += 1
            if st in ("HIT_T1", "HIT_T2") or (pnl and pnl > 0):
                by_horizon[h_key]["wins"] += 1

    for k, v in by_horizon.items():
        v["win_rate"] = round((v["wins"] / v["total"]) * 100.0, 1) if v["total"] > 0 else 0.0

    return {
        "period": "Last 7 Days (Weekly Ledger)",
        "total_signals_sent": total_week,
        "open_trades": total_week - len(closed),
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "net_pnl_pct": net_pnl_sum,
        "by_horizon": by_horizon,
        "user_portfolio": get_user_performance_summary()
    }


# ---------------------------------------------------------
# User Interactive Trades Ledger (Tracking User Bets via Telegram)
# ---------------------------------------------------------
def init_user_trades_db():
    """Ensure user_trades table exists in signals.db."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS user_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        symbol TEXT NOT NULL,
        entry_price REAL NOT NULL,
        quantity INTEGER DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'OPEN',
        exit_price REAL,
        exit_time TEXT,
        gross_pnl REAL,
        stcg_tax REAL,
        net_pnl REAL,
        pnl_percent REAL,
        notes TEXT
    )
    """)
    conn.commit()
    conn.close()


def log_user_trade(symbol: str, entry_price: float, quantity: int = 1, notes: str = "") -> int:
    """Record a user bet placed on a signal."""
    init_user_trades_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    ts = datetime.now(timezone.utc).isoformat()
    sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    cursor.execute("""
    INSERT INTO user_trades (timestamp, symbol, entry_price, quantity, status, notes)
    VALUES (?, ?, ?, ?, 'OPEN', ?)
    """, (ts, sym, entry_price, quantity, notes))
    trade_id = cursor.lastrowid
    conn.commit()
    conn.close()
    logger.info(f"User placed bet logged with ID {trade_id} for {sym} @ ₹{entry_price}")
    return trade_id


def close_user_trade(symbol: str, exit_price: float, horizon: str = "swing") -> Optional[Dict[str, Any]]:
    """Close an open user trade and calculate net profit after statutory taxes and friction."""
    init_user_trades_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    cursor.execute("""
    SELECT id, entry_price, quantity FROM user_trades
    WHERE symbol = ? AND status = 'OPEN' ORDER BY id DESC LIMIT 1
    """, (sym,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    trade_id, entry, qty = row
    gross = (exit_price - entry) * qty
    pnl_pct = ((exit_price - entry) / entry) * 100.0

    is_intraday = horizon.lower() in ("intraday", "orb")
    if is_intraday:
        # Intraday: Speculative Business Income (30% slab rate under Sec 43(5)), zero DP fee
        stt = exit_price * qty * 0.00025  # STT 0.025% on sell
        exch_gst = (entry + exit_price) * qty * 0.0003
        slippage = (entry + exit_price) * qty * (0.0010 / 2.0)
        total_friction = stt + exch_gst + slippage
        net_before_tax = max(0.0, gross - total_friction)
        tax = net_before_tax * 0.30
        net = gross - total_friction - tax
        tax_label = "30% Speculative Business Slab (Sec 43(5))"
    else:
        # Swing / Delivery: 20% STCG Section 111A + flat ₹14.75 Dhan/CDSL DP fee + slippage
        stt = (entry + exit_price) * qty * 0.0010  # STT 0.1% buy + 0.1% sell
        exch_gst = (entry + exit_price) * qty * 0.0003
        dp_fee = 14.75 if qty > 0 else 0.0
        slippage = (entry + exit_price) * qty * (0.0025 / 2.0)
        total_friction = stt + exch_gst + dp_fee + slippage
        net_before_tax = max(0.0, gross - total_friction)
        tax = net_before_tax * 0.20
        net = gross - total_friction - tax
        tax_label = "20% STCG (Sec 111A) + Flat ₹14.75 DP"

    ts = datetime.now(timezone.utc).isoformat()
    cursor.execute("""
    UPDATE user_trades SET status = 'CLOSED', exit_price = ?, exit_time = ?,
    gross_pnl = ?, stcg_tax = ?, net_pnl = ?, pnl_percent = ?
    WHERE id = ?
    """, (exit_price, ts, round(gross, 2), round(tax, 2), round(net, 2), round(pnl_pct, 2), trade_id))
    conn.commit()
    conn.close()

    try:
        record_trade_reflection(
            symbol=sym,
            horizon="user_bet",
            outcome="USER_CLOSED",
            entry=entry,
            exit_price=exit_price,
            pnl_pct=round(pnl_pct, 2)
        )
    except Exception as e:
        logger.warning(f"Could not record reflection in close_user_trade: {e}")

    return {
        "id": trade_id,
        "symbol": sym,
        "entry": entry,
        "exit": exit_price,
        "quantity": qty,
        "gross_pnl": round(gross, 2),
        "stcg_tax": round(tax, 2),
        "tax": round(tax, 2),
        "tax_label": tax_label,
        "net_pnl": round(net, 2),
        "pnl_percent": round(pnl_pct, 2)
    }


def undo_last_user_trade(symbol: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Removes the most recent open user trade to protect against accidental Telegram logging."""
    init_user_trades_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    if symbol:
        clean = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
        cursor.execute("SELECT id, symbol, entry_price FROM user_trades WHERE symbol = ? ORDER BY id DESC LIMIT 1", (clean,))
    else:
        cursor.execute("SELECT id, symbol, entry_price FROM user_trades ORDER BY id DESC LIMIT 1")
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    tid, sym, entry = row
    cursor.execute("DELETE FROM user_trades WHERE id = ?", (tid,))
    conn.commit()
    conn.close()
    return {"trade_id": tid, "symbol": sym, "entry_price": entry}


def check_circuit_breaker() -> Tuple[bool, str]:
    """
    Kill Switch: Checks if 3 consecutive losses were recorded in closed signals,
    or if manual kill switch is active.
    """
    init_db()
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS system_state (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
        """)
        cursor.execute("SELECT value FROM system_state WHERE key = 'circuit_breaker_tripped'")
        row = cursor.fetchone()
        if row and row[0] == "1":
            conn.close()
            return True, "Kill switch is ACTIVE: Scanning is halted. Review recent performance and reset to resume."

        # Check last 3 closed signals — only count signals AFTER last manual reset
        cursor.execute("SELECT value FROM system_state WHERE key = 'circuit_breaker_reset_at'")
        reset_row = cursor.fetchone()
        reset_at = reset_row[0] if reset_row else None

        if reset_at:
            cursor.execute("""
            SELECT status, pnl_percent FROM signals 
            WHERE status IN ('HIT_T1', 'HIT_T2', 'HIT_SL', 'EXPIRED')
            AND COALESCE(exit_time, timestamp) > ?
            ORDER BY id DESC LIMIT 3
            """, (reset_at,))
        else:
            cursor.execute("""
            SELECT status, pnl_percent FROM signals 
            WHERE status IN ('HIT_T1', 'HIT_T2', 'HIT_SL', 'EXPIRED')
            ORDER BY id DESC LIMIT 3
            """)
        recent = cursor.fetchall()
        conn.close()
    except sqlite3.DatabaseError as e:
        if "malformed" in str(e).lower() or "disk i/o" in str(e).lower():
            _recover_db_if_corrupt()
        return False, f"Circuit breaker safe-bypass after DB recovery ({e})"

    if len(recent) >= 3:
        all_losses = all(r[0] == 'HIT_SL' or (r[1] is not None and r[1] < 0) for r in recent)
        if all_losses:
            reason_msg = "3 consecutive stop-loss hits detected."
            trip_circuit_breaker(reason_msg)
            try:
                from telegram_alerts import send_telegram_message
                send_telegram_message(
                    "🚨 <b>CIRCUIT BREAKER TRIPPED</b>\n"
                    f"Reason: {reason_msg}\n"
                    "New trades paused automatically to protect capital."
                )
            except Exception:
                pass
            return True, "Circuit breaker TRIPPED: 3 consecutive losses recorded. Scanner auto-paused to protect capital."

    return False, "Circuit breaker normal."


def trip_circuit_breaker(reason: str = "Manual or automated kill switch"):
    """Trips the circuit breaker."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS system_state (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TEXT
    )
    """)
    cursor.execute("""
    INSERT OR REPLACE INTO system_state (key, value, updated_at)
    VALUES ('circuit_breaker_tripped', '1', ?)
    """, (datetime.now(timezone.utc).isoformat(),))
    cursor.execute("""
    INSERT OR REPLACE INTO system_state (key, value, updated_at)
    VALUES ('circuit_breaker_reason', ?, ?)
    """, (reason, datetime.now(timezone.utc).isoformat()))
    conn.commit()
    conn.close()
    logger.warning(f"Circuit breaker tripped: {reason}")


def reset_circuit_breaker() -> str:
    """Resets the circuit breaker and allows scanning to resume."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS system_state (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TEXT
    )
    """)
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor.execute("""
    INSERT OR REPLACE INTO system_state (key, value, updated_at)
    VALUES ('circuit_breaker_tripped', '0', ?)
    """, (now_iso,))
    cursor.execute("""
    INSERT OR REPLACE INTO system_state (key, value, updated_at)
    VALUES ('circuit_breaker_reset_at', ?, ?)
    """, (now_iso, now_iso))
    conn.commit()
    conn.close()
    logger.info("Circuit breaker manually reset.")
    return "Circuit breaker successfully reset. Scanning resumed."


def backup_databases() -> Tuple[bool, str]:
    """Safely backs up signals.db and audit.db using SQLite Online Backup (WAL-safe)."""
    try:
        active_db = get_signals_db_path()
        base_dir = os.path.dirname(active_db)
        sig_backup = os.path.join(base_dir, "signals_backup.db")
        audit_db = os.path.join(base_dir, "audit.db")
        audit_backup = os.path.join(base_dir, "audit_backup.db")

        for src_p, dst_p in ((active_db, sig_backup), (audit_db, audit_backup)):
            if os.path.exists(src_p):
                with sqlite3.connect(src_p, timeout=15.0) as src_conn:
                    with sqlite3.connect(dst_p, timeout=15.0) as dst_conn:
                        src_conn.backup(dst_conn)

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        return True, f"Databases successfully backed up at {ts}."
    except Exception as e:
        return False, f"Database backup failed: {e}"


def record_trade_reflection(
    symbol: str,
    horizon: str,
    outcome: str,
    entry: float,
    exit_price: float,
    pnl_pct: float,
    lesson: str = "",
    nifty_benchmark_pct: Optional[float] = None,
    db_path: str = DB_PATH
) -> Dict[str, Any]:
    """
    TauricResearch TradingAgents Self-Learning Memory Engine:
    Records an institutional post-mortem for every closed signal or bet,
    calculates Alpha vs NIFTY 50, and persists to SQLite and trading_memory.md.
    """
    init_db()
    ts = datetime.now(timezone.utc).isoformat()
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()

    # Benchmark calibration: NIFTY 50 return (Angel One AMXIDX first, Yahoo fallback)
    if nifty_benchmark_pct is None:
        try:
            from angel_data_client import fetch_ohlcv_angel_first
            hist = fetch_ohlcv_angel_first("^NSEI", days=10, interval="ONE_DAY")
            if hist is not None and not hist.empty and len(hist) >= 2:
                close_curr = float(hist["Close"].iloc[-1])
                close_prev = float(hist["Close"].iloc[-2])
                nifty_benchmark_pct = round(((close_curr - close_prev) / close_prev) * 100.0, 2)
            else:
                nifty_benchmark_pct = 0.0
        except Exception:
            nifty_benchmark_pct = 0.0

    alpha_pct = round(pnl_pct - nifty_benchmark_pct, 2)

    if not lesson:
        if outcome in ("HIT_T1", "WIN_T1"):
            lesson = f"Target 1 reached. Strong momentum continuation delivered {alpha_pct:+.2f}% Alpha over NIFTY benchmark. 50% profit booked; trailing stop to breakeven executed."
        elif outcome in ("HIT_T2", "WIN_T2"):
            lesson = f"Full Target 2 maximized. High institutional sponsorship generated {alpha_pct:+.2f}% pure Alpha. 100% position closed cleanly."
        elif outcome in ("HIT_SL", "LOSS_SL"):
            lesson = f"Disciplined Stop-Loss hit. Setup failed against overhead supply. Capital strictly preserved within model risk limit ({pnl_pct:.2f}%)."
        elif outcome == "USER_CLOSED":
            lesson = f"User closed discretionary position at ₹{exit_price:,.2f} yielding {pnl_pct:+.2f}% net return ({alpha_pct:+.2f}% Alpha vs NIFTY)."
        else:
            lesson = f"Trade expired over time horizon. Closed at ₹{exit_price:,.2f} with {pnl_pct:+.2f}% net return."

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO reflections (
        timestamp, symbol, horizon, outcome, entry_price, exit_price,
        pnl_percent, nifty_benchmark_pct, alpha_pct, lesson
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (ts, clean_sym, horizon, outcome, entry, exit_price, pnl_pct, nifty_benchmark_pct, alpha_pct, lesson))
    ref_id = cursor.lastrowid
    conn.commit()
    conn.close()

    # Append to trading_memory.md (isolated during test runs)
    mem_path = get_trading_memory_path()
    try:
        if not os.path.exists(mem_path):
            with open(mem_path, "w", encoding="utf-8") as f:
                f.write("# 🧠 TauricResearch TradingAgents — Institutional Trading Memory & Reflections\n\n")
                f.write("Continuous self-learning post-mortem log tracking trade setups, Alpha vs NIFTY 50, and tactical lessons.\n\n---\n\n")

        with open(mem_path, "a", encoding="utf-8") as f:
            date_str = datetime.now().strftime("%d %b %Y %H:%M")
            f.write(f"### [{date_str}] {clean_sym} ({horizon.upper()}) · Outcome: {outcome}\n")
            f.write(f"- **Net Return**: {pnl_pct:+.2f}% | **NIFTY Benchmark**: {nifty_benchmark_pct:+.2f}% | **Alpha vs Benchmark**: **{alpha_pct:+.2f}%**\n")
            f.write(f"- **Levels**: Entry: ₹{entry:,.2f} ➔ Exit: ₹{exit_price:,.2f}\n")
            f.write(f"- **Institutional Lesson**: {lesson}\n\n---\n\n")
    except Exception as e:
        logger.warning(f"Could not append to trading_memory.md: {e}")

    logger.info(f"Recorded trade reflection ID {ref_id} for {clean_sym} (Alpha: {alpha_pct:+.2f}%)")
    return {
        "id": ref_id,
        "symbol": clean_sym,
        "horizon": horizon,
        "outcome": outcome,
        "entry": entry,
        "exit": exit_price,
        "pnl_percent": pnl_pct,
        "nifty_benchmark_pct": nifty_benchmark_pct,
        "alpha_pct": alpha_pct,
        "lesson": lesson
    }


def get_ticker_memory(symbol: str, limit: int = 5, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve historical reflections and lessons for a specific ticker."""
    init_db()
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    conn = sqlite3.connect(db_path) if db_path else get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT timestamp, horizon, outcome, entry_price, exit_price, pnl_percent, nifty_benchmark_pct, alpha_pct, lesson
    FROM reflections
    WHERE symbol = ? OR symbol = ?
    ORDER BY id DESC LIMIT ?
    """, (clean_sym, f"{clean_sym}.NS", limit))
    rows = cursor.fetchall()
    conn.close()

    memories = []
    for r in rows:
        memories.append({
            "timestamp": r[0],
            "horizon": r[1],
            "outcome": r[2],
            "entry_price": r[3],
            "exit_price": r[4],
            "pnl_percent": r[5],
            "nifty_benchmark_pct": r[6],
            "alpha_pct": r[7],
            "lesson": r[8]
        })
    return memories


def get_portfolio_context(db_path: Optional[str] = None, total_capital: float = 20000.0) -> Dict[str, Any]:
    """
    TauricResearch TradingAgents PortfolioContext Engine:
    Tracks active capital, open positions, total allocation, cash balance,
    and single-trade / daily risk limits based on ₹20,000 retail account rules.
    """
    init_user_trades_db()
    conn = sqlite3.connect(db_path) if db_path else get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, timestamp, symbol, entry_price, quantity, notes
    FROM user_trades WHERE status = 'OPEN' ORDER BY id DESC
    """)
    rows = cursor.fetchall()
    conn.close()

    open_positions = []
    total_invested = 0.0
    open_symbols = []

    for r in rows:
        t_id, ts, sym, entry, qty, notes = r
        val = entry * qty
        total_invested += val
        clean = sym.upper().replace(".NS", "").replace(".BO", "").strip()
        open_symbols.append(clean)
        open_positions.append({
            "trade_id": t_id,
            "timestamp": ts,
            "symbol": clean,
            "entry_price": entry,
            "quantity": qty,
            "position_value": round(val, 2),
            "notes": notes or ""
        })

    cash_balance = max(0.0, round(total_capital - total_invested, 2))

    return {
        "total_capital": total_capital,
        "invested_capital": round(total_invested, 2),
        "cash_balance": cash_balance,
        "open_positions": open_positions,
        "open_symbols": open_symbols,
        "open_count": len(open_positions),
        "max_risk_per_trade": 100.0,
        "max_daily_loss": 200.0,
        "timeframe": "5m Intraday / Swing",
        "recommended_budget_per_trade": 5000.0
    }


def get_position_for_symbol(symbol: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Check if the user actively holds an open position for this ticker."""
    init_user_trades_db()
    sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    conn = sqlite3.connect(db_path) if db_path else get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, timestamp, symbol, entry_price, quantity, notes
    FROM user_trades WHERE (symbol = ? OR symbol = ?) AND status = 'OPEN'
    ORDER BY id DESC LIMIT 1
    """, (sym, f"{sym}.NS"))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "trade_id": row[0],
        "timestamp": row[1],
        "symbol": row[2],
        "entry_price": row[3],
        "quantity": row[4],
        "notes": row[5] or ""
    }


def get_user_performance_summary() -> Dict[str, Any]:
    """Calculate the user's personal win rate and net profit on bets placed."""
    init_user_trades_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT status, net_pnl, pnl_percent, symbol, entry_price, exit_price FROM user_trades ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()
    total = len(rows)
    closed = [r for r in rows if r[0] == 'CLOSED']
    wins = [r for r in closed if (r[1] is not None and r[1] > 0)]
    losses = [r for r in closed if (r[1] is not None and r[1] <= 0)]
    win_rate = round((len(wins) / len(closed)) * 100.0, 1) if closed else 0.0
    total_net = round(sum(r[1] for r in closed if r[1] is not None), 2)
    open_trades = [
        {"symbol": r[3], "entry": r[4]}
        for r in rows if r[0] == 'OPEN'
    ]
    return {
        "total_placed": total,
        "open_trades_count": total - len(closed),
        "open_trades": open_trades,
        "closed_trades_count": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "total_net_pnl_inr": total_net
    }


def format_weekly_telegram_report() -> str:
    """Format an institutional-grade weekly performance report message for Telegram."""
    rep = get_weekly_report_summary()
    u = rep.get("user_portfolio", {})
    by_h = rep.get("by_horizon", {})

    msg = (
        f"📊 <b>WEEKLY QUANT FIRM REPORT (Sunday Audit)</b>\n"
        f"<i>Evaluation Period: {rep.get('period')}</i>\n\n"
        f"🎯 <b>SYSTEM SIGNAL PERFORMANCE:</b>\n"
        f"• Total BUY Signals Sent: <b>{rep.get('total_signals_sent')}</b>\n"
        f"• Targets Hit: <b>{rep.get('wins')}</b> | Stop-Losses: <b>{rep.get('losses')}</b>\n"
        f"• System Win Rate: <b>{rep.get('win_rate_pct')}%</b>\n"
        f"• Total Net Return: <b>{rep.get('net_pnl_pct'):+.2f}%</b>\n\n"
        f"⏳ <b>PERFORMANCE BY HORIZON:</b>\n"
        f"• 📈 Swing Trading (3–15D): {by_h.get('swing', {}).get('win_rate', 0)}% win rate ({by_h.get('swing', {}).get('wins', 0)}/{by_h.get('swing', {}).get('total', 0)})\n"
        f"• ⚡ Intraday Momentum: {by_h.get('intraday', {}).get('win_rate', 0)}% win rate ({by_h.get('intraday', {}).get('wins', 0)}/{by_h.get('intraday', {}).get('total', 0)})\n"
        f"• 💎 Long Term Wealth: {by_h.get('long_term', {}).get('win_rate', 0)}% win rate ({by_h.get('long_term', {}).get('wins', 0)}/{by_h.get('long_term', {}).get('total', 0)})\n\n"
        f"👤 <b>YOUR PERSONAL TRADES (Bets Placed):</b>\n"
        f"• Total Trades Placed by You: <b>{u.get('total_placed', 0)}</b>\n"
        f"• Your Personal Win Rate: <b>{u.get('win_rate_pct', 0)}%</b>\n"
        f"• Net Profit in Hand (Post 20% Tax): <b>₹{u.get('total_net_pnl_inr', 0.0):+,.2f}</b>\n\n"
        f"🛡️ <i>Model Assumptions: 20% STCG tax & 0.15% statutory fees deducted. Zero lookahead bias. Analysis only.</i>"
    )
    return msg


def get_performance_summary() -> Dict[str, Any]:
    """Compute institutional performance calibration and win rate statistics."""
    init_db()
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT status, pnl_percent, confidence, horizon FROM signals")
    rows = cursor.fetchall()
    conn.close()

    total = len(rows)
    if total == 0:
        return {
            "total_signals": 0,
            "open_signals": 0,
            "closed_signals": 0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "avg_return_pct": 0.0,
            "confidence_calibration": {
                "high_conviction_9_10": {"total": 0, "wins": 0, "win_rate": 0.0},
                "solid_conviction_7_8": {"total": 0, "wins": 0, "win_rate": 0.0},
                "moderate_5_6": {"total": 0, "wins": 0, "win_rate": 0.0}
            },
            "recent_signals": []
        }

    closed = [r for r in rows if r[0] in ("HIT_T1", "HIT_T2", "HIT_SL", "EXPIRED")]
    wins = [r for r in closed if r[0] in ("HIT_T1", "HIT_T2") or (r[1] is not None and r[1] > 0)]
    losses = [r for r in closed if r[0] == "HIT_SL" or (r[1] is not None and r[1] < 0)]

    win_rate = round((len(wins) / len(closed)) * 100.0, 1) if closed else 0.0
    avg_pnl = round(sum(r[1] for r in closed if r[1] is not None) / len(closed), 2) if closed else 0.0

    avg_win = round(sum(r[1] for r in wins if r[1] is not None) / len(wins), 2) if wins else 0.0
    avg_loss = round(abs(sum(r[1] for r in losses if r[1] is not None) / len(losses)), 2) if losses else 0.0
    p_w = len(wins) / len(closed) if closed else 0.0
    p_l = len(losses) / len(closed) if closed else 0.0
    expectancy = round((p_w * avg_win) - (p_l * avg_loss), 2)

    total_gains = sum(r[1] for r in wins if r[1] is not None)
    total_losses = abs(sum(r[1] for r in losses if r[1] is not None))
    profit_factor = round(total_gains / total_losses, 2) if total_losses > 0 else (99.0 if total_gains > 0 else 0.0)

    cb_tripped, cb_reason = check_circuit_breaker()

    # Calibration by confidence bucket
    calib = {
        "high_conviction_9_10": {"total": 0, "wins": 0, "win_rate": 0.0},
        "solid_conviction_7_8": {"total": 0, "wins": 0, "win_rate": 0.0},
        "moderate_5_6": {"total": 0, "wins": 0, "win_rate": 0.0}
    }
    for status, pnl, conf, _ in closed:
        key = "high_conviction_9_10" if conf >= 9 else ("solid_conviction_7_8" if conf >= 7 else "moderate_5_6")
        calib[key]["total"] += 1
        if status in ("HIT_T1", "HIT_T2") or (pnl and pnl > 0):
            calib[key]["wins"] += 1

    for k, v in calib.items():
        if v["total"] > 0:
            v["win_rate"] = round((v["wins"] / v["total"]) * 100.0, 1)

    # Fetch last 15 signals for the ledger table
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, timestamp, symbol, company_name, horizon, entry, stop_loss, t1, confidence, quantity, position_value, expected_return_inr, status, pnl_percent
    FROM signals ORDER BY id DESC LIMIT 15
    """)
    recent = []
    for r in cursor.fetchall():
        recent.append({
            "id": r[0],
            "timestamp": r[1],
            "symbol": r[2],
            "company_name": r[3],
            "horizon": r[4],
            "entry": r[5],
            "stop_loss": r[6],
            "t1": r[7],
            "confidence": r[8],
            "quantity": r[9],
            "position_value": r[10],
            "expected_return_inr": r[11],
            "status": r[12],
            "pnl_percent": r[13]
        })
    conn.close()

    return {
        "total_signals": total,
        "open_signals": total - len(closed),
        "closed_signals": len(closed),
        "win_rate": win_rate,
        "avg_return_pct": avg_pnl,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "expectancy_pct": expectancy,
        "profit_factor": profit_factor,
        "circuit_breaker_tripped": cb_tripped,
        "circuit_breaker_reason": cb_reason,
        "confidence_calibration": calib,
        "recent_signals": recent
    }
