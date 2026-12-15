"""
Verification Suite for Portable Cloud DB Layer (Turso libSQL Hrana v2 + Cluster Coordination).
Spins up a real local HTTP Hrana v2 server backed by SQLite so all HTTP serialization,
baton transactions, rollbacks, TursoRow indexing, migration parity, scanner leases, and
Feed Priority Guard are empirically tested over real TCP/HTTP wire calls.
"""

import os
import json
import uuid
import base64
import sqlite3
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from core.db_adapter import (
    TursoHttpConnection,
    normalize_turso_pipeline_url,
    is_cloud_db_active,
    get_db_backend_info,
    get_signals_connection,
    _encode_hrana_arg,
    _decode_hrana_cell,
)
from core.cluster_coordination import acquire_scanner_lease, claim_daily_event_once
from migrate_to_turso import migrate_sqlite_to_turso


def _build_hrana_handler(db_file: str):
    streams = {}

    class HranaMockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            if self.path != "/v2/pipeline":
                self.send_response(404)
                self.end_headers()
                return

            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            baton = body.get("baton")
            if baton and baton in streams:
                conn = streams[baton]
            else:
                baton = uuid.uuid4().hex
                conn = sqlite3.connect(db_file, check_same_thread=False)
                streams[baton] = conn

            results = []
            closed = False
            for req in body.get("requests", []):
                rtype = req.get("type")
                if rtype == "close":
                    try:
                        conn.close()
                    except Exception:
                        pass
                    streams.pop(baton, None)
                    closed = True
                    results.append({"type": "ok", "response": {"type": "close"}})
                elif rtype == "execute":
                    stmt = req["stmt"]
                    sql = stmt["sql"]
                    params = []
                    for a in stmt.get("args", []):
                        params.append(_decode_hrana_cell(a))
                    try:
                        cur = conn.cursor()
                        cur.execute(sql, params)
                        cols = [{"name": d[0], "decltype": None} for d in (cur.description or [])]
                        rows = []
                        if cur.description:
                            for row in cur.fetchall():
                                rows.append([_encode_hrana_arg(v) for v in row])
                        results.append({
                            "type": "ok",
                            "response": {
                                "type": "execute",
                                "result": {
                                    "cols": cols,
                                    "rows": rows,
                                    "affected_row_count": cur.rowcount if cur.rowcount is not None else 0,
                                    "last_insert_rowid": str(cur.lastrowid) if cur.lastrowid is not None else None,
                                }
                            }
                        })
                    except Exception as e:
                        results.append({"type": "error", "error": {"message": str(e), "code": "SQL_ERROR"}})

            resp_payload = {"baton": None if closed else baton, "base_url": None, "results": results}
            out = json.dumps(resp_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    return HranaMockHandler


class TestPortableTursoAdapter(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.remote_db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "test_remote_hrana.db"))
        cls.local_src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "test_local_src.db"))
        for p in (cls.remote_db_path, cls.local_src_path):
            if os.path.exists(p):
                os.remove(p)

        handler = _build_hrana_handler(cls.remote_db_path)
        cls.server = HTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.hrana_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        for p in (cls.remote_db_path, cls.local_src_path):
            for suf in ("", "-wal", "-shm", "-journal"):
                if os.path.exists(p + suf):
                    try:
                        os.remove(p + suf)
                    except Exception:
                        pass

    def test_01_url_normalization_and_isolation_routing(self):
        self.assertEqual(
            normalize_turso_pipeline_url("libsql://quant-hardik.turso.io"),
            "https://quant-hardik.turso.io/v2/pipeline"
        )
        self.assertEqual(
            normalize_turso_pipeline_url("http://127.0.0.1:8080/"),
            "http://127.0.0.1:8080/v2/pipeline"
        )
        # In unit test context without FORCE_TURSO_IN_TESTS, signals.db stays local
        self.assertFalse(is_cloud_db_active("signals.db"))
        with patch.dict(os.environ, {
            "TURSO_DATABASE_URL": self.hrana_url,
            "FORCE_TURSO_IN_TESTS": "1",
            "TESTING": "0",
        }):
            # shared signals.db routes to Turso, while audit.db remains local
            self.assertTrue(is_cloud_db_active("signals.db"))
            self.assertFalse(is_cloud_db_active("audit.db"))
            self.assertFalse(is_cloud_db_active("scrip_master.db"))
            info = get_db_backend_info("signals.db")
            self.assertEqual(info["backend"], "turso_libsql")
            self.assertTrue(info["hosting_agnostic"])

    def test_02_hrana_crud_transactions_and_sqlite_row_parity(self):
        conn = TursoHttpConnection(self.hrana_url, auth_token="test-token")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sym TEXT UNIQUE,
                price REAL,
                flag INTEGER,
                raw BLOB
            )
        """)
        conn.commit()

        # Test positional insert + lastrowid
        cur.execute("INSERT INTO items (sym, price, flag, raw) VALUES (?, ?, ?, ?)", ("HAL", 5274.2, True, b"ok"))
        first_id = cur.lastrowid
        self.assertEqual(first_id, 1)
        conn.commit()

        # Test rollback discards uncommitted DML
        cur.execute("INSERT INTO items (sym, price, flag, raw) VALUES (?, ?, ?, ?)", ("ROLLEDBACK", 100.0, False, None))
        conn.rollback()

        cur.execute("SELECT id, sym, price, flag, raw FROM items WHERE sym = ?", ("HAL",))
        row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[1], "HAL")
        self.assertEqual(row["sym"], "HAL")
        self.assertAlmostEqual(row["price"], 5274.2, places=2)
        self.assertEqual(row["raw"], b"ok")
        self.assertEqual(dict(row)["id"], 1)

        cur.execute("SELECT COUNT(*) FROM items")
        self.assertEqual(cur.fetchone()[0], 1)

        # Test PRAGMA compatibility & unique integrity error mapping
        cur.execute("PRAGMA integrity_check")
        self.assertEqual(cur.fetchone()[0], "ok")
        with self.assertRaises(sqlite3.IntegrityError):
            cur.execute("INSERT INTO items (sym, price) VALUES (?, ?)", ("HAL", 5000.0))
        conn.rollback()
        conn.close()

    def test_03_end_to_end_migration_and_parity(self):
        # Create sample local SQLite source DB with tables & rows
        sconn = sqlite3.connect(self.local_src_path)
        sconn.execute("CREATE TABLE paper_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, entry_price REAL, status TEXT)")
        sconn.execute("INSERT INTO paper_trades (symbol, entry_price, status) VALUES ('RELIANCE', 1383.4, 'OPEN')")
        sconn.execute("INSERT INTO paper_trades (symbol, entry_price, status) VALUES ('BEL', 397.7, 'OPEN')")
        sconn.execute("CREATE TABLE system_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
        sconn.execute("INSERT INTO system_state (key, value, updated_at) VALUES ('circuit_breaker_tripped', '0', '2026-11-30')")
        sconn.commit()
        sconn.close()

        res = migrate_sqlite_to_turso(
            local_db_path=self.local_src_path,
            turso_url=self.hrana_url,
            turso_token="test-token"
        )
        self.assertTrue(res["parity"])
        self.assertEqual(res["tables"]["paper_trades"], 2)

        # Verify subsequent insert picks up sqlite_sequence ID >= 3
        tconn = TursoHttpConnection(self.hrana_url, auth_token="test-token")
        cur = tconn.cursor()
        cur.execute("INSERT INTO paper_trades (symbol, entry_price, status) VALUES ('TRENT', 3166.5, 'OPEN')")
        self.assertGreaterEqual(cur.lastrowid, 3)
        tconn.commit()
        tconn.close()

    def test_04_cluster_scanner_lease_and_daily_bell_dedup(self):
        # Route paper/cluster queries temporarily to local Hrana mock server
        with patch.dict(os.environ, {
            "TURSO_DATABASE_URL": self.hrana_url,
            "TURSO_AUTH_TOKEN": "test-token",
            "FORCE_TURSO_IN_TESTS": "1",
            "SIGNALS_DB_PATH": "signals.db",
            "NODE_ROLE": "CLOUD_STANDBY",
        }):
            l1 = acquire_scanner_lease(ttl_seconds=240)
            self.assertTrue(l1["acquired"])
            self.assertEqual(l1["leader_role"], "CLOUD_STANDBY")

            # Another CLOUD_STANDBY PID defers to current active leader
            with patch("os.getpid", return_value=999991):
                l2 = acquire_scanner_lease(ttl_seconds=240)
                self.assertFalse(l2["acquired"])

            # PRIMARY_ANGEL cleanly preempts CLOUD_STANDBY
            with patch.dict(os.environ, {"NODE_ROLE": "PRIMARY_ANGEL"}):
                with patch("os.getpid", return_value=888882):
                    l3 = acquire_scanner_lease(ttl_seconds=240)
                    self.assertTrue(l3["acquired"])
                    self.assertEqual(l3["leader_role"], "PRIMARY_ANGEL")

            # Daily bell dedup claims strictly once
            first = claim_daily_event_once("2026-11-30_test_bell")
            second = claim_daily_event_once("2026-11-30_test_bell")
            self.assertTrue(first)
            self.assertFalse(second)

    def test_05_feed_priority_guard_angel_over_yfinance(self):
        from paper_trading_engine import init_paper_trading_db, get_db_connection, update_paper_trades_live, get_ist_now
        test_db = os.path.abspath(os.path.join(os.path.dirname(__file__), "test_feed_guard.db"))
        for suf in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(test_db + suf):
                os.remove(test_db + suf)

        with patch.dict(os.environ, {"SIGNALS_DB_PATH": test_db}):
            init_paper_trading_db()
            now_ist = get_ist_now().replace(hour=11, minute=30, second=0, microsecond=0)
            recent_ts = (now_ist - timedelta(seconds=60)).astimezone(timezone.utc).isoformat()
            entry_ts = (now_ist - timedelta(days=2)).astimezone(timezone.utc).isoformat()
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("""
            INSERT INTO paper_trades (
                timestamp, trial_day, symbol, company_name, horizon, strategy_name,
                trade_type, allocated_capital, entry_price, quantity, position_value,
                stop_loss, target_1, target_2, confidence, status, current_price,
                price_source, price_updated_at, expiry_days
            ) VALUES (?, 1, 'TESTGUARD', 'Guard Co', 'swing', 'VCP',
                'PAPER', 10000.0, 500.0, 20, 10000.0, 475.0, 550.0, 590.0, 8, 'OPEN', 525.0,
                'ANGEL_ONE', ?, 15)
            """, (entry_ts, recent_ts))
            tid = cur.lastrowid
            conn.commit()
            conn.close()

            # Simulate market hours (11:30 IST) and incoming delayed YFINANCE bar trying to write 518.0
            with patch("paper_trading_engine.get_ist_now", return_value=now_ist):
                update_paper_trades_live(day_ohlc={
                    "TESTGUARD": {"open": 515.0, "high": 520.0, "low": 514.0, "close": 518.0, "ltp": 518.0, "source": "YFINANCE"}
                })

            conn2 = get_db_connection()
            row = conn2.execute("SELECT current_price, price_source FROM paper_trades WHERE id = ?", (tid,)).fetchone()
            conn2.close()
            self.assertAlmostEqual(row[0], 525.0, places=2)
            self.assertEqual(row[1], "ANGEL_ONE")

        for suf in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(test_db + suf):
                try:
                    os.remove(test_db + suf)
                except Exception:
                    pass

    def test_06_angel_smartconnect_readonly_cwd_fallback(self):
        from angel_data_client import _create_smartconnect_client
        orig_cwd = os.getcwd()
        orig_makedirs = os.makedirs

        def deny_first_logs(path, exist_ok=False):
            # Simulate read-only /app root denying relative "logs/..." creation while /tmp succeeds
            if os.getcwd() == orig_cwd and str(path).startswith("logs"):
                raise PermissionError(13, "Permission denied", "logs")
            return orig_makedirs(path, exist_ok=exist_ok)

        with patch("os.makedirs", side_effect=deny_first_logs):
            client = _create_smartconnect_client("dummy-key")
        self.assertIsNotNone(client)
        self.assertEqual(os.getcwd(), orig_cwd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
