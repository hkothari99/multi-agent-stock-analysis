"""
Creates a clean app.tar.gz for Embarko deployment.
Tarball root contains main.py, app.py, requirements.txt, dashboard.html, etc. directly at the top level.
Includes automated pre-packaging audit, database integrity verification, and deployment manifest generation.
"""
import os
import sys
import json
import hashlib
import sqlite3
import tarfile
from datetime import datetime, timezone

def pre_flight_db_audit(source_dir: str):
    """Creates a clean atomic single-file snapshot of signals.db and audits integrity before packaging."""
    db_file = os.path.join(source_dir, "signals.db")
    if not os.path.exists(db_file):
        raise FileNotFoundError(f"Missing required database: {db_file}")

    scratch_dir = os.path.join(source_dir, "scratch")
    os.makedirs(scratch_dir, exist_ok=True)
    staged_db = os.path.join(scratch_dir, "staged_signals.db")
    for suffix in ["", "-wal", "-shm", "-journal"]:
        p = staged_db + suffix
        if os.path.exists(p):
            os.remove(p)

    # Atomic SQLite Online Backup while live app may hold WAL locks
    with sqlite3.connect(db_file, timeout=30.0) as src_conn:
        try:
            src_conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            pass
        with sqlite3.connect(staged_db, timeout=30.0) as dst_conn:
            src_conn.backup(dst_conn)
            dst_conn.execute("PRAGMA journal_mode=DELETE")
            dst_conn.commit()

    with sqlite3.connect(staged_db) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        # Check integrity on the exact snapshot being deployed
        cur.execute("PRAGMA integrity_check")
        integrity = cur.fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Staged database integrity check failed: {integrity}")

        # Ensure 0 test trades
        cur.execute("SELECT COUNT(*) FROM paper_trades WHERE symbol LIKE 'TEST%'")
        test_cnt = cur.fetchone()[0]
        if test_cnt > 0:
            raise RuntimeError(f"ABORT PACKAGING: signals.db contains {test_cnt} polluted TEST trades! Must be 0.")

        # Compute counts
        cur.execute("SELECT COUNT(*) FROM paper_trades")
        total_trades = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM paper_trades WHERE status = 'OPEN'")
        open_trades = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM paper_trades WHERE status = 'CLOSED'")
        closed_trades = cur.fetchone()[0]

        # Calculate realized PnL
        cur.execute("SELECT SUM(net_pnl) FROM paper_trades WHERE status = 'CLOSED'")
        realized_pnl = round(float(cur.fetchone()[0] or 0.0), 2)

        # Calculate unrealized PnL
        cur.execute("""
            SELECT SUM(
                CASE 
                    WHEN status = 'OPEN' AND current_price IS NOT NULL AND current_price > 0 
                    THEN (current_price - entry_price) * quantity 
                    ELSE 0.0 
                END
            ) FROM paper_trades
        """)
        unrealized_pnl = round(float(cur.fetchone()[0] or 0.0), 2)
        total_net_pnl = round(realized_pnl + unrealized_pnl, 2)

    # Compute SHA256 of staged_signals.db
    hasher = hashlib.sha256()
    with open(staged_db, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    db_sha256 = hasher.hexdigest()

    manifest = {
        "build_timestamp": datetime.now(timezone.utc).isoformat(),
        "signals_db_sha256": db_sha256,
        "total_trades": total_trades,
        "open_trades": open_trades,
        "closed_trades": closed_trades,
        "realized_net_pnl": realized_pnl,
        "unrealized_net_pnl": unrealized_pnl,
        "total_net_pnl": total_net_pnl,
        "integrity_status": "ok",
        "test_trades_count": 0
    }

    manifest_path = os.path.join(source_dir, "deployment_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print(f"[PRE-FLIGHT] Clean SQLite snapshot verified: {total_trades} trades ({open_trades} open, {closed_trades} closed).")
    print(f"[PRE-FLIGHT] Realized: ₹{realized_pnl:+.2f} | Unrealized: ₹{unrealized_pnl:+.2f} | Net: ₹{total_net_pnl:+.2f}")
    print(f"[PRE-FLIGHT] Generated {manifest_path} (DB SHA256: {db_sha256[:16]}...)")
    return manifest, staged_db


def make_tarfile(output_filename="app.tar.gz", source_dir="."):
    source_dir = os.path.abspath(source_dir)
    EXCLUDE_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "venv", ".venv", "node_modules", "projects", "archive", "strategy_lab", "market-lab", "scratch"}
    EXCLUDE_EXTS = {".pyc", ".pyo", ".pyd", ".db-wal", ".db-shm", ".db-journal", ".log", ".mp4", ".wav", ".avi", ".mov", ".mkv"}
    EXCLUDE_FILES = {"app.tar.gz", "indian-quant-trading-platform.zip", "tunnel_url.txt", "reference_video.mp4"}

    # Run atomic snapshot audit and generate manifest
    _, staged_db = pre_flight_db_audit(source_dir)

    print(f"Packaging {source_dir} -> {output_filename}...")
    with tarfile.open(output_filename, "w:gz") as tar:
        for root, dirs, files in os.walk(source_dir):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                if file.startswith(".env"):
                    continue
                if file in EXCLUDE_FILES:
                    continue
                ext = os.path.splitext(file)[1].lower()
                if ext in EXCLUDE_EXTS:
                    continue

                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(full_path, source_dir)
                if rel_path == "signals.db":
                    # Add the atomic verified snapshot instead of live open WAL file
                    continue
                tar.add(full_path, arcname=rel_path)

        tar.add(staged_db, arcname="signals.db")

    size_mb = os.path.getsize(output_filename) / (1024 * 1024)
    print(f"Archive ready: {output_filename} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    make_tarfile()
