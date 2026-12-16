"""
30-Day Forward Paper-Trading Engine for Indian Equities
Tracks real live NSE market signals with simulated ₹10,000 allocation per trade.
Calculates real-time PnL, statutory tax deductions (Finance Act 2024), DP charges (₹14.75),
and reports daily/weekly empirical win rates across Intraday, Swing, and Long-Term horizons.
"""

import os
import re
import sys
import json
import math
import sqlite3
import logging
import threading
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional, Tuple

logger = logging.getLogger("paper_trading_engine")
_reconcile_lock = threading.Lock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", BASE_DIR)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "signals.db")
base_db = os.path.join(BASE_DIR, "signals.db")

def get_db_path() -> str:
    """Returns dynamically configured database path (allows isolated test databases via SIGNALS_DB_PATH)."""
    env_path = os.getenv("SIGNALS_DB_PATH")
    if env_path:
        return env_path
    
    # Auto-isolation: If running under pytest or unittest, redirect to test DB
    if "pytest" in sys.modules or "unittest" in sys.modules or os.getenv("TESTING") == "1":
        return os.path.join(BASE_DIR, "tests", "test_paper_signals.db")
        
    return DB_PATH

def safe_replace_db(source_db: str, target_db: str):
    """
    Atomically replaces target_db using SQLite's online backup API or temp swap,
    preventing WAL corruption / disk I/O errors when connections are already open.
    """
    if os.path.abspath(source_db) == os.path.abspath(target_db):
        return

    os.makedirs(os.path.dirname(os.path.abspath(target_db)), exist_ok=True)
    # Try online SQLite backup first if target exists and isn't corrupt
    try:
        if os.path.exists(target_db):
            with sqlite3.connect(source_db, timeout=30.0) as src_c:
                with sqlite3.connect(target_db, timeout=30.0) as dst_c:
                    src_c.backup(dst_c)
                    dst_c.commit()
            return
    except Exception as online_err:
        logger.warning(f"Online SQLite backup fallback triggered ({online_err}) -> atomic staging swap")

    # Fallback for corrupted or non-existent target: stage clean copy & swap atomically
    tmp_db = target_db + ".tmp_sync"
    for suffix in ["", "-wal", "-shm", "-journal"]:
        p = tmp_db + suffix
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
    with sqlite3.connect(source_db, timeout=30.0) as src_c:
        with sqlite3.connect(tmp_db, timeout=30.0) as tmp_c:
            src_c.backup(tmp_c)
            tmp_c.execute("PRAGMA journal_mode=DELETE")
            tmp_c.commit()
    for suffix in ["-wal", "-shm", "-journal"]:
        stale = target_db + suffix
        if os.path.exists(stale):
            try:
                os.remove(stale)
            except Exception:
                pass
    os.replace(tmp_db, target_db)


def sync_cloud_database_if_needed():
    """
    Bootstraps DATA_DIR signals.db on initial deploy and heals corrupted SQLite pages
    using base_db, while preserving active Cloud trade history across code-only deploys
    unless FORCE_CLOUD_DB_SYNC=1 is explicitly set.
    Skipped automatically when remote shared Cloud DB (Turso libSQL) is active.
    """
    try:
        from core.db_adapter import is_cloud_db_active
        if is_cloud_db_active(DB_PATH):
            return
    except Exception:
        pass

    if os.path.abspath(DATA_DIR) == os.path.abspath(BASE_DIR) or not os.path.exists(base_db):
        return

    force_sync = os.getenv("FORCE_CLOUD_DB_SYNC", "").strip() == "1"
    manifest_sha = None
    manifest_path = os.path.join(BASE_DIR, "deployment_manifest.json")
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                manifest_sha = json.load(mf).get("signals_db_sha256")
        except Exception:
            pass

    should_sync = force_sync
    if not should_sync:
        if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) < 4096:
            should_sync = True
        else:
            try:
                with sqlite3.connect(DB_PATH, timeout=5.0) as conn_d:
                    cd = conn_d.cursor()
                    cd.execute("PRAGMA integrity_check")
                    res = cd.fetchone()
                    if not res or res[0] != "ok":
                        should_sync = True
                    else:
                        # Verify core tables are intact without overwriting active cloud trades
                        cd.execute("SELECT COUNT(*) FROM signals")
                        cd.fetchone()
                        cd.execute("SELECT COUNT(*) FROM paper_trades")
                        cd.fetchone()
                        logger.info("Cloud DB healthy; preserving live DATA_DIR database across code deploy.")
            except Exception as check_err:
                logger.warning(f"Error checking cloud DB integrity: {check_err} -> forcing recovery sync")
                should_sync = True

    if should_sync:
        try:
            safe_replace_db(base_db, DB_PATH)
            if manifest_sha:
                with sqlite3.connect(DB_PATH, timeout=15.0) as conn_w:
                    conn_w.execute("""
                        CREATE TABLE IF NOT EXISTS system_state (
                            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
                        )
                    """)
                    conn_w.execute(
                        "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES ('deployed_manifest_sha256', ?, ?)",
                        (manifest_sha, datetime.now(timezone.utc).isoformat())
                    )
                    conn_w.commit()
            logger.info(f"Synchronized signals.db from {base_db} -> {DB_PATH} (force={force_sync})")
        except Exception as sync_err:
            logger.error(f"Could not sync signals.db to DATA_DIR: {sync_err}")

sync_cloud_database_if_needed()

ALLOCATION_PER_TRADE = 10000.0   # Fixed ₹10,000 test paper allocation per trade
PORTFOLIO_BANKROLL_INR = 200000.0 # Active simulated risk bankroll pool (₹2,00,000)
MAX_OPEN_PAPER_TRADES = 18        # Cap concurrent positions so cash cycles cleanly
TRIAL_TOTAL_DAYS = 30             # 30 market trading days trial (expanded from 15)
MCAP_EXEMPT_PREFIXES = ("TEST",)  # TEST trades bypass the gate for unit tests


def get_portfolio_capital_status(include_test_trades: bool = False) -> Dict[str, Any]:
    """Computes live bankroll, active deployed capital, open slot count, and free cash buffer."""
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    where_filter = "" if include_test_trades else "AND symbol NOT LIKE 'TEST%'"
    cur.execute(
        f"SELECT COUNT(*), COALESCE(SUM(entry_price * quantity), 0.0) FROM paper_trades WHERE status = 'OPEN' {where_filter}"
    )
    open_row = cur.fetchone()
    open_count = int(open_row[0] or 0) if open_row else 0
    active_invested = round(float(open_row[1] or 0.0), 2) if open_row else 0.0

    cur.execute(
        f"SELECT COALESCE(SUM(net_pnl), 0.0) FROM paper_trades WHERE status = 'CLOSED' {where_filter}"
    )
    closed_row = cur.fetchone()
    realized_net = round(float(closed_row[0] or 0.0), 2) if closed_row else 0.0
    conn.close()

    total_bankroll = round(max(PORTFOLIO_BANKROLL_INR * 0.5, PORTFOLIO_BANKROLL_INR + realized_net), 2)
    available_cash = round(max(0.0, total_bankroll - active_invested), 2)
    utilization_pct = min(100.0, round((active_invested / max(total_bankroll, 1.0)) * 100.0, 1))
    return {
        "portfolio_bankroll": total_bankroll,
        "base_bankroll": PORTFOLIO_BANKROLL_INR,
        "realized_net_pnl": realized_net,
        "active_invested": active_invested,
        "available_cash": available_cash,
        "utilization_pct": utilization_pct,
        "open_count": open_count,
        "max_open_positions": MAX_OPEN_PAPER_TRADES,
    }


def close_paper_trade_by_id(
    trade_id: int,
    exit_price: Optional[float] = None,
    exit_reason: str = "MANUAL_FREE_CASH"
) -> Dict[str, Any]:
    """Cleanly exits an OPEN paper trade, records net P&L after taxes/DP fee, and frees its capital."""
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM paper_trades WHERE id = ?", (trade_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return {"success": False, "error": f"Trade #{trade_id} not found"}
    t = dict(row)
    if t["status"] != "OPEN":
        conn.close()
        return {"success": False, "error": f"Trade #{trade_id} ({t['symbol']}) is already CLOSED"}

    sym = t["symbol"]
    entry = float(t["entry_price"])
    qty = int(t["quantity"])
    horizon = str(t["horizon"] or "swing")
    fill_price = float(exit_price or t.get("current_price") or entry)
    if fill_price <= 0:
        fill_price = entry

    gross, friction, tax, dp, net = calculate_paper_trade_pnl(entry, fill_price, qty, horizon)
    pnl_pct = round(((fill_price - entry) / entry) * 100.0, 2)
    ts = datetime.now(timezone.utc).isoformat()
    existing_notes = str(t.get("notes") or "")
    close_note = f"Closed via {exit_reason} @ ₹{fill_price:,.2f} (Freed ₹{entry * qty:,.0f})"
    combined_notes = f"{existing_notes} | {close_note}" if existing_notes else close_note

    cur.execute("""
    UPDATE paper_trades
    SET status = 'CLOSED', current_price = ?, exit_price = ?, exit_time = ?,
        exit_reason = ?, gross_pnl = ?, statutory_tax = ?, brokerage_friction = ?,
        dp_charge = ?, net_pnl = ?, pnl_percent = ?, trigger_stage = ?, notes = ?
    WHERE id = ?
    """, (
        fill_price, fill_price, ts, exit_reason, gross, tax, friction, dp, net, pnl_pct,
        exit_reason, combined_notes, trade_id
    ))
    conn.commit()
    conn.close()

    try:
        from memory.trading_memory import log_trade_outcome
        log_trade_outcome(trade_id=trade_id, exit_price=fill_price, net_pnl_pct=pnl_pct, exit_reason=exit_reason, holding_days=0)
    except Exception:
        pass

    logger.info(f"[PAPER {exit_reason} #{trade_id}] {sym} closed @ ₹{fill_price:.2f} | Net: ₹{net:+.2f} | Freed ₹{entry * qty:,.0f}")
    return {
        "success": True,
        "trade_id": trade_id,
        "symbol": sym,
        "exit_price": fill_price,
        "exit_reason": exit_reason,
        "net_pnl": net,
        "pnl_percent": pnl_pct,
        "freed_capital": round(entry * qty, 2),
    }


def prune_stagnant_positions(
    max_stagnant_days: int = 15,
    min_gain_pct: float = 0.5,
    max_to_close: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Frees dead capital from stagnant/underperforming swing positions that have aged without breaking out,
    while protecting active Target-1 winners (TARGET_1_HIT) and fresh setups.
    Returns list of closed trade summaries sorted weakest-first.
    """
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM paper_trades
        WHERE status = 'OPEN' AND LOWER(horizon) = 'swing' AND symbol NOT LIKE 'TEST%'
    """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()

    if not rows:
        return []

    from market_calendar import calculate_trial_market_days
    now_ist = get_ist_now()
    candidates = []
    for t in rows:
        if t.get("trigger_stage") == "TARGET_1_HIT":
            continue
        entry = float(t["entry_price"] or 0.0)
        cmp_val = float(t.get("current_price") or entry)
        if entry <= 0:
            continue
        pnl_pct = ((cmp_val - entry) / entry) * 100.0
        trade_date = str(t.get("timestamp") or "")[:10]
        try:
            cal = calculate_trial_market_days(trade_date, total_target_days=60, as_of_date=now_ist.date())
            elapsed_days = len(cal.get("trading_days_elapsed", [])) or 1
        except Exception:
            elapsed_days = 1
        roll_cnt = int(t.get("rollover_count") or 0)

        is_stale_flat = elapsed_days >= max_stagnant_days and pnl_pct <= min_gain_pct
        is_stale_rolled = roll_cnt >= 1 and elapsed_days >= 18 and pnl_pct <= 0.5
        if is_stale_flat or is_stale_rolled:
            candidates.append((pnl_pct, -elapsed_days, t))

    candidates.sort(key=lambda item: (item[0], item[1]))
    if max_to_close is not None:
        candidates = candidates[:max_to_close]

    closed_results = []
    for _, _, t in candidates:
        reason = "CAPITAL_ROTATED" if max_to_close is not None else "STAGNANT_EXIT"
        res = close_paper_trade_by_id(t["id"], exit_price=t.get("current_price") or t["entry_price"], exit_reason=reason)
        if res.get("success"):
            closed_results.append(res)
    return closed_results

# ── 3-Tier MCap Gate ────────────────────────────────────────────────────────
# Tier 1 — Large/Mega-Cap (MCap ≥ ₹20,000 Cr): Full ₹10,000 allocation, all strategies.
# Tier 2 — Mid-Cap (MCap ₹5,000–20,000 Cr): Reduced ₹2,000 allocation, liquid stocks only.
#           Examples: KALYANKJIL, CDSL, MOTILALOFS, PHOENIXLTD, BSE, MCX
# Tier 3 — Micro-Cap / Junk (MCap < ₹5,000 Cr): Hard BLOCK — too risky for ₹20k account.
#           Examples: AARTIDRUGS, CAMPUS, NAZARA, EASEMYTRIP

LARGE_CAP_ALLOCATION   = 10000.0   # Full allocation for large/mega caps
MIDCAP_ALLOCATION      =  2000.0   # Reduced allocation for mid-caps (10% of ₹20k account)
MIDCAP_MIN_VOL_CR      =    20.0   # Mid-cap must trade ≥ ₹20 Cr daily volume to qualify

# Known mid-cap stocks allowed with reduced position size (₹5,000–20,000 Cr MCap range)
KNOWN_MIDCAPS = {
    "KALYANKJIL", "CDSL", "MOTILALOFS", "PHOENIXLTD", "BSE",
    "MCX", "ANGELONE", "IRFC", "CONCOR", "NHPC",
    "KAJARIACER", "SUPREMEIND", "ASTRAL", "AAVAS", "CRAFTSMAN",
    "ROUTE", "HAPPSTMNDS", "RADICO", "BIKAJI",
}

# Hard-blocked micro-caps: too small, illiquid, or operator-driven
KNOWN_MICROCAPS = {
    "AARTIDRUGS", "CAMPUS", "NAZARA", "EASEMYTRIP",
    "YATHARTH", "SENCO", "UPDATER", "SYRMA",
}


def get_ist_now() -> datetime:
    """Returns current datetime in Indian Standard Time (UTC+5:30)."""
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


_initialized_db_targets = set()


def get_db_connection():
    """
    Returns unified database connection (Turso Cloud libSQL if TURSO_DATABASE_URL is configured,
    otherwise WAL-mode local SQLite with automatic malformed-DB recovery).
    """
    from core.db_adapter import get_signals_connection
    return get_signals_connection(get_db_path(), timeout=30.0)


def _resolve_max_hold_days(
    horizon: str,
    notes: Optional[str] = None,
    expiry_days: Optional[int] = None
) -> int:
    """
    Single source of truth for allowed trading-day horizon of a paper trade.
    Prioritizes explicit DB `expiry_days` column (which grows on momentum rollovers),
    then parses suggested hold window from `notes`, then falls back by horizon.
    """
    if expiry_days is not None and int(expiry_days) > 0:
        return int(expiry_days)
    if notes:
        m = re.search(
            r'(?:Estimated hold:|Recommended hold:|Swing holding up to)\s*(?:\d+\s*to\s*)?(\d+)\s*(?:Trading Days|Days)',
            str(notes),
            re.IGNORECASE
        )
        if m:
            return max(1, int(m.group(1)))
    h = str(horizon or "swing").lower()
    if h == "intraday":
        return 1
    if h == "swing":
        return 15
    return 250


def init_paper_trading_db():
    """Initializes tables for 30-day paper-trading forward trial."""
    from core.db_adapter import is_isolated_test_context, get_db_backend_info
    cache_key = None
    if not is_isolated_test_context(get_db_path()):
        info = get_db_backend_info(get_db_path())
        cache_key = f"{info['backend']}:{info['endpoint']}"
        if cache_key in _initialized_db_targets:
            return

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS paper_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        trial_day INTEGER NOT NULL DEFAULT 1,
        symbol TEXT NOT NULL,
        company_name TEXT,
        horizon TEXT NOT NULL,
        strategy_name TEXT NOT NULL,
        trade_type TEXT NOT NULL DEFAULT 'PAPER',
        allocated_capital REAL NOT NULL DEFAULT 10000.0,
        entry_price REAL NOT NULL,
        quantity INTEGER NOT NULL,
        position_value REAL NOT NULL,
        stop_loss REAL NOT NULL,
        target_1 REAL NOT NULL,
        target_2 REAL NOT NULL,
        confidence INTEGER NOT NULL DEFAULT 8,
        status TEXT NOT NULL DEFAULT 'OPEN',
        current_price REAL,
        exit_price REAL,
        exit_time TEXT,
        exit_reason TEXT,
        gross_pnl REAL DEFAULT 0.0,
        statutory_tax REAL DEFAULT 0.0,
        brokerage_friction REAL DEFAULT 0.0,
        dp_charge REAL DEFAULT 0.0,
        net_pnl REAL DEFAULT 0.0,
        pnl_percent REAL DEFAULT 0.0,
        trigger_stage TEXT DEFAULT 'ACTIVE',
        notes TEXT
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS paper_trial_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        start_date TEXT NOT NULL,
        current_market_day INTEGER NOT NULL DEFAULT 1,
        total_market_days INTEGER NOT NULL DEFAULT 30,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        last_daily_report_date TEXT
    )
    """)

    # Seed trial state if empty
    cursor.execute("SELECT COUNT(*) FROM paper_trial_state")
    if cursor.fetchone()[0] == 0:
        now_str = get_ist_now().strftime("%Y-%m-%d")
        cursor.execute("""
        INSERT INTO paper_trial_state (id, start_date, current_market_day, total_market_days, status)
        VALUES (1, ?, 1, ?, 'ACTIVE')
        """, (now_str, TRIAL_TOTAL_DAYS))

    # Safe migrations for new lifecycle, OHLC tracking, rollover, and evening sync columns
    trade_alter_cols = [
        ("trigger_stage", "TEXT DEFAULT 'ACTIVE'"),
        ("expiry_days", "INTEGER"),
        ("rollover_count", "INTEGER DEFAULT 0"),
        ("rollover_from_id", "INTEGER"),
        ("momentum_score", "REAL"),
        ("last_checked_at", "TEXT"),
        ("day_high", "REAL"),
        ("day_low", "REAL"),
        ("price_source", "TEXT DEFAULT 'YFINANCE'"),
        ("price_updated_at", "TEXT"),
        ("partial_t1_booked", "INTEGER DEFAULT 0"),
        ("partial_t1_qty", "INTEGER DEFAULT 0"),
        ("partial_t1_pnl", "REAL DEFAULT 0.0"),
        ("partial_t1_gross", "REAL DEFAULT 0.0"),
    ]
    for col_name, col_def in trade_alter_cols:
        try:
            cursor.execute(f"ALTER TABLE paper_trades ADD COLUMN {col_name} {col_def}")
        except Exception:
            pass

    state_alter_cols = [
        ("last_reconciled_at", "TEXT"),
        ("last_reconciled_date", "TEXT"),
        ("last_reconcile_summary", "TEXT"),
    ]
    for col_name, col_def in state_alter_cols:
        try:
            cursor.execute(f"ALTER TABLE paper_trial_state ADD COLUMN {col_name} {col_def}")
        except Exception:
            pass

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS paper_momentum_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        trade_id INTEGER,
        symbol TEXT NOT NULL,
        decision TEXT NOT NULL,
        momentum_score REAL NOT NULL DEFAULT 0.0,
        ema20 REAL,
        sma50 REAL,
        rsi14 REAL,
        roc5 REAL,
        smc_bias TEXT,
        rationale TEXT,
        prev_expiry_days INTEGER,
        new_expiry_days INTEGER,
        new_stop_loss REAL,
        resulting_trade_id INTEGER
    )
    """)

    # Safe migration: Expand trial to 30 market trading days and ensure active status
    cursor.execute("""
    UPDATE paper_trial_state
    SET total_market_days = 30, status = 'ACTIVE'
    WHERE id = 1
    """)

    # One-time backfill for trades missing explicit expiry_days (never force-reopens CLOSED trades!)
    cursor.execute("""
    SELECT id, symbol, horizon, status, timestamp, notes
    FROM paper_trades WHERE expiry_days IS NULL
    """)
    for row_id, row_sym, row_h, row_status, row_ts, row_notes in cursor.fetchall():
        is_grandfathered = (
            row_status == "OPEN"
            and str(row_h or "").lower() == "swing"
            and not str(row_sym or "").startswith("TEST")
            and str(row_ts or "") < "2026-11-30"
        )
        exp_val = 30 if is_grandfathered else _resolve_max_hold_days(row_h, row_notes)
        if is_grandfathered and row_notes and "Closed via TIME_EXPIRED" in str(row_notes):
            clean_note = " | ".join([
                seg.strip() for seg in str(row_notes).split("|")
                if "Closed via TIME_EXPIRED" not in seg
            ]).strip()
            new_note = f"{clean_note} | Active Momentum Rollover (30-Day Swing)".lstrip(" |")
            cursor.execute(
                "UPDATE paper_trades SET expiry_days = ?, rollover_count = MAX(COALESCE(rollover_count, 0), 1), notes = ? WHERE id = ?",
                (exp_val, new_note, row_id)
            )
        else:
            cursor.execute("UPDATE paper_trades SET expiry_days = ? WHERE id = ?", (exp_val, row_id))

    # Initialize last_reconciled_date safely on existing live DB so past pre-ratchet stops aren't replayed
    cursor.execute("SELECT last_reconciled_date FROM paper_trial_state WHERE id = 1")
    rec_row = cursor.fetchone()
    if rec_row and not rec_row[0]:
        prev_day_str = (get_ist_now().date() - timedelta(days=1)).strftime("%Y-%m-%d")
        cursor.execute("UPDATE paper_trial_state SET last_reconciled_date = ? WHERE id = 1", (prev_day_str,))

    # Normalize existing exit_reason strings to standardize badges
    cursor.execute("UPDATE paper_trades SET exit_reason = 'TARGET_2_HIT' WHERE exit_reason = 'TARGET_2'")
    cursor.execute("UPDATE paper_trades SET exit_reason = 'STOP_LOSS_HIT' WHERE exit_reason = 'STOP_LOSS'")
    cursor.execute("UPDATE paper_trades SET exit_reason = 'TARGET_1_HIT' WHERE exit_reason = 'TARGET_1'")

    # Synchronize core recommended portfolio paper trades if missing (Exclusively Swing & Long-Term)
    seed_portfolio = [
        {
            "symbol": "CDSL", "company": "Central Depository Services Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 1323.4, "sl": 1257.0, "t1": 1455.0, "t2": 1520.0,
            "qty": 7, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Stage 2 accumulation. Estimated hold: 6 to 11 Trading Days"
        },
        {
            "symbol": "ASHOKLEY", "company": "Ashok Leyland Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 170.21, "sl": 161.7, "t1": 211.81, "t2": 215.42,
            "qty": 58, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Multi-month base breakout. Estimated hold: 7 to 12 Trading Days"
        },
        {
            "symbol": "BHARTIARTL", "company": "Bharti Airtel Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 2081.1, "sl": 1977.04, "t1": 2310.03, "t2": 2445.31,
            "qty": 4, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Stage 2 Breakout. Estimated hold: 5 to 9 Trading Days"
        },
        {
            "symbol": "KALYANKJIL", "company": "Kalyan Jewellers Ind Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 582.5, "sl": 553.64, "t1": 624.04, "t2": 650.0,
            "qty": 17, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Volume surge breakout. Estimated hold: 4 to 8 Trading Days"
        },
        {
            "symbol": "RADICO", "company": "Radico Khaitan Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 4396.5, "sl": 4176.67, "t1": 4880.13, "t2": 5165.9,
            "qty": 2, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "High-conviction premium consumption breakout. Estimated hold: 6 to 12 Trading Days"
        },
        {
            "symbol": "WAAREEENER", "company": "Waaree Energies Ltd", "horizon": "swing",
            "strategy": "Quality Compounder Pullback (Long-Term GARP)", "entry": 2449.3, "sl": 2160.0, "t1": 3168.0, "t2": 3600.0,
            "qty": 4, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Solar Capex Leader. Reclaimed 20 EMA after -31% discount. Estimated hold: 10 to 18 Trading Days"
        },
        {
            "symbol": "DIXON", "company": "Dixon Technologies Ltd", "horizon": "swing",
            "strategy": "Quality Compounder Pullback (Long-Term GARP)", "entry": 12616.0, "sl": 11600.0, "t1": 15800.0, "t2": 18500.0,
            "qty": 1, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "AI Server & IT Hardware EMS. Base breakout above 20 & 50 EMA. Estimated hold: 8 to 15 Trading Days"
        },
        {
            "symbol": "MOTILALOFS", "company": "Motilal Oswal Financial Services", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 1082.1, "sl": 1028.0, "t1": 1201.12, "t2": 1271.45,
            "qty": 9, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Capital market volume expansion. Estimated hold: 5 to 10 Trading Days"
        },
        {
            "symbol": "RELIANCE", "company": "Reliance Industries Ltd", "horizon": "swing",
            "strategy": "Minervini VCP / Stage 2", "entry": 1318.5, "sl": 1252.58, "t1": 1463.52, "t2": 1611.8,
            "qty": 7, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Heavyweight breakout setup. Estimated hold: 7 to 14 Trading Days"
        },
        {
            "symbol": "PERSISTENT", "company": "Persistent Systems Ltd", "horizon": "swing",
            "strategy": "The Wealth Star 10 EMA Pullback (Rahul Katekar)", "entry": 6008.0, "sl": 5864.53, "t1": 6294.94, "t2": 6438.41,
            "qty": 1, "status": "OPEN", "exit_p": None, "exit_r": None, "net": 0.0,
            "notes": "Live 10 EMA Pullback trigger. Low tested 10 EMA (Rs. 5894 vs Rs. 5997), green bounce closing above 10 EMA."
        }
    ]

    for item in seed_portfolio:
        cursor.execute("SELECT id, status FROM paper_trades WHERE symbol = ? AND horizon = ?", (item["symbol"], item["horizon"]))
        existing = cursor.fetchone()
        now_ts = get_ist_now().isoformat()
        if not existing:
            pos_val = round(item["entry"] * item["qty"], 2)
            cursor.execute("""
            INSERT INTO paper_trades (
                timestamp, trial_day, symbol, company_name, horizon, strategy_name,
                allocated_capital, entry_price, quantity, position_value,
                stop_loss, target_1, target_2, confidence, status, current_price,
                exit_price, exit_time, exit_reason, gross_pnl, statutory_tax,
                brokerage_friction, dp_charge, net_pnl, pnl_percent, notes
            ) VALUES (?, 1, ?, ?, ?, ?, 10000.0, ?, ?, ?, ?, ?, ?, 10, ?, ?, ?, ?, ?, 0.0, 0.0, 0.0, 0.0, ?, 0.0, ?)
            """, (
                now_ts, item["symbol"], item["company"], item["horizon"], item["strategy"],
                item["entry"], item["qty"], pos_val, item["sl"], item["t1"], item["t2"],
                item["status"], item["entry"], item["exit_p"], (now_ts if item["exit_p"] else None),
                item["exit_r"], item["net"], item["notes"]
            ))
        elif item["status"] == "CLOSED" and existing[1] == "OPEN":
            cursor.execute("""
            UPDATE paper_trades
            SET status = 'CLOSED', exit_price = ?, exit_reason = ?, net_pnl = ?, notes = ?
            WHERE id = ?
            """, (item["exit_p"], item["exit_r"], item["net"], item["notes"], existing[0]))

    conn.commit()
    try:
        from thesis_tracker import _ensure_theses_table
        _ensure_theses_table(conn)
    except Exception:
        pass
    conn.close()
    if cache_key:
        _initialized_db_targets.add(cache_key)


def get_current_trial_day() -> int:
    """Returns current market day number (1 to 30), strictly excluding weekends and NSE holidays."""
    init_paper_trading_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT start_date, total_market_days, current_market_day FROM paper_trial_state WHERE id = 1")
    row = cursor.fetchone()
    conn.close()

    if not row:
        return 1

    start_date = row[0]
    total_days = row[1] or 30

    from market_calendar import calculate_trial_market_days
    cal = calculate_trial_market_days(start_date, total_days)
    curr_cal_day = cal["current_market_day"]

    if row[2] != curr_cal_day:
        c2 = get_db_connection()
        cur2 = c2.cursor()
        cur2.execute("UPDATE paper_trial_state SET current_market_day = ? WHERE id = 1", (curr_cal_day,))
        c2.commit()
        c2.close()

    return curr_cal_day


def advance_trial_day(force: bool = False) -> bool:
    """
    Advances market trial day counter by 1 (up to 15).
    Strictly checks that today is an active market trading day.
    If today is Saturday, Sunday, or an official NSE holiday, it skips advancing
    unless force=True.
    Returns True if advanced, False if skipped due to off-market day.
    """
    from market_calendar import is_market_trading_day
    now_ist = get_ist_now()
    is_td, reason = is_market_trading_day(now_ist)

    if not is_td and not force:
        logger.info(f"Paper trial day not advanced: Today is an off-market day ({reason}).")
        return False

    init_paper_trading_db()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE paper_trial_state
    SET current_market_day = MIN(total_market_days, current_market_day + 1)
    WHERE id = 1
    """)
    conn.commit()
    conn.close()
    return True


def log_paper_trade(
    symbol: str,
    horizon: str,
    strategy_name: str,
    entry_price: float,
    stop_loss: float,
    target_1: float,
    target_2: float,
    confidence: int = 8,
    company_name: str = "",
    notes: str = "",
    enforce_sector_gate: Optional[bool] = None,
) -> int:
    """
    Logs an automated paper trade allocating exactly ₹10,000 of simulated capital.
    Calculates exact quantity = floor(10,000 / entry_price).
    """
    # Null / empty symbol guard
    if not symbol:
        logger.warning("[MCAP GATE] log_paper_trade() called with empty/None symbol — entry BLOCKED")
        return None

    init_paper_trading_db()
    sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()

    # Physical DB isolation guard: Prevent TEST symbols from polluting production DB
    active_db = os.path.abspath(get_db_path())
    prod_dbs = {os.path.abspath(DB_PATH), os.path.abspath(base_db)}
    if sym.startswith("TEST") and active_db in prod_dbs:
        raise RuntimeError(
            f"Physical Guard Triggered: Refusing to insert test trade '{sym}' into production database ({active_db})! "
            f"Set SIGNALS_DB_PATH to an isolated test database before running tests."
        )

    # ── 3-Tier MCap Gate ────────────────────────────────────────────────────
    _sym_clean = sym
    if not any(_sym_clean.startswith(p) for p in MCAP_EXEMPT_PREFIXES):
        if _sym_clean in KNOWN_MICROCAPS:
            # Tier 3: Hard block — micro-cap, too risky for ₹20k account
            logger.warning(
                f"[MCAP GATE] {_sym_clean} is a micro-cap — entry HARD BLOCKED "
                f"(MCap < ₹5,000 Cr, too illiquid/risky for ₹20k account)"
            )
            return None
        elif _sym_clean in KNOWN_MIDCAPS:
            # Tier 2: Mid-cap allowed with reduced allocation
            logger.info(
                f"[MCAP GATE] {_sym_clean} is a mid-cap — entry ALLOWED with "
                f"REDUCED allocation ₹{MIDCAP_ALLOCATION:,.0f} (instead of ₹{LARGE_CAP_ALLOCATION:,.0f})"
            )
            # Override the allocated capital for this trade to the mid-cap limit
            allocated_capital_override = MIDCAP_ALLOCATION
        else:
            # Tier 1: Unknown symbol — assumed large-cap (in universe), full allocation
            allocated_capital_override = LARGE_CAP_ALLOCATION
    else:
        allocated_capital_override = LARGE_CAP_ALLOCATION  # TEST trades get full allocation

    entry_price = float(entry_price)
    stop_loss   = float(stop_loss)
    target_1    = float(target_1)
    target_2    = float(target_2)

    if entry_price <= 0:
        logger.warning(f"Invalid entry price {entry_price} for paper trade {sym}")
        return -1

    # Pre-Trade Discipline Gate & Risk Invariant Check (Phase 14)
    if not sym.startswith("TEST"):
        try:
            from pre_trade_discipline_gate import default_discipline_gate
            _gate_cb = None
            try:
                from core.db_adapter import is_isolated_test_context as _iso_ctx
                if not _iso_ctx(get_db_path()):
                    from signals_tracker import check_circuit_breaker
                    _cb_t, _cb_r = check_circuit_breaker()
                    _gate_cb = {"is_tripped": bool(_cb_t), "in_cooldown": False, "reason": _cb_r}
            except Exception:
                pass
            gate_eval = default_discipline_gate.evaluate_candidate({
                "symbol": sym,
                "strategy": strategy_name,
                "horizon": horizon,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "target_1": target_1,
                "confidence": confidence
            }, circuit_breaker_status=_gate_cb)
            if gate_eval.get("decision") == "NO_GO":
                violations = "; ".join(gate_eval.get("violations", []))
                logger.warning(f"Pre-Trade Discipline Gate VETO on {sym}: {violations}. Trade rejected.")
                return -2
        except Exception as gate_err:
            logger.debug(f"Discipline gate evaluation skipped: {gate_err}")

    # Shares based on tier-aware allocation (₹10,000 large-cap / ₹2,000 mid-cap)
    effective_allocation = allocated_capital_override
    quantity = max(1, int(effective_allocation / entry_price))
    position_val = round(quantity * entry_price, 2)
    trial_day = get_current_trial_day()
    ts = datetime.now(timezone.utc).isoformat()

    conn = get_db_connection()
    cursor = conn.cursor()

    # Prevent duplicate open paper trade for same symbol & horizon (case-insensitive)
    cursor.execute("""
    SELECT id FROM paper_trades WHERE UPPER(symbol) = ? AND LOWER(horizon) = ? AND status = 'OPEN'
    """, (sym, horizon.lower()))
    existing = cursor.fetchone()
    if existing:
        conn.close()
        logger.info(f"Open paper trade already active for {sym} ({horizon}) with ID {existing[0]}")
        return existing[0]

    # Sector Tailwind Gate: block catching falling knives in LAGGING sectors during live swing runs
    try:
        from core.db_adapter import is_isolated_test_context
    except Exception:
        is_isolated_test_context = lambda _p: False

    should_check_sector = (
        enforce_sector_gate
        if enforce_sector_gate is not None
        else (not sym.startswith("TEST") and horizon.lower() == "swing" and not is_isolated_test_context(get_db_path()))
    )
    if should_check_sector and int(confidence) < 10:
        try:
            from sector_rotation import get_sector_tailwind_score
            sec_meta = get_sector_tailwind_score(sym)
            if sec_meta.get("quadrant") == "LAGGING":
                conn.close()
                logger.warning(
                    f"[SECTOR GATE] VETO on {sym}: {sec_meta.get('sector')} is in LAGGING quadrant "
                    f"(MRS {sec_meta.get('mansfield_rs', 0.0):+.2f}%). Capital preserved for LEADING sectors."
                )
                return -4
        except Exception as sec_gate_err:
            logger.debug(f"Sector tailwind gate skipped: {sec_gate_err}")

    # Portfolio Bankroll Budget & Smart Capital Rotation (exempt TEST* unit fixtures)
    if not sym.startswith("TEST"):
        cap_state = get_portfolio_capital_status()
        if cap_state["available_cash"] < position_val or cap_state["open_count"] >= MAX_OPEN_PAPER_TRADES:
            # First release stagnant aged laggards (>= 15 market days, <= +0.5%)
            prune_stagnant_positions(max_stagnant_days=15, min_gain_pct=0.5)
            cap_state = get_portfolio_capital_status()

            # For high-conviction (>= 9/10) breakouts, rotate weakest >= 10d flat/negative position
            if (cap_state["available_cash"] < position_val or cap_state["open_count"] >= MAX_OPEN_PAPER_TRADES) and int(confidence) >= 9:
                prune_stagnant_positions(max_stagnant_days=10, min_gain_pct=0.5, max_to_close=1)
                cap_state = get_portfolio_capital_status()

            if cap_state["available_cash"] < position_val or cap_state["open_count"] >= MAX_OPEN_PAPER_TRADES:
                conn.close()
                logger.warning(
                    f"[CAPITAL GATE] Skipped {sym} (₹{position_val:,.0f}): "
                    f"Free Cash ₹{cap_state['available_cash']:,.0f}, Open {cap_state['open_count']}/{MAX_OPEN_PAPER_TRADES}. "
                    f"Active winners protected."
                )
                return -3

    resolved_expiry = _resolve_max_hold_days(horizon, notes)
    cursor.execute("""
    INSERT INTO paper_trades (
        timestamp, trial_day, symbol, company_name, horizon, strategy_name,
        trade_type, allocated_capital, entry_price, quantity, position_value,
        stop_loss, target_1, target_2, confidence, status, current_price,
        expiry_days, rollover_count, price_source, price_updated_at, notes
    ) VALUES (?, ?, ?, ?, ?, ?, 'PAPER', ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, 0, 'ENTRY', ?, ?)
    """, (
        ts, trial_day, sym, company_name or sym, horizon.lower(), strategy_name,
        effective_allocation, entry_price, quantity, position_val,
        stop_loss, target_1, target_2, confidence, entry_price, resolved_expiry, ts, notes
    ))
    trade_id = cursor.lastrowid
    conn.commit()
    conn.close()

    # Phase 12: Autonomous Memory Engine Integration (Entry Fingerprint)
    try:
        from memory.trading_memory import log_trade_entry
        from market_breadth import get_market_breadth_score
        from sector_rotation import get_sector_tailwind_score, get_sector_for_symbol

        breadth_data = get_market_breadth_score()
        breadth_pct = float(breadth_data.get("pct_above_20_dma", 50.0))

        sec_name = get_sector_for_symbol(sym)
        sec_tailwind = get_sector_tailwind_score(sym)
        mrs = float(sec_tailwind.get("mansfield_rs", 0.0))
        quadrant = sec_tailwind.get("quadrant", "NEUTRAL")

        log_trade_entry(
            symbol=sym,
            strategy=strategy_name,
            horizon=horizon,
            entry_price=entry_price,
            market_breadth_pct=breadth_pct,
            sector_name=sec_name,
            sector_mrs=mrs,
            sector_quadrant=quadrant,
            rvol=1.5,
            trade_id=trade_id,
            tags=f"{sym} {strategy_name} {horizon} {sec_name}"
        )
    except Exception as mem_err:
        logger.debug(f"Memory entry log skipped: {mem_err}")

    # HyperGrok Trade Lifecycle Integration
    try:
        from trade_lifecycle import TradeLifecycleManager
        tl_mgr = TradeLifecycleManager()
        tl_mgr.create_trade_from_signal(
            symbol=sym,
            strategy_name=strategy_name,
            horizon=horizon,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            confidence=confidence,
            allocated_capital=ALLOCATION_PER_TRADE
        )
    except Exception as tl_err:
        logger.debug(f"Lifecycle logging skipped: {tl_err}")

    logger.info(
        f"[PAPER TRADE #{trade_id}] Day {trial_day}/{TRIAL_TOTAL_DAYS}: {sym} ({horizon.upper()}) | "
        f"Bought {quantity} shares @ ₹{entry_price:.2f} (Total: ₹{position_val:.2f}) | "
        f"SL: ₹{stop_loss:.2f} | T1: ₹{target_1:.2f}"
    )
    return trade_id


def calculate_paper_trade_pnl(
    entry_price: float,
    exit_price: float,
    quantity: int,
    horizon: str
) -> Tuple[float, float, float, float, float]:
    """
    Computes exact statutory taxes and friction under Finance Act 2024 via the unified risk_engine.
    Returns (gross_pnl, brokerage_friction, statutory_tax, dp_charge, net_pnl).
    """
    from risk_engine import calculate_statutory_friction_and_tax
    return calculate_statutory_friction_and_tax(entry_price, exit_price, quantity, horizon)


def _resolve_intraday_bar_sequence(
    symbol: str,
    sl: Optional[float],
    target_1: Optional[float],
    target_2: Optional[float],
    bar_open: Optional[float] = None,
    target_date_str: Optional[str] = None,
    entry_ts_str: Optional[str] = None
) -> Dict[str, Any]:
    """
    Resolves exact intraday event chronology using 5m candles when multiple triggers
    (e.g., SL and T1/T2, or post-entry guard on same day) could fire on the same daily bar.
    Returns dict: {"stop_first": bool, "t1_then_be_sl": bool, "post_entry_high": float|None, "post_entry_low": float|None}.
    """
    result = {"stop_first": False, "t1_then_be_sl": False, "post_entry_high": None, "post_entry_low": None}
    if symbol.startswith("TEST"):
        if bar_open is not None and sl is not None and target_2 is not None:
            if bar_open <= sl:
                result["stop_first"] = True
            elif bar_open >= target_2:
                result["stop_first"] = False
            else:
                result["stop_first"] = abs(bar_open - sl) <= abs(target_2 - bar_open)
        return result

    try:
        from angel_data_client import fetch_ohlcv_angel_first
        bars = fetch_ohlcv_angel_first(f"{symbol}.NS", days=5, interval="FIVE_MINUTE")
        if bars is not None and not bars.empty:
            idx_ist = bars.index.tz_convert("Asia/Kolkata") if bars.index.tzinfo else bars.index
            bars = bars.copy()
            bars["_ist_ts"] = idx_ist
            if target_date_str:
                bars = bars[bars["_ist_ts"].dt.strftime("%Y-%m-%d") == target_date_str]
            if entry_ts_str and len(entry_ts_str) >= 19:
                try:
                    entry_dt = datetime.fromisoformat(entry_ts_str.replace("Z", "+00:00"))
                    if entry_dt.tzinfo is None:
                        entry_dt = entry_dt.replace(tzinfo=timezone.utc)
                    entry_ist = entry_dt.astimezone(timezone(timedelta(hours=5, minutes=30)))
                    bars = bars[bars["_ist_ts"] >= entry_ist]
                except Exception:
                    pass

            if not bars.empty:
                result["post_entry_high"] = float(bars["High"].max())
                result["post_entry_low"] = float(bars["Low"].min())
                t1_hit_seen = False
                for _, row in bars.iterrows():
                    hi = float(row["High"])
                    lo = float(row["Low"])
                    if sl is not None and lo <= sl and not t1_hit_seen:
                        result["stop_first"] = True
                        return result
                    if target_2 is not None and hi >= target_2:
                        result["stop_first"] = False
                        return result
                    if target_1 is not None and hi >= target_1:
                        t1_hit_seen = True
                if t1_hit_seen and sl is not None:
                    # Check if after hitting T1 intraday, price reversed back to breakeven
                    t1_bars = bars[bars["High"] >= target_1]
                    if not t1_bars.empty:
                        first_t1_ts = t1_bars["_ist_ts"].iloc[0]
                        after_t1 = bars[bars["_ist_ts"] > first_t1_ts]
                        if not after_t1.empty and float(after_t1["Low"].min()) <= sl:
                            result["t1_then_be_sl"] = True
                return result
    except Exception as e:
        logger.debug(f"5m intraday sequence check fallback for {symbol}: {e}")

    # Conservative OHLC tie-breaker fallback
    if bar_open is not None and sl is not None and target_2 is not None:
        if bar_open <= sl:
            result["stop_first"] = True
        elif bar_open >= target_2:
            result["stop_first"] = False
        else:
            result["stop_first"] = abs(bar_open - sl) <= abs(target_2 - bar_open)
    return result


def evaluate_swing_momentum_continuation(
    symbol: str,
    entry_price: float,
    current_price: float,
    stop_loss: Optional[float],
    target_1: Optional[float],
    target_2: Optional[float],
    hist_df: Optional[Any] = None,
    use_smc: bool = True
) -> Dict[str, Any]:
    """
    Autonomous AI Momentum Judge for expired / expiring swing setups.
    Determines whether a stock whose swing horizon expired still holds bullish
    institutional momentum to hit Target 1 / Target 2 and deserves rollover or re-addition.
    """
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    out = {
        "symbol": clean_sym,
        "decision": "LET_EXPIRE",
        "momentum_score": 0.0,
        "ema20": None,
        "sma50": None,
        "rsi14": None,
        "roc5": None,
        "roc10": None,
        "vol_ratio": None,
        "smc_bias": "NEUTRAL",
        "suggested_sl": float(stop_loss or round(current_price * 0.95, 2)),
        "rationale": ""
    }

    if hist_df is None:
        if clean_sym.startswith("TEST"):
            out["momentum_score"] = 20.0
            out["rationale"] = "Synthetic test symbol without live price history"
            return out
        try:
            from angel_data_client import fetch_ohlcv_angel_first
            hist_df = fetch_ohlcv_angel_first(f"{clean_sym}.NS", days=190, interval="ONE_DAY")
        except Exception as e:
            out["rationale"] = f"History fetch failed: {e}"
            return out

    if hist_df is None or len(hist_df) < 25:
        out["rationale"] = "Insufficient daily bars (<25) for momentum evaluation"
        return out

    closes = hist_df["Close"].astype(float)
    lows = hist_df["Low"].astype(float) if "Low" in hist_df else closes
    vols = hist_df["Volume"].astype(float) if "Volume" in hist_df else None

    last_close = float(current_price or closes.iloc[-1])
    ema20_s = closes.ewm(span=20, adjust=False).mean()
    ema20 = float(ema20_s.iloc[-1])
    ema20_prev = float(ema20_s.iloc[-6]) if len(ema20_s) >= 6 else ema20
    sma50 = float(closes.rolling(50, min_periods=20).mean().iloc[-1])

    # 14-day RSI
    delta = closes.diff()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    last_gain = float(gain.iloc[-1]) if not math.isnan(gain.iloc[-1]) else 0.0
    last_loss = float(loss.iloc[-1]) if not math.isnan(loss.iloc[-1]) else 0.0
    if last_loss == 0.0:
        rsi14 = 100.0 if last_gain > 0 else 50.0
    else:
        rs = last_gain / last_loss
        rsi14 = 100.0 - (100.0 / (1.0 + rs))

    roc5 = ((last_close / float(closes.iloc[-6])) - 1.0) * 100.0 if len(closes) >= 6 else 0.0
    roc10 = ((last_close / float(closes.iloc[-11])) - 1.0) * 100.0 if len(closes) >= 11 else roc5

    vol_ratio = 1.0
    if vols is not None and len(vols) >= 20:
        v20 = float(vols.tail(20).mean())
        v5 = float(vols.tail(5).mean())
        if v20 > 0:
            vol_ratio = round(v5 / v20, 2)

    smc_bias = "NEUTRAL"
    if use_smc and not clean_sym.startswith("TEST"):
        try:
            from smart_money_engine import analyze_smart_money
            smc = analyze_smart_money(clean_sym, period="3mo")
            smc_bias = str(smc.get("bias") or "NEUTRAL").upper()
        except Exception:
            pass

    out.update({
        "ema20": round(ema20, 2),
        "sma50": round(sma50, 2),
        "rsi14": round(rsi14, 1),
        "roc5": round(roc5, 2),
        "roc10": round(roc10, 2),
        "vol_ratio": vol_ratio,
        "smc_bias": smc_bias,
    })

    # Capital protection disqualifiers
    if stop_loss is not None and last_close <= float(stop_loss) * 1.005:
        out["rationale"] = f"Near/Below Stop Loss (CMP ₹{last_close:.2f} <= SL ₹{float(stop_loss):.2f})"
        return out

    active_target = float(target_1) if (target_1 and last_close < float(target_1)) else float(target_2 or (last_close * 1.05))
    upside_pct = ((active_target - last_close) / last_close) * 100.0 if last_close > 0 else 0.0
    if upside_pct < 0.8:
        out["rationale"] = f"Target virtually achieved ({upside_pct:.2f}% remaining)"
        return out

    # Score pillars (100 points max)
    score = 0.0
    reasons = []

    # 1. Trend Structure (30 pts)
    if last_close >= ema20:
        score += 15.0
        reasons.append(">20EMA")
    if last_close >= sma50:
        score += 10.0
        reasons.append(">50SMA")
    if ema20 > ema20_prev:
        score += 5.0
        reasons.append("EMA20 rising")

    # 2. Momentum Oscillator (25 pts)
    if 48.0 <= rsi14 <= 76.0:
        score += 15.0
        reasons.append(f"RSI {rsi14:.1f} bullish")
    elif 42.0 <= rsi14 < 48.0:
        score += 8.0
    if roc5 > 0.0 or roc10 > 1.5:
        score += 10.0
        reasons.append(f"ROC10 {roc10:+.1f}%")
    elif roc5 > -1.0 and last_close >= ema20:
        score += 5.0

    # 3. Institutional Volume & SMC (20 pts)
    if vol_ratio >= 0.90:
        score += 10.0
    elif vol_ratio >= 0.70 and last_close >= ema20:
        score += 5.0
    if smc_bias == "BULLISH":
        score += 10.0
        reasons.append("SMC Bullish")
    elif smc_bias == "NEUTRAL" and last_close >= ema20:
        score += 5.0

    # 4. Trade Health & Target Potential (25 pts)
    pnl_from_entry = ((last_close - float(entry_price)) / float(entry_price)) * 100.0 if entry_price > 0 else 0.0
    if pnl_from_entry >= 1.5:
        score += 15.0
        reasons.append(f"Trade +{pnl_from_entry:.1f}%")
    elif pnl_from_entry >= -1.5:
        score += 10.0
    if upside_pct >= 1.5:
        score += 10.0
        reasons.append(f"+{upside_pct:.1f}% to Target")

    out["momentum_score"] = round(score, 1)

    if score >= 60.0 and (last_close >= ema20 or last_close >= sma50):
        out["decision"] = "RE_ACTIVATE"
        recent_5d_low = float(lows.tail(5).min())
        base_sl = float(stop_loss or (last_close * 0.95))
        structural_sl = max(base_sl, recent_5d_low * 0.992, ema20 * 0.985)
        if pnl_from_entry >= 4.0:
            structural_sl = max(structural_sl, float(entry_price) * 1.002)
        capped_sl = min(structural_sl, last_close * 0.98)
        out["suggested_sl"] = round(max(base_sl, capped_sl), 2)
        out["rationale"] = f"Score {score:.0f}/100: " + " | ".join(reasons[:5])
    else:
        out["rationale"] = f"Score {score:.0f}/100 (<60 threshold): Trend/momentum insufficient (RSI {rsi14:.1f}, ROC5 {roc5:+.1f}%)"

    return out


def _record_momentum_decision(
    cursor: sqlite3.Cursor,
    trade_id: int,
    eval_res: Dict[str, Any],
    prev_expiry: int,
    new_expiry: Optional[int] = None,
    new_sl: Optional[float] = None,
    resulting_trade_id: Optional[int] = None
):
    """Persists transparent AI momentum audit logs for Dashboard display."""
    try:
        cursor.execute("""
        INSERT INTO paper_momentum_decisions (
            created_at, trade_id, symbol, decision, momentum_score,
            ema20, sma50, rsi14, roc5, smc_bias, rationale,
            prev_expiry_days, new_expiry_days, new_stop_loss, resulting_trade_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            get_ist_now().isoformat(),
            trade_id,
            eval_res.get("symbol", ""),
            eval_res.get("decision", "LET_EXPIRE"),
            float(eval_res.get("momentum_score", 0.0)),
            eval_res.get("ema20"),
            eval_res.get("sma50"),
            eval_res.get("rsi14"),
            eval_res.get("roc5"),
            eval_res.get("smc_bias"),
            eval_res.get("rationale", ""),
            prev_expiry,
            new_expiry,
            new_sl,
            resulting_trade_id
        ))
    except Exception as e:
        logger.debug(f"Could not log momentum decision for #{trade_id}: {e}")


def update_paper_trades_live(
    live_prices: Optional[Dict[str, float]] = None,
    day_ohlc: Optional[Dict[str, Dict[str, Any]]] = None,
    auto_rollover: bool = True,
    as_of_date_override: Optional[Any] = None
) -> List[Dict[str, Any]]:
    """
    Checks all open paper trades against current market prices, full intraday OHLC (High/Low/Open),
    and holding time windows.
    Executes exits when:
      - Stop Loss hit (intraday Low <= SL or LTP <= SL) -> STOP_LOSS_HIT
      - Target 2 hit (intraday High >= T2 or LTP >= T2) -> TARGET_2_HIT
      - Intraday EOD (15:15 IST) -> INTRADAY_EOD_SQUAREOFF
      - Holding time window elapsed:
          * If >= Target 1 -> TARGET_1_HIT
          * Else if Momentum Judge scores >= 60 -> Autonomous Rollover (+10d, trails SL)
          * Else -> TIME_EXPIRED
    Ratchets stop-loss to Breakeven when intraday High or LTP hits Target 1.
    Returns list of exit events occurred.
    """
    from market_calendar import calculate_trial_market_days

    init_paper_trading_db()
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
    SELECT id, symbol, horizon, strategy_name, entry_price, quantity, stop_loss, target_1, target_2,
           timestamp, notes, trigger_stage, COALESCE(expiry_days, 0), COALESCE(rollover_count, 0),
           current_price, COALESCE(price_source, 'YFINANCE'), price_updated_at,
           COALESCE(partial_t1_booked, 0), COALESCE(partial_t1_qty, 0),
           COALESCE(partial_t1_pnl, 0.0), COALESCE(partial_t1_gross, 0.0)
    FROM paper_trades WHERE status = 'OPEN'
    """)
    open_trades = cursor.fetchall()

    if not open_trades:
        conn.close()
        return []

    # Fetch live OHLC (Open, High, Low, Close/LTP) if neither live_prices nor day_ohlc supplied
    fetched_ohlc: Dict[str, Dict[str, Any]] = {}
    if day_ohlc is not None:
        fetched_ohlc = day_ohlc
        if live_prices is None:
            live_prices = {k: float(v.get("ltp") or v.get("close") or 0.0) for k, v in day_ohlc.items() if isinstance(v, dict)}
    elif live_prices is None:
        live_prices = {}
        unique_syms = list(set([r[1] for r in open_trades if not r[1].startswith("TEST")]))
        try:
            from angel_data_client import get_realtime_batch_ohlc
            fetched_ohlc = get_realtime_batch_ohlc(unique_syms)
            for s, q in fetched_ohlc.items():
                if q.get("ltp"):
                    live_prices[s] = float(q["ltp"])
        except Exception as e:
            logger.debug(f"Angel One batch OHLC fallback: {e}")

    now_ist = get_ist_now()
    if as_of_date_override is not None:
        from market_calendar import to_date_object
        today_date = to_date_object(as_of_date_override)
    else:
        today_date = now_ist.date()
    today_str = today_date.strftime("%Y-%m-%d")
    is_eod_squareoff = (now_ist.hour > 15 or (now_ist.hour == 15 and now_ist.minute >= 15))
    exit_events = []
    ts = datetime.now(timezone.utc).isoformat()
    ist_ts = now_ist.isoformat()

    for trade in open_trades:
        tid, sym, horizon, strat, entry, qty, sl, t1, t2, ts_str, notes, curr_stage, db_expiry, roll_cnt, prev_cmp, prev_src, prev_upd, p_t1_booked, p_t1_qty, p_t1_pnl, p_t1_gross = trade
        bar = fetched_ohlc.get(sym) or fetched_ohlc.get(f"{sym}.NS") or {}
        incoming_src = str(bar.get("source") or ("EXPLICIT_OVERRIDE" if day_ohlc is None else "DAY_OHLC"))
        curr_price = float(live_prices.get(sym) or bar.get("ltp") or bar.get("close") or entry)

        # Feed Priority Guard: During active market hours (09:15-15:30 IST), do NOT let delayed
        # Yahoo Finance quotes overwrite live Angel One ticks written within the last 5 minutes.
        is_market_session_now = (
            (now_ist.hour == 9 and now_ist.minute >= 15)
            or (10 <= now_ist.hour < 15)
            or (now_ist.hour == 15 and now_ist.minute <= 30)
        )
        defer_to_angel = False
        if (
            is_market_session_now
            and incoming_src.startswith("YFINANCE")
            and str(prev_src or "").upper() == "ANGEL_ONE"
            and prev_upd
            and prev_cmp
        ):
            try:
                upd_dt = datetime.fromisoformat(str(prev_upd).replace("Z", "+00:00"))
                if upd_dt.tzinfo is None:
                    upd_dt = upd_dt.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
                if (now_ist - upd_dt).total_seconds() < 300:
                    defer_to_angel = True
                    curr_price = float(prev_cmp)
            except Exception:
                pass

        trade_date = ts_str[:10] if ts_str else today_str
        use_bar_ohlc = bool(bar) and not defer_to_angel and (
            bool(bar.get("force_ohlc"))
            or trade_date < today_str
        )

        # If entered TODAY and bar exists for today, validate only post-entry 5m candles if non-TEST
        if bool(bar) and not defer_to_angel and trade_date == today_str and not bar.get("force_ohlc") and not sym.startswith("TEST"):
            seq_same_day = _resolve_intraday_bar_sequence(
                sym, sl, t1, t2, bar_open=curr_price, target_date_str=today_str, entry_ts_str=ts_str
            )
            eff_high = seq_same_day.get("post_entry_high") or curr_price
            eff_low = seq_same_day.get("post_entry_low") or curr_price
            bar_open = curr_price
        elif use_bar_ohlc:
            eff_high = float(bar.get("high") or curr_price)
            eff_low = float(bar.get("low") or curr_price)
            bar_open = float(bar.get("open") or curr_price)
        else:
            eff_high = curr_price
            eff_low = curr_price
            bar_open = curr_price

        if not defer_to_angel:
            cursor.execute(
                "UPDATE paper_trades SET current_price = ?, day_high = ?, day_low = ?, last_checked_at = ?, price_source = ?, price_updated_at = ? WHERE id = ?",
                (curr_price, eff_high, eff_low, ist_ts, incoming_src, ts, tid)
            )

        # Calculate exact trading days elapsed
        cal = calculate_trial_market_days(trade_date, total_target_days=60, as_of_date=today_date)
        elapsed_days = len(cal.get("trading_days_elapsed", [])) or 1
        max_hold_days = _resolve_max_hold_days(horizon, notes, db_expiry)

        # Intraday chronology check when both SL & T2 (or SL & T1) fall in same day's High-Low range
        stop_first = False
        t1_then_be_sl = False
        sl_breached = (sl is not None and eff_low <= sl)
        t2_reached = (t2 is not None and eff_high >= t2)
        t1_reached = (t1 is not None and eff_high >= t1)

        if sl_breached and (t2_reached or t1_reached):
            seq = _resolve_intraday_bar_sequence(
                sym, sl, t1, t2, bar_open=bar_open, target_date_str=today_str
            )
            stop_first = bool(seq.get("stop_first", False))

        should_exit = False
        exit_reason = None
        exit_fill_price = curr_price

        # Check 1: Stop-Loss Breach (takes priority if stop_first OR no T2 reached)
        if sl_breached and (stop_first or not t2_reached):
            should_exit = True
            exit_reason = "STOP_LOSS_HIT"
            if use_bar_ohlc and bar_open is not None and bar_open <= sl:
                exit_fill_price = float(bar_open)
            elif use_bar_ohlc:
                exit_fill_price = float(sl)
            else:
                exit_fill_price = curr_price

        # Check 2: Target 2 Full Runner Achieved
        elif t2_reached and not stop_first:
            should_exit = True
            exit_reason = "TARGET_2_HIT"
            if use_bar_ohlc and bar_open is not None and bar_open >= t2:
                exit_fill_price = float(bar_open)
            elif use_bar_ohlc:
                exit_fill_price = float(t2)
            else:
                exit_fill_price = curr_price

        # Check 3: Intraday EOD Square-off
        elif horizon.lower() == "intraday" and is_eod_squareoff:
            should_exit = True
            exit_reason = "INTRADAY_EOD_SQUAREOFF"
            exit_fill_price = curr_price

        # Check 4: Time-Based Expiration -> Evaluate Momentum Rollover BEFORE closing!
        elif elapsed_days >= max_hold_days:
            if t1 is not None and (curr_price >= t1 or t1_reached):
                should_exit = True
                exit_reason = "TARGET_1_HIT"
                exit_fill_price = max(curr_price, float(t1)) if t1_reached and curr_price < t1 else curr_price
            elif auto_rollover and horizon.lower() == "swing" and int(roll_cnt or 0) < 2:
                eval_res = evaluate_swing_momentum_continuation(
                    symbol=sym,
                    entry_price=entry,
                    current_price=curr_price,
                    stop_loss=sl,
                    target_1=t1,
                    target_2=t2
                )
                if eval_res["decision"] == "RE_ACTIVATE":
                    new_expiry = max_hold_days + 10
                    new_sl = float(eval_res["suggested_sl"])
                    new_roll_cnt = int(roll_cnt or 0) + 1
                    mom_score = float(eval_res["momentum_score"])
                    roll_note = f"AI Momentum Rollover #{new_roll_cnt} (+10d to {new_expiry}d, SL ₹{new_sl:.2f}): {eval_res['rationale']}"
                    existing_notes = str(notes or "")
                    combined_notes = f"{existing_notes} | {roll_note}" if roll_note not in existing_notes else existing_notes
                    cursor.execute("""
                    UPDATE paper_trades
                    SET expiry_days = ?, rollover_count = ?, stop_loss = ?,
                        momentum_score = ?, trigger_stage = 'MOMENTUM_ROLLOVER', notes = ?
                    WHERE id = ?
                    """, (new_expiry, new_roll_cnt, new_sl, mom_score, combined_notes, tid))
                    _record_momentum_decision(
                        cursor, tid, eval_res, prev_expiry=max_hold_days,
                        new_expiry=new_expiry, new_sl=new_sl, resulting_trade_id=tid
                    )
                    logger.info(f"[PAPER ROLLOVER #{tid}] {sym} extended +{new_expiry - max_hold_days}d | Score {mom_score}/100 | SL -> ₹{new_sl:.2f}")
                    sl = new_sl
                    notes = combined_notes
                    curr_stage = "MOMENTUM_ROLLOVER"
                else:
                    _record_momentum_decision(cursor, tid, eval_res, prev_expiry=max_hold_days)
                    should_exit = True
                    exit_reason = "TIME_EXPIRED"
                    exit_fill_price = curr_price
            else:
                should_exit = True
                exit_reason = "TIME_EXPIRED"
                exit_fill_price = curr_price

        # Check 5: Active Position Management (Intraday/LTP T1 Hit Ratchet & Stage Badge)
        if not should_exit:
            stage_status = "ACTIVE"
            if t1 is not None and (curr_price >= t1 or t1_reached):
                stage_status = "TARGET_1_HIT"
                new_sl = max(sl or 0.0, entry)

                # Check if after hitting T1 intraday, price reversed below breakeven
                if use_bar_ohlc and eff_low <= new_sl and curr_price <= new_sl:
                    should_exit = True
                    exit_reason = "STOP_LOSS_HIT"
                    exit_fill_price = float(new_sl)
                elif t2 is not None and t2 > t1 and curr_price >= (t1 + 0.5 * (t2 - t1)):
                    new_sl = max(new_sl, t1)
                    trail_note = f"Stop ratcheted to lock T1 profits @ ₹{new_sl:.2f}"
                elif t2 is not None and t2 > t1 and curr_price >= (t1 + 0.25 * (t2 - t1)):
                    # Add +0.5% friction cushion above entry so STT/DP charges never turn a T1 runner into a net loss
                    new_sl = max(new_sl, round(entry * 1.005, 2))
                    trail_note = f"T1 sustained · Stop elevated to Entry+0.5% friction shield @ ₹{new_sl:.2f}"
                else:
                    src_tag = "Intraday High hit T1" if (t1_reached and curr_price < t1) else "T1 hit"
                    trail_note = f"{src_tag} · Stop trailed to breakeven @ ₹{new_sl:.2f}"

                if not should_exit:
                    scale_note = ""
                    if not p_t1_booked and qty >= 2:
                        scale_qty = qty // 2
                        rem_qty = qty - scale_qty
                        fill_t1 = max(float(t1), float(entry))
                        p_gross, _p_fric, _p_tax, _p_dp, p_net = calculate_paper_trade_pnl(entry, fill_t1, scale_qty, horizon)
                        rem_pos_val = round(rem_qty * entry, 2)
                        cursor.execute("""
                        UPDATE paper_trades
                        SET quantity = ?, position_value = ?, partial_t1_booked = 1,
                            partial_t1_qty = ?, partial_t1_pnl = ?, partial_t1_gross = ?
                        WHERE id = ?
                        """, (rem_qty, rem_pos_val, scale_qty, p_net, p_gross, tid))
                        p_t1_booked = 1
                        p_t1_qty = scale_qty
                        p_t1_pnl = p_net
                        p_t1_gross = p_gross
                        qty = rem_qty
                        scale_note = f"Booked 50% ({scale_qty} sh @ ₹{fill_t1:.2f}, +₹{p_net:.2f} locked, ₹{round(scale_qty * entry, 0):,.0f} cash freed) · "
                        logger.info(f"[PAPER T1 SCALE-OUT #{tid}] {sym}: Sold {scale_qty} sh @ ₹{fill_t1:.2f} | Net +₹{p_net:.2f} | Runner {rem_qty} sh")

                    if new_sl > (sl or 0.0) or curr_stage != "TARGET_1_HIT" or scale_note:
                        existing_notes = str(notes or "")
                        full_note = f"{scale_note}{trail_note}"
                        combined_notes = f"{existing_notes} | {full_note}" if full_note not in existing_notes else existing_notes
                        cursor.execute("""
                        UPDATE paper_trades SET stop_loss = ?, notes = ?, trigger_stage = ?
                        WHERE id = ?
                        """, (new_sl, combined_notes, stage_status, tid))
                        logger.info(f"[PAPER #{tid}] {sym} ({horizon.upper()}): {trail_note} (CMP: ₹{curr_price:.2f}, DayHigh: ₹{eff_high:.2f})")
                    else:
                        cursor.execute("UPDATE paper_trades SET trigger_stage = ? WHERE id = ?", (stage_status, tid))
            else:
                if curr_stage == "MOMENTUM_ROLLOVER" or curr_stage == "RE_ADDED_MOMENTUM":
                    stage_status = curr_stage
                elif sl is not None and curr_price <= sl * 1.01:
                    stage_status = "NEAR_SL"
                elif curr_price > entry:
                    stage_status = "IN_PROFIT"
                else:
                    stage_status = "ACTIVE"
                cursor.execute("UPDATE paper_trades SET trigger_stage = ? WHERE id = ?", (stage_status, tid))

        # Handle Exit
        if should_exit:
            gross, friction, tax, dp, net = calculate_paper_trade_pnl(entry, exit_fill_price, qty, horizon)
            if p_t1_booked and p_t1_qty > 0:
                gross = round(gross + float(p_t1_gross or 0.0), 2)
                net = round(net + float(p_t1_pnl or 0.0), 2)
                orig_cost = max(entry * (qty + int(p_t1_qty)), 1.0)
                pnl_pct = round((net / orig_cost) * 100.0, 2)
            else:
                pnl_pct = round(((exit_fill_price - entry) / entry) * 100, 2)
            new_status = "CLOSED"
            close_note = f"Closed via {exit_reason} on Market Day {elapsed_days}/{max_hold_days}"
            existing_notes = str(notes or "")
            combined_notes = f"{existing_notes} | {close_note}" if existing_notes else close_note

            cursor.execute("""
            UPDATE paper_trades SET
                status = ?, exit_price = ?, exit_time = ?, exit_reason = ?, trigger_stage = ?,
                gross_pnl = ?, statutory_tax = ?, brokerage_friction = ?,
                dp_charge = ?, net_pnl = ?, pnl_percent = ?, notes = ?
            WHERE id = ?
            """, (new_status, exit_fill_price, ts, exit_reason, exit_reason, gross, tax, friction, dp, net, pnl_pct, combined_notes, tid))

            # Phase 12: Autonomous Memory Engine Integration (Outcome Learning Loop)
            try:
                from memory.trading_memory import log_trade_outcome
                log_trade_outcome(
                    trade_id=tid,
                    symbol=sym,
                    exit_price=exit_fill_price,
                    net_pnl_pct=pnl_pct,
                    exit_reason=exit_reason,
                    holding_days=elapsed_days
                )
            except Exception as mem_out_err:
                logger.debug(f"Memory outcome log skipped: {mem_out_err}")

            event = {
                "id": tid,
                "symbol": sym,
                "horizon": horizon,
                "entry": entry,
                "exit": exit_fill_price,
                "exit_reason": exit_reason,
                "trigger_stage": exit_reason,
                "net_pnl": net,
                "pnl_pct": pnl_pct,
                "holding_days": elapsed_days
            }
            exit_events.append(event)
            logger.info(f"[PAPER EXIT #{tid}] {sym} ({horizon}) closed via {exit_reason} @ ₹{exit_fill_price:.2f} | Net PnL: ₹{net:+.2f} ({pnl_pct:+.2f}%)")

    conn.commit()
    conn.close()
    return exit_events


def _resolve_tier_allocation(sym: str) -> float:
    """Returns capital allocation matching 3-Tier MCap gate."""
    clean = sym.upper().replace(".NS", "").replace(".BO", "").strip()
    if clean in KNOWN_MIDCAPS:
        return MIDCAP_ALLOCATION
    return LARGE_CAP_ALLOCATION


def reactivate_expired_swing_trade(
    trade_id: int,
    force: bool = False,
    live_price: Optional[float] = None,
    hist_df: Optional[Any] = None,
    eval_res: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Re-adds a TIME_EXPIRED closed swing stock back onto the Live Paper Dashboard
    when our Momentum Judge (or explicit user override) verifies continued upside potential.
    Preserves the historical closed ledger record intact and logs a fresh active rollover trade.
    """
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("SELECT * FROM paper_trades WHERE id = ?", (trade_id,))
    old_row = cur.fetchone()
    if not old_row:
        conn.close()
        return {"success": False, "error": f"Trade #{trade_id} not found"}

    old = dict(old_row)
    sym = old["symbol"].upper().replace(".NS", "").replace(".BO", "").strip()
    horizon = str(old["horizon"] or "swing").lower()

    if old["status"] != "CLOSED" or str(old.get("exit_reason") or "") not in ("TIME_EXPIRED", "TIME_STOP"):
        conn.close()
        return {"success": False, "error": f"Trade #{trade_id} ({sym}) is not a TIME_EXPIRED closed trade"}

    # Guard against duplicate active position or already re-activated rollover
    cur.execute("SELECT id FROM paper_trades WHERE symbol = ? AND horizon = ? AND status = 'OPEN'", (sym, horizon))
    existing_open = cur.fetchone()
    if existing_open:
        conn.close()
        return {"success": False, "error": f"{sym} already has active open position #{existing_open['id']}", "existing_trade_id": existing_open["id"]}

    cur.execute("SELECT id FROM paper_trades WHERE rollover_from_id = ?", (trade_id,))
    already_rolled = cur.fetchone()
    if already_rolled and not force:
        conn.close()
        return {"success": False, "error": f"Expired trade #{trade_id} was already rolled into #{already_rolled['id']}"}

    # Resolve live CMP
    cmp_val = float(live_price or 0.0)
    if cmp_val <= 0 and not sym.startswith("TEST"):
        try:
            from angel_data_client import get_realtime_batch_ohlc
            q = get_realtime_batch_ohlc([sym]).get(sym)
            if q and q.get("ltp"):
                cmp_val = float(q["ltp"])
        except Exception:
            pass
    if cmp_val <= 0 and hist_df is not None and len(hist_df) > 0:
        cmp_val = float(hist_df["Close"].iloc[-1])
    if cmp_val <= 0:
        cmp_val = float(old.get("exit_price") or old.get("current_price") or old["entry_price"])

    # Evaluate momentum continuation
    if eval_res is None:
        eval_res = evaluate_swing_momentum_continuation(
            symbol=sym,
            entry_price=float(old["entry_price"]),
            current_price=cmp_val,
            stop_loss=old.get("stop_loss"),
            target_1=old.get("target_1"),
            target_2=old.get("target_2"),
            hist_df=hist_df
        )

    if eval_res["decision"] != "RE_ACTIVATE" and not force:
        _record_momentum_decision(
            cur, trade_id, eval_res,
            prev_expiry=int(old.get("expiry_days") or 15)
        )
        conn.commit()
        conn.close()
        return {
            "success": False,
            "decision": eval_res["decision"],
            "momentum_score": eval_res["momentum_score"],
            "rationale": eval_res["rationale"]
        }

    # Compute fresh rollover parameters
    new_sl = float(eval_res.get("suggested_sl") or round(cmp_val * 0.95, 2))
    if new_sl >= cmp_val:
        new_sl = round(cmp_val * 0.95, 2)
    old_t1 = float(old.get("target_1") or round(cmp_val * 1.08, 2))
    old_t2 = float(old.get("target_2") or round(cmp_val * 1.15, 2))
    new_t1 = old_t1 if old_t1 >= cmp_val * 1.02 else round(cmp_val * 1.06, 2)
    new_t2 = max(old_t2, round(new_t1 * 1.06, 2))

    alloc = _resolve_tier_allocation(sym) if not sym.startswith("TEST") else ALLOCATION_PER_TRADE
    qty = max(1, int(alloc / cmp_val))
    pos_val = round(qty * cmp_val, 2)
    new_expiry = 15
    new_roll_cnt = int(old.get("rollover_count") or 0) + 1
    mom_score = float(eval_res.get("momentum_score") or 65.0)
    trial_day = get_current_trial_day()
    ts = datetime.now(timezone.utc).isoformat()
    note_txt = f"AI Re-Added from Expired #{trade_id} (Score {mom_score:.0f}/100): {eval_res.get('rationale', 'Manual Rollover')}"

    cur.execute("""
    INSERT INTO paper_trades (
        timestamp, trial_day, symbol, company_name, horizon, strategy_name,
        trade_type, allocated_capital, entry_price, quantity, position_value,
        stop_loss, target_1, target_2, confidence, status, current_price,
        trigger_stage, expiry_days, rollover_count, rollover_from_id, momentum_score,
        last_checked_at, notes
    ) VALUES (?, ?, ?, ?, ?, ?, 'PAPER', ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, 'RE_ADDED_MOMENTUM', ?, ?, ?, ?, ?, ?)
    """, (
        ts, trial_day, sym, old.get("company_name") or sym, horizon,
        f"{old['strategy_name']} (Momentum Rollover)",
        alloc, cmp_val, qty, pos_val, new_sl, new_t1, new_t2,
        min(10, max(7, int(mom_score / 10))), cmp_val,
        new_expiry, new_roll_cnt, trade_id, mom_score,
        get_ist_now().isoformat(), note_txt
    ))
    new_id = cur.lastrowid

    _record_momentum_decision(
        cur, trade_id, eval_res,
        prev_expiry=int(old.get("expiry_days") or 15),
        new_expiry=new_expiry, new_sl=new_sl, resulting_trade_id=new_id
    )
    conn.commit()
    conn.close()

    logger.info(f"[PAPER RE-ADDED #{new_id}] {sym} returned to Live Paper Dashboard from expired #{trade_id} @ ₹{cmp_val:.2f} (Score {mom_score}/100)")
    return {
        "success": True,
        "new_trade_id": new_id,
        "from_trade_id": trade_id,
        "symbol": sym,
        "entry_price": cmp_val,
        "stop_loss": new_sl,
        "target_1": new_t1,
        "target_2": new_t2,
        "expiry_days": new_expiry,
        "momentum_score": mom_score,
        "rationale": eval_res.get("rationale")
    }


def auto_reactivate_expired_momentum_trades(limit: int = 10) -> List[Dict[str, Any]]:
    """
    Scans closed TIME_EXPIRED swing trades that are not currently active and haven't been
    rolled over yet. Automatically brings back those showing strong renewed momentum (>= 60).
    """
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("""
    SELECT p.*
    FROM paper_trades p
    WHERE p.status = 'CLOSED'
      AND p.exit_reason IN ('TIME_EXPIRED', 'TIME_STOP')
      AND p.horizon = 'swing'
      AND p.symbol NOT LIKE 'TEST%'
      AND COALESCE(p.rollover_count, 0) < 2
      AND NOT EXISTS (
          SELECT 1 FROM paper_trades o
          WHERE o.symbol = p.symbol AND o.horizon = p.horizon AND o.status = 'OPEN'
      )
      AND NOT EXISTS (
          SELECT 1 FROM paper_trades r
          WHERE r.rollover_from_id = p.id
      )
    ORDER BY p.id DESC
    LIMIT ?
    """, (limit,))
    candidates = [dict(r) for r in cur.fetchall()]
    conn.close()

    if not candidates:
        return []

    reactivated = []
    syms = list(set([c["symbol"] for c in candidates]))
    ohlc_map = {}
    try:
        from angel_data_client import get_realtime_batch_ohlc
        ohlc_map = get_realtime_batch_ohlc(syms)
    except Exception:
        pass

    for c in candidates:
        sym = c["symbol"]
        ltp = float((ohlc_map.get(sym) or {}).get("ltp") or 0.0) or None
        res = reactivate_expired_swing_trade(c["id"], force=False, live_price=ltp)
        if res.get("success"):
            reactivated.append(res)
    return reactivated


def is_reconciliation_needed(max_stale_minutes: int = 5) -> bool:
    """
    Determines if paper dashboard needs an automatic live Day OHLC catch-up reconciliation
    (e.g., user opened laptop in evening after market closed, or missed yesterday, or stale during session).
    """
    init_paper_trading_db()
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT last_reconciled_at, last_reconciled_date FROM paper_trial_state WHERE id = 1")
    row = cur.fetchone()
    conn.close()

    if not row or not row[0]:
        return True

    last_at_str, last_date_str = row[0], row[1]
    now_ist = get_ist_now()
    today_date = now_ist.date()
    today_str = today_date.strftime("%Y-%m-%d")

    from market_calendar import is_market_trading_day
    is_td, _ = is_market_trading_day(today_date)

    try:
        last_at = datetime.fromisoformat(last_at_str)
        if last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
        else:
            last_at = last_at.astimezone(timezone(timedelta(hours=5, minutes=30)))
    except Exception:
        return True

    age_min = (now_ist - last_at).total_seconds() / 60.0

    # If today is a trading day
    if is_td:
        market_open = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
        market_close = now_ist.replace(hour=15, minute=30, second=0, microsecond=0)
        if market_open <= now_ist <= market_close:
            return age_min >= max_stale_minutes
        if now_ist > market_close:
            # Evening laptop open after market close: ensure we reconciled AFTER 15:30 IST today!
            if last_at < market_close or (last_date_str and last_date_str < today_str):
                return True
        if last_date_str and last_date_str < (today_date - timedelta(days=1)).strftime("%Y-%m-%d"):
            return True
    else:
        # Weekend or holiday: verify last trading session was already reconciled
        check_d = today_date - timedelta(days=1)
        for _ in range(7):
            td_flag, _ = is_market_trading_day(check_d)
            if td_flag:
                if not last_date_str or last_date_str < check_d.strftime("%Y-%m-%d"):
                    return True
                close_dt = datetime(check_d.year, check_d.month, check_d.day, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
                if last_at < close_dt:
                    return True
                break
            check_d -= timedelta(days=1)

    return False


def reconcile_paper_trades_day_ohlc(
    force: bool = False,
    auto_reactivate_expired: bool = True
) -> Dict[str, Any]:
    """
    Full Evening & Missed-Day Catch-Up Reconciliation Engine:
      1. If days were missed since `last_reconciled_date`, chronologically replays each missed
         NSE trading session's High/Low/Close from historical daily bars.
      2. Fetches Today's Live/Closing OHLC via Angel One SmartAPI (falling back to yfinance).
      3. Evaluates SL, Target 2, Target 1 Intraday Breakeven Ratchet, Time Expiry & AI Momentum Rollover.
      4. Optionally scans previously TIME_EXPIRED swing trades for renewed momentum & re-adds them.
      5. Persists exact audit watermark in `paper_trial_state`.
    """
    with _reconcile_lock:
        init_paper_trading_db()
        if not force and not is_reconciliation_needed():
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT last_reconciled_at, last_reconciled_date, last_reconcile_summary FROM paper_trial_state WHERE id = 1")
            r = cur.fetchone()
            conn.close()
            return {
                "status": "fresh",
                "reconciled": False,
                "last_reconciled_at": r[0] if r else None,
                "last_reconciled_date": r[1] if r else None,
                "summary": json.loads(r[2]) if (r and r[2]) else {}
            }

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT last_reconciled_date FROM paper_trial_state WHERE id = 1")
        row_s = cur.fetchone()
        last_rec_date_str = row_s[0] if row_s else None
        cur.execute("SELECT DISTINCT symbol FROM paper_trades WHERE status = 'OPEN' AND symbol NOT LIKE 'TEST%'")
        open_syms = [r[0] for r in cur.fetchall()]
        conn.close()

        now_ist = get_ist_now()
        today_date = now_ist.date()
        today_str = today_date.strftime("%Y-%m-%d")
        all_exits: List[Dict[str, Any]] = []
        missed_days_checked: List[str] = []

        # Step 1: Replay any missed NSE trading days strictly between last_rec_date_str and today_date
        if last_rec_date_str and open_syms:
            try:
                from market_calendar import to_date_object, is_market_trading_day
                last_rec_dt = to_date_object(last_rec_date_str)
                missed_trading_dates = []
                d_ptr = last_rec_dt + timedelta(days=1)
                while d_ptr < today_date:
                    is_td, _ = is_market_trading_day(d_ptr)
                    if is_td:
                        missed_trading_dates.append(d_ptr.strftime("%Y-%m-%d"))
                    d_ptr += timedelta(days=1)

                if missed_trading_dates:
                    from angel_data_client import fetch_ohlcv_angel_first
                    hist_cache = {}
                    for sym in open_syms:
                        try:
                            df_m = fetch_ohlcv_angel_first(f"{sym}.NS", days=35, interval="ONE_DAY")
                            if df_m is not None and not df_m.empty:
                                df_m = df_m.copy()
                                if getattr(df_m.index, "tz", None) is not None:
                                    df_m.index = df_m.index.tz_localize(None)
                                df_m.index = df_m.index.strftime("%Y-%m-%d")
                                hist_cache[sym] = df_m
                        except Exception:
                            pass

                    for md_str in missed_trading_dates:
                        day_map = {}
                        for sym, df_m in hist_cache.items():
                            if md_str in df_m.index:
                                row_m = df_m.loc[md_str]
                                day_map[sym] = {
                                    "open": float(row_m["Open"]),
                                    "high": float(row_m["High"]),
                                    "low": float(row_m["Low"]),
                                    "close": float(row_m["Close"]),
                                    "ltp": float(row_m["Close"]),
                                    "source": "ANGEL_CATCHUP",
                                }
                        if day_map:
                            exits_d = update_paper_trades_live(
                                day_ohlc=day_map,
                                auto_rollover=True,
                                as_of_date_override=md_str
                            )
                            all_exits.extend(exits_d)
                            missed_days_checked.append(md_str)
            except Exception as catchup_err:
                logger.warning(f"Missed-day catch-up warning: {catchup_err}")

        # Step 2: Check Today's Live/Closing Full OHLC (Angel One primary, yfinance fallback)
        today_exits = update_paper_trades_live(auto_rollover=True)
        all_exits.extend(today_exits)

        # Step 2.5: Recycle capital from aged stagnant swing laggards (>= 15 market days, <= +0.5%)
        stagnant_exits = []
        try:
            stagnant_exits = prune_stagnant_positions(max_stagnant_days=15, min_gain_pct=0.5)
            all_exits.extend(stagnant_exits)
        except Exception as st_err:
            logger.warning(f"Stagnant capital prune warning: {st_err}")

        # Step 3: Check previously TIME_EXPIRED swing trades for renewed momentum & re-add
        reactivated = []
        if auto_reactivate_expired:
            try:
                reactivated = auto_reactivate_expired_momentum_trades()
            except Exception as re_err:
                logger.warning(f"Auto reactivate expired check warning: {re_err}")

        summary_obj = {
            "reconciled_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
            "checked_symbols": len(open_syms),
            "missed_days_replayed": missed_days_checked,
            "exits_count": len(all_exits),
            "stagnant_pruned_count": len(stagnant_exits),
            "reactivated_count": len(reactivated),
        }

        conn_w = get_db_connection()
        cur_w = conn_w.cursor()
        cur_w.execute(
            "UPDATE paper_trial_state SET last_reconciled_at = ?, last_reconciled_date = ?, last_reconcile_summary = ? WHERE id = 1",
            (now_ist.isoformat(), today_str, json.dumps(summary_obj))
        )
        conn_w.commit()
        conn_w.close()

        return {
            "status": "reconciled",
            "reconciled": True,
            "last_reconciled_at": now_ist.isoformat(),
            "last_reconciled_date": today_str,
            "exits_triggered": all_exits,
            "reactivated": reactivated,
            "summary": summary_obj,
        }


def auto_reconcile_if_stale(max_stale_minutes: int = 5) -> Optional[Dict[str, Any]]:
    """Safe non-failing wrapper called automatically when opening the Paper Dashboard."""
    try:
        if is_reconciliation_needed(max_stale_minutes=max_stale_minutes):
            return reconcile_paper_trades_day_ohlc(force=False, auto_reactivate_expired=True)
    except Exception as e:
        logger.warning(f"Auto-reconcile skipped due to transient error: {e}")
    return None


def get_paper_trading_summary(include_test_trades: bool = False) -> Dict[str, Any]:
    """Generates comprehensive metrics for the 30-day forward paper trial."""
    init_paper_trading_db()
    conn = get_db_connection()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM paper_trial_state WHERE id = 1")
    state = cursor.fetchone()
    total_days = state["total_market_days"] if state else 30
    start_date = state["start_date"] if state else get_ist_now().strftime("%Y-%m-%d")

    from market_calendar import calculate_trial_market_days
    cal_info = calculate_trial_market_days(start_date, total_days)
    current_day = cal_info["current_market_day"]

    # Keep database synchronized with market calendar
    if state and state["current_market_day"] != current_day:
        conn_u = get_db_connection()
        cur_u = conn_u.cursor()
        cur_u.execute("UPDATE paper_trial_state SET current_market_day = ? WHERE id = 1", (current_day,))
        conn_u.commit()
        conn_u.close()

    if include_test_trades:
        cursor.execute("SELECT * FROM paper_trades ORDER BY id DESC")
    else:
        cursor.execute("SELECT * FROM paper_trades WHERE symbol NOT LIKE 'TEST%' ORDER BY id DESC")
    all_trades = [dict(r) for r in cursor.fetchall()]

    momentum_decisions = []
    try:
        cursor.execute("""
        SELECT * FROM paper_momentum_decisions
        WHERE symbol NOT LIKE 'TEST%'
        ORDER BY id DESC LIMIT 12
        """)
        momentum_decisions = [dict(r) for r in cursor.fetchall()]
    except Exception:
        pass
    conn.close()

    reconcile_meta = {
        "last_reconciled_at": state["last_reconciled_at"] if state and "last_reconciled_at" in state.keys() else None,
        "last_reconciled_date": state["last_reconciled_date"] if state and "last_reconciled_date" in state.keys() else None,
        "summary": json.loads(state["last_reconcile_summary"]) if (state and "last_reconcile_summary" in state.keys() and state["last_reconcile_summary"]) else {}
    }

    open_trades = [t for t in all_trades if t["status"] == "OPEN"]
    closed_trades = [t for t in all_trades if t["status"] == "CLOSED"]

    partial_open_realized = sum([float(t.get("partial_t1_pnl") or 0.0) for t in open_trades])
    realized_net_pnl = round(sum([t["net_pnl"] for t in closed_trades]) + partial_open_realized, 2)
    unrealized_net_pnl = sum([
        round(((t["current_price"] or t["entry_price"]) - t["entry_price"]) * t["quantity"], 2)
        for t in open_trades
    ])

    wins = [t for t in closed_trades if t["net_pnl"] > 0]
    losses = [t for t in closed_trades if t["net_pnl"] <= 0]
    target_2_hits = [t for t in closed_trades if "TARGET_2" in str(t.get("exit_reason", "")).upper()]
    target_1_hits = [t for t in closed_trades if "TARGET_1" in str(t.get("exit_reason", "")).upper()]
    target_hits = [t for t in closed_trades if "TARGET" in str(t.get("exit_reason", "")).upper()]
    stop_losses = [t for t in closed_trades if "STOP" in str(t.get("exit_reason", "")).upper()]
    time_expired = [t for t in closed_trades if "TIME" in str(t.get("exit_reason", "")).upper() or "EXPIRED" in str(t.get("exit_reason", "")).upper()]

    win_rate = round((len(wins) / len(closed_trades) * 100), 1) if closed_trades else 0.0
    loss_rate = round((len(losses) / len(closed_trades) * 100), 1) if closed_trades else 0.0
    gross_gains = sum([t["net_pnl"] for t in wins])
    gross_losses = abs(sum([t["net_pnl"] for t in losses]))
    profit_factor = round(gross_gains / gross_losses, 2) if gross_losses > 0 else (round(gross_gains, 2) if gross_gains > 0 else 1.0)

    # Capital Allocation & Portfolio Deployment Metrics
    total_active_invested = round(sum([(t["entry_price"] * t["quantity"]) for t in open_trades]), 2)
    total_active_current_value = round(sum([((t["current_price"] or t["entry_price"]) * t["quantity"]) for t in open_trades]), 2)
    total_active_allocated = round(sum([(t.get("allocated_capital") or ALLOCATION_PER_TRADE) for t in open_trades]), 2)
    active_return_pct = round((unrealized_net_pnl / total_active_invested * 100), 2) if total_active_invested > 0 else 0.0

    total_closed_invested = round(sum([(t["entry_price"] * t["quantity"]) for t in closed_trades]), 2)
    total_closed_returned = round(sum([(t["exit_price"] * t["quantity"]) for t in closed_trades]), 2)
    total_closed_allocated = round(len(closed_trades) * ALLOCATION_PER_TRADE, 2)

    total_cumulative_invested = round(total_active_invested + total_closed_invested, 2)
    total_cumulative_allocated = round(total_active_allocated + total_closed_allocated, 2)
    total_net_pnl_val = round(realized_net_pnl + unrealized_net_pnl, 2)
    total_return_pct = round((total_net_pnl_val / total_cumulative_invested * 100), 2) if total_cumulative_invested > 0 else 0.0

    # Breakdown by horizon (Exclusively Swing & Long-Term)
    by_horizon = {
        "intraday": {"total_trades": 0, "open_count": 0, "closed_count": 0, "win_rate_pct": 0.0, "realized_pnl": 0.0, "status": "DEPRECATED"}
    }
    for h in ["swing", "long_term"]:
        h_closed = [t for t in closed_trades if t["horizon"].lower() == h]
        h_open = [t for t in open_trades if t["horizon"].lower() == h]
        h_wins = [t for t in h_closed if t["net_pnl"] > 0]
        h_wr = round((len(h_wins) / len(h_closed) * 100), 1) if h_closed else 0.0
        h_pnl = round(sum([t["net_pnl"] for t in h_closed]), 2)
        by_horizon[h] = {
            "total_trades": len(h_closed) + len(h_open),
            "open_count": len(h_open),
            "closed_count": len(h_closed),
            "win_rate_pct": h_wr,
            "realized_pnl": h_pnl
        }

    return {
        "trial_progress": {
            "current_day": current_day,
            "total_days": total_days,
            "remaining_market_days": cal_info["remaining_market_days"],
            "pct_complete": cal_info["pct_complete"],
            "start_date": start_date,
            "target_completion_date": cal_info["target_completion_date"],
            "next_trading_session": cal_info["next_trading_session"],
            "is_today_trading_day": cal_info["is_today_trading_day"],
            "today_status_desc": cal_info["today_status_desc"],
            "total_off_days_skipped": cal_info["total_off_days_skipped"],
            "off_market_days_skipped": cal_info["off_market_days_skipped"],
            "status": state["status"] if state else "ACTIVE"
        },
        "kpis": {
            "total_paper_trades": len(all_trades),
            "open_trades_count": len(open_trades),
            "closed_trades_count": len(closed_trades),
            "target_hit_count": len(target_hits),
            "target_1_hit_count": len(target_1_hits),
            "target_2_hit_count": len(target_2_hits),
            "stop_loss_count": len(stop_losses),
            "time_expired_count": len(time_expired),
            "win_rate_pct": win_rate,
            "loss_rate_pct": loss_rate,
            "realized_net_pnl": round(realized_net_pnl, 2),
            "unrealized_net_pnl": round(unrealized_net_pnl, 2),
            "total_net_pnl": total_net_pnl_val,
            "profit_factor": profit_factor,
            "allocated_per_trade": ALLOCATION_PER_TRADE,
            "total_active_invested": total_active_invested,
            "total_active_current_value": total_active_current_value,
            "total_active_allocated": total_active_allocated,
            "active_return_pct": active_return_pct,
            "total_closed_invested": total_closed_invested,
            "total_closed_returned": total_closed_returned,
            "total_closed_allocated": total_closed_allocated,
            "total_cumulative_invested": total_cumulative_invested,
            "total_cumulative_allocated": total_cumulative_allocated,
            "total_return_pct": total_return_pct,
            "portfolio_bankroll": round(max(PORTFOLIO_BANKROLL_INR * 0.5, PORTFOLIO_BANKROLL_INR + realized_net_pnl), 2),
            "available_cash": round(max(0.0, max(PORTFOLIO_BANKROLL_INR * 0.5, PORTFOLIO_BANKROLL_INR + realized_net_pnl) - total_active_invested), 2),
            "utilization_pct": min(100.0, round((total_active_invested / max(max(PORTFOLIO_BANKROLL_INR * 0.5, PORTFOLIO_BANKROLL_INR + realized_net_pnl), 1.0)) * 100.0, 1)),
            "max_open_positions": MAX_OPEN_PAPER_TRADES
        },
        "by_horizon": by_horizon,
        "open_trades": open_trades,
        "closed_trades": closed_trades,
        "reconciliation": reconcile_meta,
        "momentum_decisions": momentum_decisions
    }


def format_30day_comprehensive_audit_report() -> str:
    """
    Compiles an institutional 30-day forward trial empirical audit report:
    - Target achieved count & %
    - Stop loss hit count & %
    - Running count & %
    - Empirical Win Rate % and Loss Rate %
    - Post-tax net returns under Finance Act 2024
    - Complete ledger of every stock recommended
    """
    summary = get_paper_trading_summary()
    prog = summary["trial_progress"]
    kpis = summary["kpis"]
    open_list = summary["open_trades"]
    closed_list = summary["closed_trades"]

    total = kpis["total_paper_trades"]
    win_pct = kpis["win_rate_pct"]
    loss_pct = kpis["loss_rate_pct"]

    msg = (
        f"🏛️ <b>30-DAY FORWARD PAPER-TRADING AUDIT REPORT</b>\n"
        f"<i>Evaluation Horizon: Market Day {prog['current_day']} of {prog['total_days']} ({prog['status']})</i>\n"
        f"• Capital Allocation: ₹10,000 per trade simulated across NSE\n\n"
        f"📊 <b>EMPIRICAL PERFORMANCE STATS:</b>\n"
        f"• <b>Total Recommended Stocks:</b> {total}\n"
        f"• <b>Active Running Stocks:</b> {kpis['open_trades_count']} positions (Awaiting Target / Stop Loss)\n"
        f"• <b>Target 2 Hit:</b> {kpis.get('target_2_hit_count', 0)} trades\n"
        f"• <b>Target 1 Hit:</b> {kpis.get('target_1_hit_count', 0)} trades\n"
        f"• <b>Stop Loss Hit:</b> {kpis['stop_loss_count']} trades\n"
        f"• <b>Time Expired:</b> {kpis.get('time_expired_count', 0)} trades\n"
        f"• <b>Win Rate:</b> <b>{win_pct}%</b> | <b>Loss Rate:</b> <b>{loss_pct}%</b>\n"
        f"• <b>Profit Factor:</b> <b>{kpis['profit_factor']}</b>\n\n"
        f"💼 <b>CAPITAL AT WORK & PORTFOLIO DEPLOYMENT:</b>\n"
        f"• <b>Active Invested (Running Stocks):</b> <b>₹{kpis['total_active_invested']:,.2f}</b> (Nominal: ₹{kpis['total_active_allocated']:,.2f} across {kpis['open_trades_count']} running stocks)\n"
        f"• <b>Current Market Value (Running):</b> <b>₹{kpis['total_active_current_value']:,.2f}</b>\n"
        f"• <b>Running MTM Profit:</b> <b>₹{kpis['unrealized_net_pnl']:+,.2f} ({kpis['active_return_pct']:+.2f}%)</b>\n"
        f"• <b>Capital Cycled (Closed Trades):</b> ₹{kpis['total_closed_invested']:,.2f} across {kpis['closed_trades_count']} trades\n"
        f"• <b>Total Capital Cycled (Cumulative):</b> ₹{kpis['total_cumulative_invested']:,.2f}\n\n"
        f"💰 <b>NET RETURNS (Post Finance Act 2024 & ₹14.75 DP Fees):</b>\n"
        f"• Realized Net PnL (Closed): <b>₹{kpis['realized_net_pnl']:+,.2f}</b>\n"
        f"• Unrealized MTM (Running): <b>₹{kpis['unrealized_net_pnl']:+,.2f}</b>\n"
        f"• <b>Total Net Profit Till Now:</b> <b>₹{kpis['total_net_pnl']:+,.2f} ({kpis['total_return_pct']:+.2f}% on deployed capital)</b>\n\n"
        f"📋 <b>ALL RECOMMENDED STOCKS STATUS:</b>\n"
    )

    if open_list:
        msg += "<b>📈 Running Positions:</b>\n"
        for t in open_list:
            cmp_p = t["current_price"] or t["entry_price"]
            pnl_pct = round(((cmp_p - t["entry_price"]) / t["entry_price"]) * 100, 2)
            pnl_inr = round((cmp_p - t["entry_price"]) * t["quantity"], 2)
            sl_str = f"₹{t['stop_loss']:,.2f}" if t.get('stop_loss') is not None else "Trailing Breakeven"
            t1_str = f"₹{t['target_1']:,.2f}" if t.get('target_1') is not None else "Trailing"
            stage_str = t.get('trigger_stage', 'ACTIVE')
            msg += (
                f"• <b>{t['symbol']}</b> ({t['horizon'].upper()}): Entry ₹{t['entry_price']:,.2f} ➔ CMP ₹{cmp_p:,.2f} "
                f"(<b>{pnl_pct:+.2f}%</b> / ₹{pnl_inr:+,.2f}) | SL {sl_str} | T1 {t1_str} [{stage_str}]\n"
            )

    if closed_list:
        msg += "\n<b>🏁 Closed Positions:</b>\n"
        for t in closed_list:
            icon = "🎯" if "TARGET" in str(t.get("exit_reason")) else ("🛑" if "STOP" in str(t.get("exit_reason")) else "⏰")
            msg += (
                f"• {icon} <b>{t['symbol']}</b> ({t['horizon'].upper()}): Entry ₹{t['entry_price']:,.2f} ➔ Exit ₹{t['exit_price']:,.2f} "
                f"(<b>{t['pnl_percent']:+.2f}%</b> / Net ₹{t['net_pnl']:+,.2f}) [{t['exit_reason']}]\n"
            )

    msg += (
        f"\n━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 <a href='https://hardik-quant-terminal.embarko.app/paper_trades'>Open Paper Dashboard</a>\n"
        f"— All trades auto-logged with zero human bias. Strict audit trail."
    )
    return msg


# Backward compatibility alias
format_15day_comprehensive_audit_report = format_30day_comprehensive_audit_report


def format_daily_paper_telegram_report() -> str:
    """Formats an executive end-of-day Telegram dispatch for the 30-day paper trial."""
    summary = get_paper_trading_summary()
    prog = summary["trial_progress"]
    kpis = summary["kpis"]
    open_list = summary["open_trades"]
    closed_list = summary["closed_trades"]

    day_curr = prog["current_day"]
    day_tot = prog["total_days"]

    msg = f"📋 <b>DAY {day_curr} OF {day_tot}: FORWARD PAPER-TRADE AUDIT</b>\n"
    msg += f"<i>Simulated Capital: ₹10,000 per trade · Real Live NSE Market Quotes</i>\n\n"

    msg += f"📊 <b>Summary KPIs & Capital at Work:</b>\n"
    msg += f"• <b>Active Invested (Running Stocks):</b> ₹{kpis['total_active_invested']:,.2f} ({kpis['open_trades_count']} running)\n"
    msg += f"• <b>Current Market Value (Running):</b> ₹{kpis['total_active_current_value']:,.2f}\n"
    msg += f"• <b>Unrealized MTM Profit:</b> <b>₹{kpis['unrealized_net_pnl']:+,.2f} ({kpis['active_return_pct']:+.2f}%)</b>\n"
    msg += f"• <b>Realized Net PnL:</b> <b>₹{kpis['realized_net_pnl']:+,.2f}</b> ({kpis['closed_trades_count']} closed)\n"
    msg += f"• <b>Total Net Profit Till Now:</b> <b>₹{kpis['total_net_pnl']:+,.2f}</b>\n"
    msg += f"• <b>Win Rate:</b> <b>{kpis['win_rate_pct']}%</b> (Profit Factor: {kpis['profit_factor']})\n"
    msg += f"• <b>Target Hits:</b> {kpis.get('target_hit_count', 0)} (T1: {kpis.get('target_1_hit_count', 0)} · T2: {kpis.get('target_2_hit_count', 0)})\n"
    msg += f"• <b>Stop Loss Hits:</b> {kpis.get('stop_loss_count', 0)} | <b>Time Expired:</b> {kpis.get('time_expired_count', 0)}\n\n"

    msg += f"📈 <b>Performance by Horizon:</b>\n"
    for h, data in summary["by_horizon"].items():
        name = "⚡ Intraday" if h == "intraday" else ("🌊 Swing" if h == "swing" else "💎 Long-Term")
        msg += f"• {name}: {data['closed_count']} closed | WR: {data['win_rate_pct']}% | Net: ₹{data['realized_pnl']:+,.2f}\n"

    if open_list:
        msg += f"\n📈 <b>Active Open Paper Trades ({len(open_list)}):</b>\n"
        for t in open_list[:5]:
            cmp_val = t["current_price"] or t["entry_price"]
            pnl_inr = round((cmp_val - t["entry_price"]) * t["quantity"], 2)
            pnl_pct = round(((cmp_val - t["entry_price"]) / t["entry_price"]) * 100, 2)
            stage_txt = t.get("trigger_stage", "ACTIVE")
            msg += (
                f"• <b>{t['symbol']}</b> ({t['horizon'].upper()}): "
                f"{t['quantity']} shs @ ₹{t['entry_price']:.2f} ➔ CMP ₹{cmp_val:.2f} | "
                f"PnL: <b>₹{pnl_inr:+,.2f} ({pnl_pct:+.2f}%)</b> [{stage_txt}]\n"
            )

    msg += (
        f"\n━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ <i>Taxes & ₹14.75 DP fee auto-deducted. No real money at risk.</i>\n"
        f"🔗 <a href='https://hardik-quant-terminal.embarko.app/paper_trades'>Open Paper Dashboard</a>"
    )
    return msg


def render_paper_trading_html(summary: Dict[str, Any]) -> str:
    """Renders a responsive, modern HTML5 terminal view for the 30-day paper trading trial."""
    from market_calendar import calculate_trial_market_days

    prog = summary["trial_progress"]
    kpis = summary["kpis"]
    by_h = summary["by_horizon"]
    open_trades = summary["open_trades"]
    closed_trades = summary["closed_trades"]
    recon = summary.get("reconciliation") or {}
    recon_summary = recon.get("summary") or {}
    momentum_decisions = summary.get("momentum_decisions") or []

    curr_day = prog["current_day"]
    tot_days = prog["total_days"]
    pct_comp = prog["pct_complete"]
    now_ist = get_ist_now()

    last_rec_display = recon_summary.get("reconciled_at_ist") or (recon.get("last_reconciled_at", "")[:19].replace("T", " ") if recon.get("last_reconciled_at") else "Pending Live Sync")
    missed_replayed = recon_summary.get("missed_days_replayed") or []
    sync_detail_txt = f"Day High/Low OHLC Verified · {recon_summary.get('checked_symbols', len(open_trades))} stocks"
    if missed_replayed:
        sync_detail_txt += f" · Caught up {len(missed_replayed)} missed day(s)"

    if prog.get("is_today_trading_day"):
        market_status_badge = '<span class="px-2.5 py-0.5 rounded-full bg-emerald-500/20 text-emerald-400 border border-emerald-500/30 text-xs font-mono font-bold">🟢 Active Trading Session</span>'
    else:
        status_desc = prog.get('today_status_desc', 'Market Closed')
        next_sess = prog.get('next_trading_session', 'Monday')
        market_status_badge = f'<span class="px-2.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/30 text-xs font-mono font-bold">⏸️ Market Off Today ({status_desc}) · Trial Paused · Next: {next_sess}</span>'

    pnl_class = "text-emerald-400" if kpis["total_net_pnl"] >= 0 else "text-rose-400"
    realized_class = "text-emerald-400" if kpis["realized_net_pnl"] >= 0 else "text-rose-400"
    unrealized_class = "text-emerald-400" if kpis["unrealized_net_pnl"] >= 0 else "text-rose-400"

    total_open_qty = sum(t["quantity"] for t in open_trades) if open_trades else 0
    total_closed_gross = sum(t.get("gross_pnl", 0) for t in closed_trades) if closed_trades else 0.0
    total_closed_tax = sum(t.get("statutory_tax", 0) for t in closed_trades) if closed_trades else 0.0
    total_closed_dp = sum(t.get("dp_charge", 0) for t in closed_trades) if closed_trades else 0.0

    # Dynamic Milestone & Risk Shield items from actual DB positions
    t1_protected = [t for t in open_trades if t.get("trigger_stage") == "TARGET_1_HIT"]
    rolled_active = [t for t in open_trades if int(t.get("rollover_count") or 0) > 0 or t.get("trigger_stage") in ("MOMENTUM_ROLLOVER", "RE_ADDED_MOMENTUM")]
    near_sl_count = sum(1 for t in open_trades if t.get("stop_loss") and (t.get("current_price") or t["entry_price"]) <= t["stop_loss"] * 1.01)

    if t1_protected:
        t1_summary_chips = " · ".join([
            f"#{t['id']} {t['symbol']} (+{((t.get('current_price') or t['entry_price']) - t['entry_price']) / t['entry_price'] * 100:.1f}%)"
            for t in t1_protected[:3]
        ])
        shield_headline = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-cyan-500/20 text-cyan-300 border border-cyan-500/30">{len(t1_protected)} T1 Breakeven Shield(s)</span> <span class="text-xs text-white font-mono font-bold truncate">{t1_summary_chips}</span>'
        shield_sub = "Trailing Stop elevated to Entry / T1 · <strong>Zero Downside Risk on Protected Winners</strong>"
    else:
        shield_headline = '<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">Active SL Guard</span> <span class="text-xs text-slate-300 font-mono">All positions monitored against Day Low/High</span>'
        shield_sub = f"{len(rolled_active)} Momentum Rollover active · Full risk caps enforced"

    # Sector Exposure & Capital Utilization Calculations
    SECTOR_LOOKUP = {
        "MCX": "Financials & Exchanges", "ICICIBANK": "Banking & Finance", "CDSL": "Capital Markets",
        "MOTILALOFS": "Brokerage & AMC", "SBIN": "PSU Banking", "BAJFINANCE": "Consumer NBFC",
        "ANGELONE": "Fintech & Brokerage", "RELIANCE": "Energy & Conglomerate", "WAAREEENER": "Renewables & Solar",
        "RADICO": "Consumer & FMCG", "TRENT": "Retail & Apparel", "DIXON": "Electronics & EMS",
        "BEL": "Defense & Electronics", "BHARTIARTL": "Telecom Services", "HAL": "Aerospace & Defense"
    }
    sector_invested = {}
    open_sym_horizons = set((t["symbol"], t["horizon"]) for t in open_trades)
    for t in open_trades:
        sym = t["symbol"].replace(".NS", "").replace(".BO", "")
        sec = SECTOR_LOOKUP.get(sym, "Diversified Equity")
        inv = (t.get("current_price") or t["entry_price"]) * t["quantity"]
        sector_invested[sec] = sector_invested.get(sec, 0.0) + inv

    total_active_val = kpis.get("total_active_current_value", 0.0) or 1.0
    simulated_bankroll = kpis.get("portfolio_bankroll", PORTFOLIO_BANKROLL_INR)
    active_inv = kpis.get("total_active_invested", 0.0)
    utilization_pct = kpis.get("utilization_pct", min(100.0, round((active_inv / max(simulated_bankroll, 1.0)) * 100.0, 1)))
    cash_buffer = kpis.get("available_cash", max(0.0, simulated_bankroll - active_inv))

    sector_chips = ""
    for sec, val in sorted(sector_invested.items(), key=lambda x: x[1], reverse=True):
        sec_pct = round((val / total_active_val) * 100.0, 1)
        sector_chips += f"""
        <div class="flex items-center justify-between text-xs font-mono p-1.5 rounded bg-slate-800/80 border border-slate-700/50">
            <span class="text-slate-300 font-medium truncate">{sec}</span>
            <span class="text-cyan-300 font-bold ml-2">₹{val:,.0f} <span class="text-slate-400 font-normal">({sec_pct}%)</span></span>
        </div>
        """

    open_rows = ""
    if not open_trades:
        open_rows = "<tr><td colspan='14' class='py-8 text-center text-slate-500'>No active open paper trades right now. New signals will auto-populate during market hours.</td></tr>"
    else:
        for t in open_trades:
            cmp_val = t["current_price"] or t["entry_price"]
            diff = cmp_val - t["entry_price"]
            pnl_inr = round(diff * t["quantity"], 2)
            pnl_pct = round((diff / t["entry_price"]) * 100, 2)
            color = "text-emerald-400" if pnl_inr >= 0 else "text-rose-400"
            badge = "bg-amber-500/20 text-amber-300" if t["horizon"] == "intraday" else ("bg-blue-500/20 text-blue-300" if t["horizon"] == "swing" else "bg-purple-500/20 text-purple-300")

            notes_str = str(t.get("notes") or "")
            trade_ts = str(t.get("timestamp") or "")[:10]
            cal_t = calculate_trial_market_days(trade_ts, 60, as_of_date=now_ist.date())
            elapsed_t = len(cal_t.get("trading_days_elapsed", [])) or 1

            invested_inr = round(t["entry_price"] * t["quantity"], 2)
            current_inr = round(cmp_val * t["quantity"], 2)

            max_t = _resolve_max_hold_days(t["horizon"], notes_str, t.get("expiry_days"))
            roll_cnt = int(t.get("rollover_count") or 0)
            mom_sc = t.get("momentum_score")
            if t["horizon"] == "intraday":
                hold_pill = "Intraday (15:15)"
            elif t["horizon"] == "long_term":
                hold_pill = "6–12 Months"
            else:
                hold_pill = f"{max_t} Days" + (f" (+{roll_cnt}x Rolled)" if roll_cnt > 0 else "")

            # Day High/Low subtext
            d_hi = t.get("day_high")
            d_lo = t.get("day_low")
            day_range_html = ""
            if d_hi and d_lo:
                day_range_html = f'<div class="text-[10px] text-slate-500 font-mono">H ₹{float(d_hi):,.1f} · L ₹{float(d_lo):,.1f}</div>'

            # Stage / Trigger Status Column
            stage_val = t.get("trigger_stage")
            days_badge = f"Day {elapsed_t}/{max_t}"
            if stage_val == "TARGET_1_HIT" or (t.get("target_1") and cmp_val >= t["target_1"]):
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-cyan-500/20 text-cyan-300 border border-cyan-500/30">🎯 T1 Hit · Trailing BE ({days_badge})</span>'
            elif stage_val == "RE_ADDED_MOMENTUM":
                sc_tag = f" {mom_sc:.0f}/100" if mom_sc else ""
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30">🤖 Re-Added Momentum{sc_tag} ({days_badge})</span>'
            elif stage_val == "MOMENTUM_ROLLOVER" or roll_cnt > 0:
                sc_tag = f" {mom_sc:.0f}/100" if mom_sc else ""
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">🔄 Momentum Rollover{sc_tag} ({days_badge})</span>'
            elif t.get("stop_loss") and cmp_val <= t["stop_loss"] * 1.01:
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-rose-500/20 text-rose-300 border border-rose-500/30 animate-pulse">⚠️ Near SL ({days_badge})</span>'
            elif pnl_inr > 0:
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">🟢 In Profit ({days_badge})</span>'
            else:
                stage_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono font-bold bg-slate-800 text-slate-300 border border-slate-700">🔵 Active ({days_badge})</span>'

            open_rows += f"""
            <tr class="border-b border-slate-800/80 hover:bg-slate-800/40 transition">
                <td class="py-3 px-4 font-mono font-bold text-white flex items-center gap-2">
                    <span>{t['symbol']}</span>
                    <a href="https://tv.dhan.co/?symbol=NSE%3A{t['symbol']}" target="_blank" class="text-xs bg-slate-800 text-cyan-400 px-1.5 py-0.5 rounded hover:bg-cyan-500 hover:text-black transition">Dhan ↗</a>
                </td>
                <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs uppercase font-semibold {badge}">{t['horizon']}</span></td>
                <td class="py-3 px-4 text-xs text-slate-400">{t['strategy_name']}</td>
                <td class="py-3 px-4 font-mono">₹{t['entry_price']:,.2f}</td>
                <td class="py-3 px-4 font-mono text-cyan-300 font-bold">₹{cmp_val:,.2f}{day_range_html}</td>
                <td class="py-3 px-4 font-mono text-slate-300">{t['quantity']} shs</td>
                <td class="py-3 px-4 font-mono font-semibold text-slate-200">₹{invested_inr:,.2f}</td>
                <td class="py-3 px-4 font-mono font-bold text-cyan-300">₹{current_inr:,.2f}</td>
                <td class="py-3 px-4 font-mono text-rose-400 text-xs">₹{t['stop_loss']:,.2f}</td>
                <td class="py-3 px-4 font-mono text-emerald-400 text-xs">₹{t['target_1']:,.2f}</td>
                <td class="py-3 px-4 font-mono text-cyan-400 text-xs font-semibold">{hold_pill} (Day {elapsed_t})</td>
                <td class="py-3 px-4">{stage_badge}</td>
                <td class="py-3 px-4 font-mono font-bold {color}">₹{pnl_inr:+,.2f} ({pnl_pct:+.2f}%)</td>
                <td class="py-3 px-4">
                    <button onclick="freeTradeCapital({t['id']}, '{t['symbol']}')" class="px-2 py-1 rounded bg-rose-500/20 hover:bg-rose-500/40 text-rose-300 border border-rose-500/30 text-[11px] font-mono transition">
                        Free Cash
                    </button>
                </td>
            </tr>
            """

    closed_rows = ""
    if not closed_trades:
        closed_rows = "<tr><td colspan='12' class='py-8 text-center text-slate-500'>No closed paper trades yet. Trades close automatically when target or stop-loss is hit.</td></tr>"
    else:
        for t in closed_trades:
            color = "text-emerald-400" if t["net_pnl"] >= 0 else "text-rose-400"
            badge = "bg-amber-500/20 text-amber-300" if t["horizon"] == "intraday" else ("bg-blue-500/20 text-blue-300" if t["horizon"] == "swing" else "bg-purple-500/20 text-purple-300")
            r_up = str(t.get("exit_reason", "")).upper()
            invested_c = round(t["entry_price"] * t["quantity"], 2)
            returned_c = round(t["exit_price"] * t["quantity"], 2)

            if "TARGET_2" in r_up:
                exit_badge = '<span class="px-2.5 py-1 rounded text-xs font-mono font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">🎯 TARGET 2 HIT</span>'
            elif "TARGET_1" in r_up:
                exit_badge = '<span class="px-2.5 py-1 rounded text-xs font-mono font-bold bg-cyan-500/20 text-cyan-300 border border-cyan-500/30">🎯 TARGET 1 HIT</span>'
            elif "STOP" in r_up:
                exit_badge = '<span class="px-2.5 py-1 rounded text-xs font-mono font-bold bg-rose-500/20 text-rose-400 border border-rose-500/30">🛑 STOP LOSS HIT</span>'
            elif "TIME" in r_up or "EXPIRED" in r_up:
                can_readd = (t["symbol"], t["horizon"]) not in open_sym_horizons
                readd_btn = (
                    f' <button onclick="reactivateTrade({t["id"]})" class="ml-1.5 px-2 py-0.5 rounded bg-purple-600/80 hover:bg-purple-500 text-white text-[10px] font-bold transition">🤖 Re-Add</button>'
                    if can_readd else ' <span class="ml-1 text-[10px] text-emerald-400">Active</span>'
                )
                exit_badge = f'<span class="px-2.5 py-1 rounded text-xs font-mono font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">⏰ TIME EXPIRED</span>{readd_btn}'
            elif "INTRADAY" in r_up:
                exit_badge = '<span class="px-2.5 py-1 rounded text-xs font-mono font-bold bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">⚡ INTRADAY EOD</span>'
            else:
                exit_badge = f'<span class="px-2 py-0.5 rounded text-xs font-mono bg-slate-800 text-slate-300">{t.get("exit_reason", "-")}</span>'

            closed_rows += f"""
            <tr class="border-b border-slate-800/80 hover:bg-slate-800/40 transition text-xs">
                <td class="py-2.5 px-4 font-mono font-bold text-white">{t['symbol']}</td>
                <td class="py-2.5 px-4"><span class="px-2 py-0.5 rounded text-[10px] uppercase font-semibold {badge}">{t['horizon']}</span></td>
                <td class="py-2.5 px-4 font-mono">₹{t['entry_price']:,.2f}</td>
                <td class="py-2.5 px-4 font-mono text-cyan-300">₹{t['exit_price']:,.2f}</td>
                <td class="py-2.5 px-4 font-mono text-slate-300">₹{invested_c:,.2f}</td>
                <td class="py-2.5 px-4 font-mono text-cyan-300 font-semibold">₹{returned_c:,.2f}</td>
                <td class="py-2.5 px-4">{exit_badge}</td>
                <td class="py-2.5 px-4 font-mono text-slate-300">₹{t['gross_pnl']:+,.2f}</td>
                <td class="py-2.5 px-4 font-mono text-amber-400">-₹{t['statutory_tax']:,.2f}</td>
                <td class="py-2.5 px-4 font-mono text-slate-400">-₹{t['dp_charge']:,.2f}</td>
                <td class="py-2.5 px-4 font-mono font-bold {color}">₹{t['net_pnl']:+,.2f}</td>
                <td class="py-2.5 px-4 font-mono font-bold {color}">{t['pnl_percent']:+.2f}%</td>
            </tr>
            """

    # Build AI Momentum Decisions Log rows
    mom_rows_html = ""
    if not momentum_decisions:
        mom_rows_html = "<div class='text-xs font-mono text-slate-500 py-2'>No swing trades have reached time-expiry yet. Whenever a swing horizon ends without hitting target/SL, the AI Momentum Judge logs its Rollover vs. Expiry decision here.</div>"
    else:
        for md in momentum_decisions:
            dec = md.get("decision", "LET_EXPIRE")
            dec_badge = (
                '<span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30">🤖 RE-ACTIVATED / EXTENDED</span>'
                if dec == "RE_ACTIVATE"
                else '<span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-slate-800 text-slate-400 border border-slate-700">⏰ LET EXPIRE</span>'
            )
            mom_rows_html += f"""
            <div class="flex flex-wrap items-center justify-between gap-2 text-xs font-mono py-2 border-b border-slate-800/70 last:border-0">
                <div class="flex items-center gap-2">
                    <span class="text-white font-bold">{md['symbol']}</span>
                    {dec_badge}
                    <span class="text-cyan-300 font-bold">Score: {float(md.get('momentum_score') or 0):.0f}/100</span>
                </div>
                <div class="text-slate-400 text-[11px] truncate max-w-xl">{md.get('rationale', '')}</div>
                <div class="text-slate-500 text-[10px]">{str(md.get('created_at', ''))[:16].replace('T', ' ')}</div>
            </div>
            """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>30-Day Forward Paper-Trading Trial | Hardik Quant Terminal</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>
        body {{ font-family: 'Inter', sans-serif; background-color: #0b0f17; }}
        .font-mono {{ font-family: 'JetBrains Mono', monospace; }}
    </style>
</head>
<body class="text-slate-200 min-h-screen p-4 md:p-8">
    <div class="max-w-7xl mx-auto space-y-6">

        <!-- Top Header Navigation -->
        <header class="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-slate-800 pb-5">
            <div>
                <div class="flex flex-wrap items-center gap-2">
                    <span class="px-2.5 py-1 rounded bg-gradient-to-r from-emerald-500/20 to-cyan-500/20 border border-emerald-500/30 text-emerald-400 text-xs font-mono font-bold tracking-wider uppercase">Institutional Paper Engine</span>
                    <span class="text-slate-500 text-xs font-mono">₹10,000 Allocation per Trade</span>
                    <span class="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-cyan-300 text-[11px] font-mono">⏱️ Last Synced: {last_rec_display}</span>
                </div>
                <h1 class="text-2xl md:text-3xl font-extrabold text-white mt-1">30-Day Forward Market Paper Trial</h1>
                <p class="text-slate-400 text-xs md:text-sm mt-0.5">{sync_detail_txt} · Autonomous Evening OHLC Catch-Up &amp; Swing Momentum Rollover Active</p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
                <a href="/" class="px-3.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-medium transition flex items-center gap-1.5">
                    ← Main Terminal
                </a>
                <button id="btn-prune-stagnant" onclick="pruneStagnantCapital()" class="px-3.5 py-1.5 rounded-lg bg-amber-600/80 hover:bg-amber-500 text-white text-xs font-semibold shadow-lg shadow-amber-900/30 transition flex items-center gap-1.5">
                    ♻️ Free Stagnant Cash
                </button>
                <button id="btn-scan-expired" onclick="scanExpiredMomentum()" class="px-3.5 py-1.5 rounded-lg bg-purple-600/80 hover:bg-purple-500 text-white text-xs font-semibold shadow-lg shadow-purple-900/30 transition flex items-center gap-1.5">
                    🤖 Scan Expired Momentum
                </button>
                <button id="btn-sync-live" onclick="syncLiveDayCheck()" class="px-3.5 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-semibold shadow-lg shadow-cyan-900/30 transition flex items-center gap-1.5">
                    🔄 Sync Live Day Check
                </button>
            </div>
        </header>

        <!-- Toast Status Banner -->
        <div id="sync-toast" class="hidden rounded-xl border border-cyan-500/40 bg-cyan-950/40 p-3 text-xs font-mono text-cyan-200"></div>

        <!-- 30-Day Progress Bar Banner -->
        <div class="bg-gradient-to-r from-slate-900 via-slate-900/90 to-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl">
            <div class="flex flex-col md:flex-row justify-between items-start md:items-center gap-2 mb-3">
                <div>
                    <div class="flex items-center gap-2">
                        <span class="text-xs font-mono font-bold text-cyan-400 uppercase tracking-wider">Trading Session Timeline</span>
                        {market_status_badge}
                    </div>
                    <h3 class="text-lg font-bold text-white mt-1">Trading Day {curr_day} of {tot_days} <span class="text-xs font-normal text-slate-400 font-mono">({tot_days - curr_day} trading sessions remaining)</span></h3>
                </div>
                <div class="text-right">
                    <div class="text-xs text-slate-400 font-mono">Started: <strong class="text-slate-200">{prog['start_date']}</strong> | Target End: <strong class="text-cyan-300">{prog.get('target_completion_date', 'Day 30')}</strong></div>
                    <div class="text-[11px] text-slate-500 font-mono mt-0.5">Next Session: <strong class="text-emerald-400">{prog.get('next_trading_session', 'Monday')}</strong> ({prog.get('total_off_days_skipped', 0)} off-market days excluded)</div>
                </div>
            </div>
            <div class="w-full bg-slate-800 rounded-full h-3 overflow-hidden border border-slate-700/50">
                <div class="bg-gradient-to-r from-cyan-500 to-emerald-400 h-3 rounded-full transition-all duration-500" style="width: {pct_comp}%"></div>
            </div>
            <div class="flex justify-between text-[11px] text-slate-500 font-mono mt-1.5">
                <span>Day 1 ({prog['start_date']})</span>
                <span>Day 10 (Stage 1 Audit)</span>
                <span>Day 20 (Stage 2 Audit)</span>
                <span>Day 30 (Final: {prog.get('target_completion_date', 'Day 30')})</span>
            </div>
            <div class="mt-3 pt-2.5 border-t border-slate-800/80 flex flex-wrap items-center justify-between text-[11px] text-slate-400 font-mono gap-2">
                <span class="flex items-center gap-1.5">
                    <span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                    <span><strong>Evening Auto-Catchup Enabled:</strong> Opening dashboard anytime checks full intraday High/Low/Close &amp; AI Momentum Rollovers automatically.</span>
                </span>
                <span class="text-slate-500">Angel One SmartAPI + yfinance Dual Feed</span>
            </div>
        </div>

        <!-- Capital Utilization Cockpit & Sector Heatmap Strip -->
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-3 md:gap-4">
            <!-- Utilization Gauge -->
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4 shadow-xl">
                <div class="flex justify-between items-center mb-2">
                    <span class="text-xs font-mono font-bold text-cyan-400 uppercase tracking-wider">⚡ Capital Utilization</span>
                    <span class="text-xs font-mono text-emerald-400 font-bold">{utilization_pct}% Deployed</span>
                </div>
                <div class="w-full bg-slate-800 rounded-full h-3 overflow-hidden border border-slate-700">
                    <div class="bg-gradient-to-r from-cyan-500 via-emerald-400 to-amber-400 h-3 rounded-full transition-all duration-500" style="width: {utilization_pct}%"></div>
                </div>
                <div class="flex justify-between text-[11px] font-mono text-slate-300 mt-2">
                    <span>Active Capital: <strong class="text-white font-bold">₹{active_inv:,.2f}</strong></span>
                    <span>Free Buffer: <strong class="text-emerald-400 font-bold">₹{cash_buffer:,.2f}</strong></span>
                </div>
                <div class="text-[10px] text-slate-500 font-mono mt-1">Dynamic bankroll ₹{simulated_bankroll:,.0f} · Max {MAX_OPEN_PAPER_TRADES} slots · Recycled ₹{kpis['total_closed_returned']:,.0f}</div>
            </div>

            <!-- Milestone & Risk Shield -->
            <div class="bg-slate-900/90 border border-emerald-500/30 bg-emerald-950/10 rounded-xl p-4 shadow-xl">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-xs font-mono font-bold text-emerald-400 uppercase tracking-wider">🎯 Milestone &amp; Risk Shield</span>
                    <span class="text-[11px] font-mono text-emerald-300 font-bold">{len(t1_protected)} Risk-Free · {len(rolled_active)} Rolled</span>
                </div>
                <div class="mt-1 flex items-center gap-2 overflow-hidden">
                    {shield_headline}
                </div>
                <div class="text-[11px] text-slate-300 font-mono mt-1">
                    {shield_sub}
                </div>
                <div class="mt-2 text-[11px] text-emerald-400 font-mono flex items-center gap-1.5">
                    <span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                    <span>{near_sl_count} Near SL Alerts · Day High/Low Intraday Reconciliation Active</span>
                </div>
            </div>

            <!-- Sector Exposure Heatmap Matrix -->
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4 shadow-xl">
                <div class="flex justify-between items-center mb-2">
                    <span class="text-xs font-mono font-bold text-cyan-400 uppercase tracking-wider">🌐 Sector Exposure Matrix</span>
                    <span class="text-xs font-mono text-slate-400">{len(sector_invested)} Sectors Diversified</span>
                </div>
                <div class="grid grid-cols-2 gap-1.5 max-h-24 overflow-y-auto pr-1">
                    {sector_chips}
                </div>
            </div>
        </div>

        <!-- Metric KPI Cards (Capital Investment & Net PnL Overview) -->
        <div class="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3 md:gap-4">
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4">
                <span class="text-[11px] font-mono text-slate-400 uppercase tracking-wider">Active Capital Invested</span>
                <div class="text-xl md:text-2xl font-bold font-mono text-white mt-1">₹{kpis['total_active_invested']:,.2f}</div>
                <span class="text-[10px] text-slate-500">{kpis['open_trades_count']} running stocks (₹10k each)</span>
            </div>
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4">
                <span class="text-[11px] font-mono text-slate-400 uppercase tracking-wider">Current Market Value</span>
                <div class="text-xl md:text-2xl font-bold font-mono text-cyan-300 mt-1">₹{kpis['total_active_current_value']:,.2f}</div>
                <span class="text-[10px] {unrealized_class}">MTM Gain: ₹{kpis['unrealized_net_pnl']:+,.2f} ({kpis['active_return_pct']:+.2f}%)</span>
            </div>
            <div class="bg-slate-900/90 border border-emerald-500/30 bg-emerald-950/10 rounded-xl p-4">
                <span class="text-[11px] font-mono text-emerald-400 uppercase tracking-wider font-semibold">Total Net PnL (Till Now)</span>
                <div class="text-xl md:text-2xl font-extrabold font-mono {pnl_class} mt-1">₹{kpis['total_net_pnl']:+,.2f}</div>
                <span class="text-[10px] text-slate-400">Realized + Unrealized Net</span>
            </div>
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4">
                <span class="text-[11px] font-mono text-slate-400 uppercase tracking-wider">Realized Net PnL</span>
                <div class="text-xl md:text-2xl font-bold font-mono {realized_class} mt-1">₹{kpis['realized_net_pnl']:+,.2f}</div>
                <span class="text-[10px] text-slate-500">{kpis['closed_trades_count']} closed · Deployed ₹{kpis['total_closed_invested']:,.2f}</span>
            </div>
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4">
                <span class="text-[11px] font-mono text-slate-400 uppercase tracking-wider">Win Rate %</span>
                <div class="text-xl md:text-2xl font-bold font-mono text-cyan-400 mt-1">{kpis['win_rate_pct']}%</div>
                <span class="text-[10px] text-slate-500">Profit Factor: {kpis['profit_factor']}</span>
            </div>
            <div class="bg-slate-900/90 border border-slate-800 rounded-xl p-4">
                <span class="text-[11px] font-mono text-slate-400 uppercase tracking-wider">Total Capital Cycled</span>
                <div class="text-xl md:text-2xl font-bold font-mono text-slate-200 mt-1">₹{kpis['total_cumulative_invested']:,.2f}</div>
                <span class="text-[10px] text-slate-500">{kpis['total_paper_trades']} total signals ({kpis['total_return_pct']:+.2f}% net)</span>
            </div>
        </div>

        <!-- Trigger Outcome Breakdown Strip -->
        <div class="grid grid-cols-2 md:grid-cols-4 gap-3 md:gap-4">
            <div class="bg-slate-900/70 border border-emerald-500/20 rounded-xl p-3 flex items-center justify-between">
                <div>
                    <span class="text-[11px] font-mono text-slate-400 uppercase">🎯 Target 2 Hits</span>
                    <div class="text-lg font-bold font-mono text-emerald-400 mt-0.5">{kpis.get('target_2_hit_count', 0)} trades</div>
                </div>
                <span class="text-xs bg-emerald-500/10 text-emerald-400 px-2 py-1 rounded font-mono font-bold">1:3.1 R:R</span>
            </div>
            <div class="bg-slate-900/70 border border-cyan-500/20 rounded-xl p-3 flex items-center justify-between">
                <div>
                    <span class="text-[11px] font-mono text-slate-400 uppercase">🎯 Target 1 Hits</span>
                    <div class="text-lg font-bold font-mono text-cyan-300 mt-0.5">{kpis.get('target_1_hit_count', 0)} trades</div>
                </div>
                <span class="text-xs bg-cyan-500/10 text-cyan-300 px-2 py-1 rounded font-mono font-bold">1:2.0 R:R</span>
            </div>
            <div class="bg-slate-900/70 border border-rose-500/20 rounded-xl p-3 flex items-center justify-between">
                <div>
                    <span class="text-[11px] font-mono text-slate-400 uppercase">🛑 Stop Loss Hits</span>
                    <div class="text-lg font-bold font-mono text-rose-400 mt-0.5">{kpis.get('stop_loss_count', 0)} trades</div>
                </div>
                <span class="text-xs bg-rose-500/10 text-rose-400 px-2 py-1 rounded font-mono font-bold">1.0% Risk Cap</span>
            </div>
            <div class="bg-slate-900/70 border border-amber-500/20 rounded-xl p-3 flex items-center justify-between">
                <div>
                    <span class="text-[11px] font-mono text-slate-400 uppercase">⏰ Time Expired</span>
                    <div class="text-lg font-bold font-mono text-amber-300 mt-0.5">{kpis.get('time_expired_count', 0)} trades</div>
                </div>
                <span class="text-xs bg-amber-500/10 text-amber-300 px-2 py-1 rounded font-mono font-bold">Time Stop</span>
            </div>
        </div>

        <!-- Horizon Breakdown Cards (Dual-Horizon: 100% Swing & Long-Term Focused) -->
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="bg-slate-900/80 border border-slate-800/80 rounded-xl p-4">
                <div class="flex items-center justify-between">
                    <span class="text-xs font-bold text-blue-400 uppercase">🌊 Swing Horizon (2–30 Days)</span>
                    <span class="text-[11px] font-mono text-slate-400">{by_h['swing']['total_trades']} trades</span>
                </div>
                <div class="flex justify-between items-baseline mt-2">
                    <div class="text-sm font-mono text-slate-300">Win Rate: <strong class="text-white">{by_h['swing']['win_rate_pct']}%</strong></div>
                    <div class="text-sm font-mono font-bold {'text-emerald-400' if by_h['swing']['realized_pnl'] >= 0 else 'text-rose-400'}">₹{by_h['swing']['realized_pnl']:+,.2f}</div>
                </div>
                <p class="text-[11px] text-slate-500 mt-1">Minervini VCP / Darvas Box / Stage 2 · 20% STCG + ₹14.75 DP fee</p>
            </div>
            <div class="bg-slate-900/80 border border-slate-800/80 rounded-xl p-4">
                <div class="flex items-center justify-between">
                    <span class="text-xs font-bold text-purple-400 uppercase">💎 Long-Term Horizon (6–24 Months)</span>
                    <span class="text-[11px] font-mono text-slate-400">{by_h['long_term']['total_trades']} trades</span>
                </div>
                <div class="flex justify-between items-baseline mt-2">
                    <div class="text-sm font-mono text-slate-300">Win Rate: <strong class="text-white">{by_h['long_term']['win_rate_pct']}%</strong></div>
                    <div class="text-sm font-mono font-bold {'text-emerald-400' if by_h['long_term']['realized_pnl'] >= 0 else 'text-rose-400'}">₹{by_h['long_term']['realized_pnl']:+,.2f}</div>
                </div>
                <p class="text-[11px] text-slate-500 mt-1">Quality Compounder Pullback / Coffee Can · ROCE &gt; 15%</p>
            </div>
        </div>

        <!-- Live Running Stocks Capital Summary Banner -->
        <div class="bg-gradient-to-r from-emerald-950/40 via-slate-900 to-cyan-950/40 border border-emerald-500/30 rounded-xl p-4 flex flex-wrap items-center justify-between gap-4">
            <div class="flex items-center gap-3">
                <div class="w-10 h-10 rounded-lg bg-emerald-500/20 border border-emerald-500/40 flex items-center justify-center text-xl">💼</div>
                <div>
                    <div class="text-xs font-mono font-bold text-emerald-400 uppercase tracking-wider">Active Running Capital (Awaiting Target / Stop Loss)</div>
                    <div class="text-white text-lg font-bold font-mono">₹{kpis['total_active_invested']:,.2f} <span class="text-xs font-normal text-slate-400 font-sans">invested across {len(open_trades)} stocks · Nominal allocation ₹{kpis['total_active_allocated']:,.2f}</span></div>
                </div>
            </div>
            <div class="flex items-center gap-6 font-mono text-xs flex-wrap">
                <div>
                    <span class="text-slate-400 block text-[11px] uppercase">Current Market Value</span>
                    <span class="text-cyan-300 font-bold text-sm">₹{kpis['total_active_current_value']:,.2f}</span>
                </div>
                <div>
                    <span class="text-slate-400 block text-[11px] uppercase">Running MTM Profit</span>
                    <span class="{pnl_class} font-bold text-sm">₹{kpis['unrealized_net_pnl']:+,.2f} ({kpis['active_return_pct']:+.2f}%)</span>
                </div>
                <div>
                    <span class="text-slate-400 block text-[11px] uppercase">Total Profit Till Now</span>
                    <span class="{pnl_class} font-extrabold text-sm">₹{kpis['total_net_pnl']:+,.2f}</span>
                </div>
            </div>
        </div>

        <!-- Active Open Paper Trades Table -->
        <div class="bg-slate-900/90 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
            <div class="p-4 md:p-5 border-b border-slate-800 flex justify-between items-center">
                <div>
                    <h2 class="text-base font-bold text-white flex items-center gap-2">
                        <span class="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse"></span>
                        Active Open Paper Trades ({len(open_trades)})
                    </h2>
                    <p class="text-xs text-slate-400">Live mark-to-market positions monitored during market hours</p>
                </div>
                <span class="text-xs font-mono text-slate-500">Auto-trailing stop at Target 1 · Time-stop protected</span>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-left text-sm">
                    <thead class="bg-slate-950/60 text-slate-400 font-mono text-xs uppercase border-b border-slate-800">
                        <tr>
                            <th class="py-3 px-4">Symbol</th>
                            <th class="py-3 px-4">Horizon</th>
                            <th class="py-3 px-4">Strategy</th>
                            <th class="py-3 px-4">Entry</th>
                            <th class="py-3 px-4">Live CMP</th>
                            <th class="py-3 px-4">Qty</th>
                            <th class="py-3 px-4">Invested (₹)</th>
                            <th class="py-3 px-4">Current Value (₹)</th>
                            <th class="py-3 px-4">Stop-Loss</th>
                            <th class="py-3 px-4">Target 1</th>
                            <th class="py-3 px-4">Est. Hold</th>
                            <th class="py-3 px-4">Stage / Trigger Status</th>
                            <th class="py-3 px-4">Unrealized PnL</th>
                            <th class="py-3 px-4">Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        {open_rows}
                    </tbody>
                    <tfoot class="bg-slate-950 font-mono text-xs font-bold border-t-2 border-slate-700 text-slate-200">
                        <tr>
                            <td colspan="5" class="py-3.5 px-4 text-cyan-400 uppercase tracking-wider">
                                TOTAL RUNNING PORTFOLIO ({len(open_trades)} STOCKS AWAITING TARGET / STOP LOSS)
                            </td>
                            <td class="py-3.5 px-4 text-slate-300">{total_open_qty} shs</td>
                            <td class="py-3.5 px-4 text-white font-extrabold text-sm">₹{kpis['total_active_invested']:,.2f}</td>
                            <td class="py-3.5 px-4 text-cyan-300 font-extrabold text-sm">₹{kpis['total_active_current_value']:,.2f}</td>
                            <td colspan="3" class="py-3.5 px-4 text-slate-400">Nominal: ₹{kpis['total_active_allocated']:,.2f}</td>
                            <td class="py-3.5 px-4 font-bold text-slate-300 text-right">Running MTM:</td>
                            <td colspan="2" class="py-3.5 px-4 {pnl_class} font-extrabold text-sm">₹{kpis['unrealized_net_pnl']:+,.2f} ({kpis['active_return_pct']:+.2f}%)</td>
                        </tr>
                    </tfoot>
                </table>
            </div>
        </div>

        <!-- Closed Paper Trades Table -->
        <div class="bg-slate-900/90 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
            <div class="p-4 md:p-5 border-b border-slate-800 flex justify-between items-center">
                <div>
                    <h2 class="text-base font-bold text-white">Closed Paper Trades Ledger ({len(closed_trades)})</h2>
                    <p class="text-xs text-slate-400">Statutory post-tax net profit and loss history with audit trigger column</p>
                </div>
                <span class="text-xs font-mono text-slate-500">Delivery CNC: Sec 111A (20% STCG) & Sec 112A Deducted</span>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-left">
                    <thead class="bg-slate-950/60 text-slate-400 font-mono text-[11px] uppercase border-b border-slate-800">
                        <tr>
                            <th class="py-2.5 px-4">Symbol</th>
                            <th class="py-2.5 px-4">Horizon</th>
                            <th class="py-2.5 px-4">Entry</th>
                            <th class="py-2.5 px-4">Exit</th>
                            <th class="py-2.5 px-4">Invested (₹)</th>
                            <th class="py-2.5 px-4">Returned (₹)</th>
                            <th class="py-2.5 px-4">Outcome / Exit Trigger</th>
                            <th class="py-2.5 px-4">Gross PnL</th>
                            <th class="py-2.5 px-4">Statutory Tax</th>
                            <th class="py-2.5 px-4">DP Fee</th>
                            <th class="py-2.5 px-4">Net PnL</th>
                            <th class="py-2.5 px-4">Return %</th>
                        </tr>
                    </thead>
                    <tbody>
                        {closed_rows}
                    </tbody>
                    <tfoot class="bg-slate-950 font-mono text-xs font-bold border-t-2 border-slate-700 text-slate-200">
                        <tr>
                            <td colspan="4" class="py-3 px-4 text-slate-400 uppercase">
                                TOTAL CLOSED TRADES ({len(closed_trades)} TRADES EXITED)
                            </td>
                            <td class="py-3 px-4 text-slate-300">₹{kpis['total_closed_invested']:,.2f}</td>
                            <td class="py-3 px-4 text-cyan-300">₹{kpis['total_closed_returned']:,.2f}</td>
                            <td class="py-3 px-4 text-slate-400">Gross: ₹{total_closed_gross:+,.2f}</td>
                            <td class="py-3 px-4 text-slate-400">Tax/DP Deducted</td>
                            <td class="py-3 px-4 text-amber-400">-₹{total_closed_tax:,.2f}</td>
                            <td class="py-3 px-4 text-slate-400">-₹{total_closed_dp:,.2f}</td>
                            <td class="py-3 px-4 {realized_class} font-extrabold text-sm">₹{kpis['realized_net_pnl']:+,.2f}</td>
                            <td class="py-3 px-4 {realized_class} font-bold">{round((kpis['realized_net_pnl']/kpis['total_closed_invested']*100), 2) if kpis['total_closed_invested'] > 0 else 0.0:+.2f}%</td>
                        </tr>
                    </tfoot>
                </table>
            </div>
        </div>

        <!-- Autonomous AI Momentum Rollover & Expiry Audit Panel -->
        <div class="bg-slate-900/90 border border-purple-500/30 rounded-xl overflow-hidden shadow-xl">
            <div class="p-4 border-b border-slate-800 flex flex-wrap justify-between items-center gap-2 bg-purple-950/10">
                <div>
                    <h2 class="text-sm font-bold text-purple-300 flex items-center gap-2">
                        <span>🤖 Autonomous AI Momentum Rollover &amp; Expiry Decisions</span>
                    </h2>
                    <p class="text-[11px] text-slate-400">When a swing stock&apos;s suggested window expires, the Quant Momentum Judge scores EMA20/SMA50, RSI, &amp; Smart Money to keep winners live or re-add recovered setups.</p>
                </div>
                <span class="text-[11px] font-mono text-purple-300 bg-purple-500/10 border border-purple-500/20 px-2 py-0.5 rounded">Threshold: Score ≥ 60/100</span>
            </div>
            <div class="p-4 max-h-56 overflow-y-auto">
                {mom_rows_html}
            </div>
        </div>

        <!-- Footer / Instructions -->
        <footer class="text-center text-xs text-slate-500 py-6 border-t border-slate-800/80 space-y-1">
            <p>30-Day Forward Paper Trading Trial · Operating strictly in simulation mode with live real-time NSE data</p>
            <p>Type <code class="text-cyan-400 font-mono">paper</code> in your Telegram Bot anytime to get your instant daily audit report.</p>
        </footer>

    </div>

    <script>
        function showSyncToast(msg, isError) {{
            const el = document.getElementById('sync-toast');
            if (!el) return;
            el.textContent = msg;
            el.classList.remove('hidden', 'border-cyan-500/40', 'bg-cyan-950/40', 'text-cyan-200', 'border-rose-500/40', 'bg-rose-950/40', 'text-rose-200');
            if (isError) {{
                el.classList.add('border-rose-500/40', 'bg-rose-950/40', 'text-rose-200');
            }} else {{
                el.classList.add('border-cyan-500/40', 'bg-cyan-950/40', 'text-cyan-200');
            }}
        }}

        async function syncLiveDayCheck() {{
            const btn = document.getElementById('btn-sync-live');
            if (btn) {{ btn.disabled = true; btn.textContent = '⏳ Syncing Day OHLC...'; }}
            try {{
                const res = await fetch('/api/paper_trades/update', {{ method: 'POST' }});
                const data = await res.json();
                if (res.ok && data.status === 'success') {{
                    const exits = (data.exits_triggered || []).length;
                    const readd = (data.reactivated || []).length;
                    showSyncToast(`✅ Day OHLC Catch-Up Complete · Exits/Triggers: ${{exits}} · AI Re-Added: ${{readd}} · Reloading...`, false);
                    setTimeout(() => window.location.reload(), 900);
                }} else {{
                    showSyncToast('⚠️ Sync failed: ' + (data.message || data.error || res.status), true);
                    if (btn) {{ btn.disabled = false; btn.textContent = '🔄 Sync Live Day Check'; }}
                }}
            }} catch (e) {{
                showSyncToast('⚠️ Network error during sync: ' + e, true);
                if (btn) {{ btn.disabled = false; btn.textContent = '🔄 Sync Live Day Check'; }}
            }}
        }}

        async function scanExpiredMomentum() {{
            const btn = document.getElementById('btn-scan-expired');
            if (btn) {{ btn.disabled = true; btn.textContent = '⏳ Evaluating Expired Stocks...'; }}
            try {{
                const res = await fetch('/api/paper_trades/check_expired_momentum', {{ method: 'POST' }});
                const data = await res.json();
                if (res.ok && data.status === 'success') {{
                    const readd = data.reactivated_count || 0;
                    showSyncToast(`🤖 Expired Momentum Scan Complete · Re-Added to Live Dashboard: ${{readd}} stock(s)`, false);
                    setTimeout(() => window.location.reload(), 1000);
                }} else {{
                    showSyncToast('⚠️ Momentum scan error: ' + (data.message || data.error || res.status), true);
                    if (btn) {{ btn.disabled = false; btn.textContent = '🤖 Scan Expired Momentum'; }}
                }}
            }} catch (e) {{
                showSyncToast('⚠️ Network error: ' + e, true);
                if (btn) {{ btn.disabled = false; btn.textContent = '🤖 Scan Expired Momentum'; }}
            }}
        }}

        async function reactivateTrade(tradeId) {{
            try {{
                const res = await fetch(`/api/paper_trades/reactivate/${{tradeId}}`, {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{ force: true }})
                }});
                const data = await res.json();
                if (res.ok && data.success) {{
                    showSyncToast(`🤖 Re-Added ${{data.symbol}} back to Live Paper Dashboard (#${{data.new_trade_id}} @ ₹${{data.entry_price}})`, false);
                    setTimeout(() => window.location.reload(), 900);
                }} else {{
                    showSyncToast('⚠️ Could not re-add: ' + (data.error || data.rationale || 'Denied'), true);
                }}
            }} catch (e) {{
                showSyncToast('⚠️ Error reactivating trade: ' + e, true);
            }}
        }}

        async function pruneStagnantCapital() {{
            const btn = document.getElementById('btn-prune-stagnant');
            if (btn) {{ btn.disabled = true; btn.textContent = '⏳ Freeing Stagnant Cash...'; }}
            try {{
                const res = await fetch('/api/paper_trades/prune_stagnant', {{ method: 'POST' }});
                const data = await res.json();
                if (res.ok && data.status === 'success') {{
                    showSyncToast(`♻️ Recycled ${{data.closed_count || 0}} stagnant slot(s) · Free Buffer now ₹${{Number(data.kpis?.available_cash || 0).toLocaleString('en-IN')}}`, false);
                    setTimeout(() => window.location.reload(), 900);
                }} else {{
                    showSyncToast('⚠️ Prune failed: ' + (data.error || res.status), true);
                    if (btn) {{ btn.disabled = false; btn.textContent = '♻️ Free Stagnant Cash'; }}
                }}
            }} catch (e) {{
                showSyncToast('⚠️ Error freeing stagnant capital: ' + e, true);
                if (btn) {{ btn.disabled = false; btn.textContent = '♻️ Free Stagnant Cash'; }}
            }}
        }}

        async function freeTradeCapital(tradeId, sym) {{
            try {{
                const res = await fetch(`/api/paper_trades/close/${{tradeId}}`, {{ method: 'POST' }});
                const data = await res.json();
                if (res.ok && data.success) {{
                    showSyncToast(`💸 Closed ${{sym}} @ ₹${{data.exit_price}} · Freed ₹${{Number(data.freed_capital || 0).toLocaleString('en-IN')}} (Net ₹${{data.net_pnl}})`, false);
                    setTimeout(() => window.location.reload(), 800);
                }} else {{
                    showSyncToast('⚠️ Could not close trade: ' + (data.error || 'Denied'), true);
                }}
            }} catch (e) {{
                showSyncToast('⚠️ Error freeing trade capital: ' + e, true);
            }}
        }}
    </script>
</body>
</html>
"""
