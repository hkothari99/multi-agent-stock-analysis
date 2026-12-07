"""
SQLite Database Connection & Transaction Manager.
Configures WAL (Write-Ahead Logging) mode, busy timeouts, and atomic transaction context managers.
"""

import sqlite3
import os
from contextlib import contextmanager
from typing import Generator
from core.config import settings
from core.logger import get_logger

logger = get_logger("database_connection")


def get_connection(db_path: str = settings.SIGNALS_DB_PATH):
    """
    Creates and configures an institutional DB connection via core.db_adapter:
    routes shared `signals.db` transparently to Turso Cloud libSQL when configured,
    or falls back to WAL-mode local SQLite.
    """
    from core.db_adapter import get_signals_connection
    return get_signals_connection(db_path, timeout=10.0, row_factory=sqlite3.Row)


@contextmanager
def transaction(db_path: str = settings.SIGNALS_DB_PATH) -> Generator[sqlite3.Cursor, None, None]:
    """
    Atomic transaction context manager.
    Automatically commits on success or rolls back completely on any uncaught exception.
    """
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"Transaction failed on {db_path}; rolled back. Error: {e}")
        raise e
    finally:
        conn.close()
