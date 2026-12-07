"""
Repository Pattern Implementation for SQLite Database.
Separates data access logic from business logic for Signals, Trades, and Audits.
Includes PRAGMA integrity check and atomic backup verification.
"""

import shutil
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple
from core.config import settings
from database.connection import get_connection, transaction
from core.logger import get_logger

logger = get_logger("repositories")


class SignalsRepository:
    """Data access repository for system-generated trading signals."""

    def __init__(self, db_path: str = settings.SIGNALS_DB_PATH):
        self.db_path = db_path

    def log_signal(
        self,
        symbol: str,
        verdict: str,
        confidence: int,
        entry_price: float,
        stop_loss: float,
        target_1: float,
        target_2: Optional[float] = None,
        risk_reward: str = "1:2",
        timeframe: str = "Swing",
        notes: str = ""
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with transaction(self.db_path) as cur:
            cur.execute("""
                INSERT INTO signals (
                    timestamp, symbol, verdict, confidence, entry_price, stop_loss,
                    target_1, target_2, risk_reward, timeframe, status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
            """, (
                now, symbol, verdict, confidence, entry_price, stop_loss,
                target_1, target_2, risk_reward, timeframe, notes
            ))
            return cur.lastrowid

    def get_open_signals(self) -> List[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT * FROM signals WHERE status = 'OPEN' ORDER BY id ASC")
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows

    def close_signal(self, signal_id: int, exit_price: float, outcome: str, pnl_pct: float):
        now = datetime.now(timezone.utc).isoformat()
        with transaction(self.db_path) as cur:
            cur.execute("""
                UPDATE signals
                SET status = 'CLOSED', exit_price = ?, exit_time = ?, outcome = ?, pnl_pct = ?
                WHERE id = ?
            """, (exit_price, now, outcome, pnl_pct, signal_id))

    def get_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows


class TradesRepository:
    """Data access repository for user portfolio bets and execution ledger."""

    def __init__(self, db_path: str = settings.SIGNALS_DB_PATH):
        self.db_path = db_path

    def log_trade(self, symbol: str, entry_price: float, quantity: int = 1, notes: str = "") -> int:
        now = datetime.now(timezone.utc).isoformat()
        with transaction(self.db_path) as cur:
            cur.execute("""
                INSERT INTO user_trades (timestamp, symbol, action, entry_price, quantity, status, notes)
                VALUES (?, ?, 'BUY', ?, ?, 'OPEN', ?)
            """, (now, symbol, entry_price, quantity, notes))
            return cur.lastrowid

    def get_open_positions(self) -> List[Dict[str, Any]]:
        conn = get_connection(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT * FROM user_trades WHERE status = 'OPEN' ORDER BY id ASC")
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows

    def close_trade(self, trade_id: int, exit_price: float, realized_pnl: float):
        now = datetime.now(timezone.utc).isoformat()
        with transaction(self.db_path) as cur:
            cur.execute("""
                UPDATE user_trades
                SET status = 'CLOSED', exit_price = ?, exit_time = ?, realized_pnl = ?
                WHERE id = ?
            """, (exit_price, now, realized_pnl, trade_id))

    def undo_last_trade(self) -> Optional[Dict[str, Any]]:
        with transaction(self.db_path) as cur:
            cur.execute("SELECT * FROM user_trades ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                return None
            trade = dict(row)
            cur.execute("DELETE FROM user_trades WHERE id = ?", (trade["id"],))
            return trade


class AuditRepository:
    """Repository for circuit breaker kill switch and system audit trail."""

    def __init__(self, db_path: str = settings.SIGNALS_DB_PATH):
        self.db_path = db_path

    def check_circuit_breaker(self) -> Tuple[bool, str]:
        conn = get_connection(self.db_path)
        cur = conn.cursor()
        cur.execute("SELECT tripped, reason FROM circuit_breaker WHERE id = 1")
        row = cur.fetchone()
        conn.close()
        if not row:
            return False, "Circuit breaker normal."
        return bool(row["tripped"]), row["reason"] or "Circuit breaker normal."

    def trip_circuit_breaker(self, reason: str):
        now = datetime.now(timezone.utc).isoformat()
        with transaction(self.db_path) as cur:
            cur.execute("""
                UPDATE circuit_breaker
                SET tripped = 1, reason = ?, tripped_at = ?
                WHERE id = 1
            """, (reason, now))

    def reset_circuit_breaker(self):
        with transaction(self.db_path) as cur:
            cur.execute("""
                UPDATE circuit_breaker
                SET tripped = 0, reason = 'Circuit breaker normal (manual reset).', tripped_at = NULL
                WHERE id = 1
            """)


def verify_and_backup_database(db_path: str, backup_path: str) -> Tuple[bool, str]:
    """
    Executes PRAGMA integrity_check before creating an atomic backup.
    Guarantees no corrupted database file is ever backed up.
    """
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check;")
        res = cur.fetchone()
        conn.close()

        if not res or res[0].lower() != "ok":
            return False, f"Integrity check failed on {db_path}: {res}"

        shutil.copy2(db_path, backup_path)
        return True, f"Integrity verified (OK) and backed up to {backup_path}."
    except Exception as e:
        return False, f"Backup verification failed: {e}"
