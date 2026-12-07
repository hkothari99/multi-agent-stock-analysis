"""
Database Schema Migration Runner.
Maintains a `schema_migrations` version ledger and applies incremental updates safely.
"""

import sqlite3
from core.config import settings
from database.connection import get_connection, transaction
from core.logger import get_logger

logger = get_logger("db_migrations")


MIGRATIONS = [
    (
        1,
        "001_initial_signals_and_trades_tables",
        """
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            symbol TEXT NOT NULL,
            verdict TEXT NOT NULL,
            confidence INTEGER NOT NULL,
            entry_price REAL NOT NULL,
            stop_loss REAL NOT NULL,
            target_1 REAL NOT NULL,
            target_2 REAL,
            risk_reward TEXT,
            timeframe TEXT,
            status TEXT DEFAULT 'OPEN',
            exit_price REAL,
            exit_time TEXT,
            outcome TEXT,
            pnl_pct REAL,
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS user_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            symbol TEXT NOT NULL,
            action TEXT NOT NULL,
            entry_price REAL NOT NULL,
            quantity INTEGER NOT NULL,
            status TEXT DEFAULT 'OPEN',
            exit_price REAL,
            exit_time TEXT,
            realized_pnl REAL,
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS trade_reflections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            trade_id INTEGER,
            symbol TEXT NOT NULL,
            lesson TEXT NOT NULL,
            tags TEXT
        );
        """
    ),
    (
        2,
        "002_add_indexes_and_circuit_breaker_table",
        """
        CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signals(symbol);
        CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
        CREATE INDEX IF NOT EXISTS idx_signals_timestamp ON signals(timestamp);
        CREATE INDEX IF NOT EXISTS idx_user_trades_symbol ON user_trades(symbol);
        CREATE INDEX IF NOT EXISTS idx_user_trades_status ON user_trades(status);

        CREATE TABLE IF NOT EXISTS circuit_breaker (
            id INTEGER PRIMARY KEY,
            tripped INTEGER DEFAULT 0,
            reason TEXT,
            tripped_at TEXT
        );

        INSERT OR IGNORE INTO circuit_breaker (id, tripped, reason, tripped_at)
        VALUES (1, 0, 'Initial state: normal', NULL);
        """
    )
]


def run_migrations(db_path: str = settings.SIGNALS_DB_PATH) -> int:
    """Applies all unapplied migrations to the specified database."""
    conn = get_connection(db_path)
    cur = conn.cursor()

    # Ensure schema_migrations table exists
    cur.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
    """)
    conn.commit()

    # Get already applied versions
    cur.execute("SELECT version FROM schema_migrations")
    applied = {row[0] for row in cur.fetchall()}

    applied_count = 0
    from datetime import datetime, timezone
    for version, name, sql in MIGRATIONS:
        if version not in applied:
            logger.info(f"Applying migration {version}: {name} on {db_path}...")
            cur.executescript(sql)
            now = datetime.now(timezone.utc).isoformat()
            cur.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, now)
            )
            conn.commit()
            applied_count += 1

    conn.close()
    return applied_count
