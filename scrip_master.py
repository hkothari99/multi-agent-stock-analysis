"""
Angel One Scrip Master Fast Token Resolver
============================================
Downloads and caches Angel One instrument tokens locally in SQLite.
Enables sub-millisecond lookup from symbol name (e.g. MOTILALOFS) to Angel One token (e.g. 14947).
"""

import os
import json
import sqlite3
import logging
import urllib.request
import time
from typing import Optional, Dict

logger = logging.getLogger("ScripMaster")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DB = os.path.join(BASE_DIR, "scrip_master.db")
SCRIP_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

def init_scrip_db():
    with sqlite3.connect(CACHE_DB) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS instruments (
                token TEXT PRIMARY KEY,
                symbol TEXT,
                name TEXT,
                expiry TEXT,
                strike TEXT,
                lotsize TEXT,
                instrumenttype TEXT,
                exch_seg TEXT,
                tick_size TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sym_exch ON instruments(symbol, exch_seg)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_name_exch ON instruments(name, exch_seg)")
        conn.commit()

def sync_scrip_master(force: bool = False) -> int:
    """Download and refresh instrument tokens if cache is older than 24 hours."""
    init_scrip_db()
    
    # Check if cache is fresh (< 24 hours old)
    if not force and os.path.exists(CACHE_DB):
        age_hours = (time.time() - os.path.getmtime(CACHE_DB)) / 3600.0
        if age_hours < 24.0:
            with sqlite3.connect(CACHE_DB) as conn:
                count = conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
                if count > 10000:
                    logger.info(f"Scrip Master cache is fresh ({age_hours:.1f}h old, {count} instruments).")
                    return count

    logger.info("Downloading latest Angel One Scrip Master JSON...")
    req = urllib.request.Request(SCRIP_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        records = json.loads(resp.read().decode("utf-8"))

    # Bulk insert into SQLite inside a single transaction
    logger.info(f"Indexing {len(records)} instruments into SQLite...")
    with sqlite3.connect(CACHE_DB) as conn:
        conn.execute("DELETE FROM instruments")
        rows = [
            (
                r.get("token"),
                r.get("symbol"),
                r.get("name"),
                r.get("expiry"),
                r.get("strike"),
                r.get("lotsize"),
                r.get("instrumenttype"),
                r.get("exch_seg"),
                r.get("tick_size")
            )
            for r in records if r.get("token") and r.get("exch_seg") in ("NSE", "BSE")
        ]
        conn.executemany("INSERT OR REPLACE INTO instruments VALUES (?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    
    logger.info(f"Successfully cached {len(rows)} NSE/BSE instruments.")
    return len(rows)

def get_token_for_symbol(symbol: str, exch: str = "NSE") -> Optional[str]:
    """Fast sub-millisecond token lookup for any NSE equity ticker."""
    init_scrip_db()
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").replace("-EQ", "")
    target_sym = f"{clean_sym}-EQ"
    
    with sqlite3.connect(CACHE_DB) as conn:
        # 1. Exact match on symbol (e.g. 'RELIANCE-EQ')
        row = conn.execute(
            "SELECT token FROM instruments WHERE symbol = ? AND exch_seg = ? LIMIT 1",
            (target_sym, exch)
        ).fetchone()
        if row:
            return row[0]
            
        # 2. Match on name
        row = conn.execute(
            "SELECT token FROM instruments WHERE name = ? AND exch_seg = ? LIMIT 1",
            (clean_sym, exch)
        ).fetchone()
        if row:
            return row[0]
            
    return None
