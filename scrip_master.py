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

# Canonical mapping from Yahoo/Internal index symbols to Angel One NSE AMXIDX tokens
INDEX_TOKEN_MAP: Dict[str, tuple] = {
    "^NSEI": ("99926000", "NSE"),
    "NIFTY 50": ("99926000", "NSE"),
    "NIFTY": ("99926000", "NSE"),
    "^NSEBANK": ("99926009", "NSE"),
    "NIFTY BANK": ("99926009", "NSE"),
    "BANKNIFTY": ("99926009", "NSE"),
    "^INDIAVIX": ("99926017", "NSE"),
    "INDIA VIX": ("99926017", "NSE"),
    "^CNXIT": ("99926008", "NSE"),
    "NIFTY IT": ("99926008", "NSE"),
    "^CNXPHARMA": ("99926023", "NSE"),
    "NIFTY PHARMA": ("99926023", "NSE"),
    "^CNXPSUBANK": ("99926025", "NSE"),
    "NIFTY PSU BANK": ("99926025", "NSE"),
    "^CNXAUTO": ("99926029", "NSE"),
    "NIFTY AUTO": ("99926029", "NSE"),
    "^CNXMETAL": ("99926030", "NSE"),
    "NIFTY METAL": ("99926030", "NSE"),
    "^CNXFMCG": ("99926021", "NSE"),
    "NIFTY FMCG": ("99926021", "NSE"),
    "^CNXREALTY": ("99926018", "NSE"),
    "NIFTY REALTY": ("99926018", "NSE"),
    "^CNXENERGY": ("99926020", "NSE"),
    "NIFTY ENERGY": ("99926020", "NSE"),
    "^CNXINFRA": ("99926019", "NSE"),
    "NIFTY INFRA": ("99926019", "NSE"),
    "^CNXFIN": ("99926037", "NSE"),
    "NIFTY FIN SERVICE": ("99926037", "NSE"),
    "FINNIFTY": ("99926037", "NSE"),
    "^CNXMEDIA": ("99926031", "NSE"),
    "NIFTY MEDIA": ("99926031", "NSE"),
}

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
    """Fast sub-millisecond token lookup for NSE/BSE equities and NSE AMXIDX indices."""
    if not symbol:
        return None
    raw_upper = symbol.upper().strip()
    if raw_upper in INDEX_TOKEN_MAP:
        return INDEX_TOKEN_MAP[raw_upper][0]

    init_scrip_db()
    clean_sym = raw_upper.replace(".NS", "").replace(".BO", "").replace("-EQ", "")
    if clean_sym in INDEX_TOKEN_MAP:
        return INDEX_TOKEN_MAP[clean_sym][0]

    target_sym = f"{clean_sym}-EQ"

    with sqlite3.connect(CACHE_DB) as conn:
        # 1. Exact match on equity symbol (e.g. 'RELIANCE-EQ')
        row = conn.execute(
            "SELECT token FROM instruments WHERE UPPER(symbol) = ? AND exch_seg = ? LIMIT 1",
            (target_sym, exch)
        ).fetchone()
        if row:
            return row[0]

        # 2. Match on name or case-insensitive AMXIDX symbol (e.g. 'Nifty 50', 'NIFTY IT')
        row = conn.execute(
            "SELECT token FROM instruments WHERE (UPPER(name) = ? OR UPPER(symbol) = ?) AND exch_seg = ? LIMIT 1",
            (clean_sym, raw_upper, exch)
        ).fetchone()
        if row:
            return row[0]

    return None


def search_symbol_by_name(query: str) -> Optional[str]:
    """Resolves a company name locally from SQLite scrip_master.db without external network calls."""
    if not query or not os.path.exists(CACHE_DB):
        return None
    clean = " ".join(query.strip().upper().split())
    if not clean:
        return None
    init_scrip_db()
    first_word = clean.split()[0]
    with sqlite3.connect(CACHE_DB) as conn:
        # Exact equity match first
        for cand in (f"{clean}-EQ", f"{first_word}-EQ"):
            row = conn.execute(
                "SELECT name FROM instruments WHERE UPPER(symbol) = ? AND exch_seg = 'NSE' LIMIT 1",
                (cand,)
            ).fetchone()
            if row and row[0]:
                return f"{row[0].upper()}.NS"

        # Prefix / substring match on NSE -EQ stocks
        row = conn.execute(
            "SELECT name FROM instruments WHERE UPPER(name) LIKE ? AND UPPER(symbol) LIKE '%-EQ' AND exch_seg = 'NSE' "
            "ORDER BY LENGTH(name) ASC LIMIT 1",
            (f"%{clean}%",)
        ).fetchone()
        if row and row[0]:
            return f"{row[0].upper()}.NS"
    return None
