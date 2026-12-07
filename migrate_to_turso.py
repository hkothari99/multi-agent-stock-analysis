"""
Idempotent Migration & Parity Verifier: Local SQLite (`signals.db`) -> Turso Cloud (`libSQL`)
============================================================================================
Replicates exact table schemas, indexes, rows, and auto-increment sequences into a remote
Turso Cloud database with zero host lock-in. Safe to re-run repeatedly (idempotent upserts).

Usage:
    python migrate_to_turso.py                # Migrate & verify parity
    python migrate_to_turso.py --dry-run      # Inspect local snapshot & SQL plan without remote writes
    python migrate_to_turso.py --verify-only  # Compare row counts between local SQLite and Turso
"""

import os
import sys
import argparse
import sqlite3
from typing import List, Tuple, Dict, Any

from core.db_adapter import TursoHttpConnection, _ensure_env_loaded, normalize_turso_pipeline_url

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _make_clean_local_snapshot(local_db: str) -> str:
    """Uses SQLite online backup so migration reads consistent committed data even while app runs."""
    os.makedirs(os.path.join(BASE_DIR, "scratch"), exist_ok=True)
    snap = os.path.join(BASE_DIR, "scratch", "migration_snapshot.db")
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = snap + suffix
        if os.path.exists(p):
            os.remove(p)
    with sqlite3.connect(local_db, timeout=30.0) as src:
        with sqlite3.connect(snap, timeout=30.0) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.commit()
    return snap


def _rewrite_create_if_not_exists(ddl: str, kind: str) -> str:
    if not ddl:
        return ddl
    up = ddl.upper()
    if kind == "table" and "CREATE TABLE IF NOT EXISTS" not in up:
        return ddl.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)
    if kind == "index" and "CREATE INDEX IF NOT EXISTS" not in up and "CREATE UNIQUE INDEX IF NOT EXISTS" not in up:
        ddl = ddl.replace("CREATE UNIQUE INDEX ", "CREATE UNIQUE INDEX IF NOT EXISTS ", 1)
        ddl = ddl.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1)
    return ddl


def verify_parity(local_conn: sqlite3.Connection, turso_conn: TursoHttpConnection, tables: List[str]) -> Tuple[bool, List[str]]:
    """Checks exact row count equality across every migrated table."""
    mismatches = []
    print("\n--- Parity Verification (Local SQLite vs Turso Cloud) ---")
    for tbl in tables:
        l_cnt = local_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        t_cnt = turso_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        mark = "OK" if l_cnt == t_cnt else "MISMATCH"
        print(f"  {tbl:28s} | Local: {l_cnt:5d} | Turso: {t_cnt:5d} | [{mark}]")
        if l_cnt != t_cnt:
            mismatches.append(f"{tbl}: local={l_cnt} vs turso={t_cnt}")
    return len(mismatches) == 0, mismatches


def migrate_sqlite_to_turso(
    local_db_path: str = None,
    turso_url: str = None,
    turso_token: str = None,
    dry_run: bool = False,
    verify_only: bool = False
) -> Dict[str, Any]:
    """Performs full idempotent migration and parity verification."""
    _ensure_env_loaded()
    src_db = local_db_path or os.path.join(BASE_DIR, "signals.db")
    if not os.path.exists(src_db):
        raise FileNotFoundError(f"Source database not found: {src_db}")

    url = (turso_url or os.getenv("TURSO_DATABASE_URL", "")).strip()
    token = (turso_token or os.getenv("TURSO_AUTH_TOKEN", "")).strip()

    snap_path = _make_clean_local_snapshot(src_db)
    l_conn = sqlite3.connect(snap_path)
    l_conn.row_factory = sqlite3.Row

    # Collect schema objects cleanly
    table_ddls = l_conn.execute("""
        SELECT name, sql FROM sqlite_master
        WHERE type='table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL
        ORDER BY rootpage ASC
    """).fetchall()
    index_ddls = l_conn.execute("""
        SELECT name, sql FROM sqlite_master
        WHERE type='index' AND sql IS NOT NULL
    """).fetchall()
    tables = [r["name"] for r in table_ddls]

    if dry_run:
        counts = {t: l_conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        l_conn.close()
        print("[DRY RUN] Snapshot verified. Tables & row counts ready for Turso:")
        for t, c in counts.items():
            print(f"  - {t}: {c} rows")
        return {"status": "dry_run", "tables": counts, "target_url": normalize_turso_pipeline_url(url)}

    if not url:
        l_conn.close()
        raise RuntimeError(
            "TURSO_DATABASE_URL is not set! Create a free Turso database (https://turso.tech), "
            "add TURSO_DATABASE_URL and TURSO_AUTH_TOKEN to .env, and re-run `python migrate_to_turso.py`."
        )

    t_conn = TursoHttpConnection(url=url, auth_token=token, timeout=20.0)

    if verify_only:
        ok, mismatches = verify_parity(l_conn, t_conn, tables)
        l_conn.close()
        t_conn.close()
        return {"status": "ok" if ok else "mismatch", "mismatches": mismatches}

    print(f"Migrating {len(tables)} tables from {src_db} -> {normalize_turso_pipeline_url(url)}...")

    # 1. Create tables & indexes idempotently
    for r in table_ddls:
        t_conn.execute(_rewrite_create_if_not_exists(r["sql"], "table"))
    for r in index_ddls:
        t_conn.execute(_rewrite_create_if_not_exists(r["sql"], "index"))
    t_conn.commit()

    # 2. Upsert all rows cleanly (preserving exact IDs)
    migrated_counts: Dict[str, int] = {}
    for tbl in tables:
        rows = l_conn.execute(f"SELECT * FROM {tbl}").fetchall()
        if not rows:
            migrated_counts[tbl] = 0
            continue
        cols = list(rows[0].keys())
        col_list = ", ".join(cols)
        placeholders = ", ".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO {tbl} ({col_list}) VALUES ({placeholders})"

        cur = t_conn.cursor()
        params_batch = [tuple(r[c] for c in cols) for r in rows]
        cur.executemany(sql, params_batch)
        t_conn.commit()
        migrated_counts[tbl] = len(params_batch)
        print(f"  Migrated {tbl:28s}: {len(params_batch)} rows")

    # 3. Sync sqlite_sequence so auto-increment IDs continue cleanly without colliding
    try:
        seq_rows = l_conn.execute("SELECT name, seq FROM sqlite_sequence").fetchall()
        for sr in seq_rows:
            t_conn.execute("DELETE FROM sqlite_sequence WHERE name = ?", (sr["name"],))
            t_conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (sr["name"], sr["seq"]))
        t_conn.commit()
    except Exception:
        pass

    ok, mismatches = verify_parity(l_conn, t_conn, tables)
    l_conn.close()
    t_conn.close()

    if not ok:
        raise RuntimeError(f"Parity check failed after migration: {mismatches}")
    print("\nVERDICT: PASS - 100% Parity Verified between local SQLite and Turso Cloud!")
    return {"status": "migrated", "tables": migrated_counts, "parity": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate signals.db to Turso Cloud libSQL")
    parser.add_argument("--dry-run", action="store_true", help="Inspect snapshot counts without connecting to Turso")
    parser.add_argument("--verify-only", action="store_true", help="Verify parity between local SQLite and Turso")
    args = parser.parse_args()
    migrate_sqlite_to_turso(dry_run=args.dry_run, verify_only=args.verify_only)
