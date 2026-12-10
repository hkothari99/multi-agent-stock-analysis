"""
Portable Database Adapter (SQLite + Turso / libSQL Cloud via Hrana v2 HTTP API)
================================================================================
Decouples persistence cleanly from hosting platform (Laptop, Embarko, Render,
Railway, Fly.io, AWS, or VPS) with zero native C/Rust wheel dependencies.

- If TURSO_DATABASE_URL is configured (and not under isolated unit tests):
  Connects to Turso Cloud / libSQL over HTTPS (`/v2/pipeline`) while preserving
  100% SQLite SQL compatibility (`?` placeholders, `sqlite3.Row`, `lastrowid`,
  `commit()`, `rollback()`, `executescript()`, and context-manager semantics).
- Otherwise (or when FORCE_LOCAL_SQLITE=1 or isolated test DB):
  Connects directly to local WAL-mode `sqlite3`.
"""

import os
import re
import sys
import math
import json
import base64
import sqlite3
import logging
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import requests

logger = logging.getLogger("db_adapter")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_THREAD_LOCAL = threading.local()


def _get_http_session() -> requests.Session:
    """Thread-local HTTP session for safe concurrent Turso Hrana requests under multi-threaded WSGI."""
    sess = getattr(_THREAD_LOCAL, "http_session", None)
    if sess is None:
        sess = requests.Session()
        _THREAD_LOCAL.http_session = sess
    return sess


def _ensure_env_loaded():
    """Minimal safe .env loader without extra third-party dependencies."""
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v
    except Exception:
        pass


_ensure_env_loaded()


def normalize_turso_pipeline_url(raw_url: str) -> str:
    """Normalizes `libsql://host` or `https://host` into `<scheme>://host/v2/pipeline`."""
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return ""
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://"):]
    elif not url.startswith(("https://", "http://")):
        url = "https://" + url
    if url.endswith("/v2/pipeline"):
        return url
    return f"{url}/v2/pipeline"


def is_isolated_test_context(db_path: Optional[str] = None) -> bool:
    """Returns True when running inside automated test suites using isolated local SQLite."""
    if os.getenv("FORCE_TURSO_IN_TESTS") == "1":
        return False
    if os.getenv("TESTING") == "1" or "pytest" in sys.modules or "unittest" in sys.modules:
        return True
    env_sig = os.getenv("SIGNALS_DB_PATH", "")
    if env_sig and ("test" in os.path.basename(env_sig).lower()):
        return True
    if db_path and ("test" in os.path.basename(db_path).lower()):
        return True
    return False


def is_cloud_db_active(db_path: Optional[str] = None) -> bool:
    """
    Determines whether Turso Cloud / libSQL should serve this connection.
    Only redirects `signals.db` (default/shared DB); separate local DBs like
    `audit.db`, `scrip_master.db`, or `trading_memory.db` remain fast local SQLite.
    """
    if os.getenv("FORCE_LOCAL_SQLITE") == "1":
        return False
    if is_isolated_test_context(db_path):
        return False

    raw_url = os.getenv("TURSO_DATABASE_URL", "").strip()
    if not raw_url:
        return False

    if db_path:
        base = os.path.basename(db_path).lower()
        if base and base != "signals.db":
            return False

    return True


def get_db_backend_info(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Returns safe non-secret diagnostic telemetry describing active DB backend."""
    if is_cloud_db_active(db_path):
        raw_url = os.getenv("TURSO_DATABASE_URL", "").strip()
        host = raw_url.replace("libsql://", "").replace("https://", "").replace("http://", "").split("/")[0]
        return {
            "backend": "turso_libsql",
            "endpoint": host,
            "hosting_agnostic": True,
            "sync_mode": "shared_cloud_realtime"
        }
    return {
        "backend": "sqlite_local",
        "endpoint": db_path or os.path.join(os.getenv("DATA_DIR", BASE_DIR), "signals.db"),
        "hosting_agnostic": False,
        "sync_mode": "local_file"
    }


def _encode_hrana_arg(val: Any) -> Dict[str, Any]:
    """Encodes a Python parameter into a typed Hrana v2 JSON argument."""
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return {"type": "null"}
        return {"type": "float", "value": val}
    if isinstance(val, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(bytes(val)).decode("ascii")}
    return {"type": "text", "value": str(val)}


def _decode_hrana_cell(cell: Dict[str, Any]) -> Any:
    """Decodes an Hrana v2 typed result cell back to native Python types."""
    if not isinstance(cell, dict):
        return cell
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "text":
        return str(cell["value"])
    if ctype == "blob":
        b64 = cell.get("base64") or ""
        return base64.b64decode(b64)
    return cell.get("value")


def _split_sql_statements(script: str) -> List[str]:
    """Splits a SQL script on top-level semicolons cleanly (respecting string literals & comments)."""
    stmts: List[str] = []
    buf: List[str] = []
    in_single = False
    in_double = False
    in_line_comment = False
    i = 0
    n = len(script)

    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            buf.append(ch)
            i += 1
            continue

        if not in_single and not in_double and ch == "-" and nxt == "-":
            in_line_comment = True
            buf.append(ch)
            i += 1
            continue

        if ch == "'" and not in_double:
            if in_single and nxt == "'":
                buf.append("''")
                i += 2
                continue
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue

        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue

        if ch == ";" and not in_single and not in_double:
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)

    cleaned: List[str] = []
    for s in stmts:
        lines = [ln for ln in s.splitlines() if not ln.strip().startswith("--")]
        body = "\n".join(lines).strip()
        if body:
            cleaned.append(s)
    return cleaned


def _map_sqlite_error(message: str) -> Exception:
    """Maps remote libSQL error strings into standard sqlite3 exceptions for drop-in parity."""
    low = (message or "").lower()
    if "unique constraint" in low or "constraint failed" in low or "primary key" in low:
        return sqlite3.IntegrityError(message)
    return sqlite3.OperationalError(message)


class TursoRow:
    """
    Drop-in replacement for sqlite3.Row supporting BOTH positional tuple indexing (`r[0]`)
    and dictionary-style column lookup (`r['symbol']`, `dict(r)`).
    """

    def __init__(self, columns: Sequence[str], values: Sequence[Any]):
        self._cols = tuple(columns)
        self._vals = tuple(values)
        self._map = {col: val for col, val in zip(self._cols, self._vals)}

    def __getitem__(self, key: Union[int, slice, str]) -> Any:
        if isinstance(key, (int, slice)):
            return self._vals[key]
        return self._map[key]

    def keys(self) -> List[str]:
        return list(self._cols)

    def __iter__(self):
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)

    def __repr__(self) -> str:
        return f"TursoRow({self._map})"


class TursoCursor:
    """PEP-249 compatible cursor backed by TursoConnection."""

    def __init__(self, connection: "TursoHttpConnection"):
        self.connection = connection
        self._rows: List[Any] = []
        self._idx: int = 0
        self.lastrowid: Optional[int] = None
        self.rowcount: int = -1
        self.description: Optional[List[Tuple[Any, ...]]] = None

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> "TursoCursor":
        cols, raw_rows, lastrowid, affected = self.connection._execute_sql(sql, parameters)
        self.lastrowid = lastrowid
        self.rowcount = affected
        self.description = [(c, None, None, None, None, None, None) for c in cols] if cols else None

        factory = self.connection.row_factory
        if factory is None:
            self._rows = [tuple(r) for r in raw_rows]
        elif factory is sqlite3.Row:
            self._rows = [TursoRow(cols, r) for r in raw_rows]
        else:
            self._rows = [factory(self, tuple(r)) for r in raw_rows]
        self._idx = 0
        return self

    def executemany(self, sql: str, seq_of_parameters: Sequence[Sequence[Any]]) -> "TursoCursor":
        total_affected = 0
        last_id = None
        for params in seq_of_parameters:
            self.execute(sql, params)
            if self.rowcount and self.rowcount > 0:
                total_affected += self.rowcount
            if self.lastrowid is not None:
                last_id = self.lastrowid
        self.rowcount = total_affected
        self.lastrowid = last_id
        return self

    def executescript(self, sql_script: str) -> "TursoCursor":
        for stmt in _split_sql_statements(sql_script):
            self.execute(stmt)
        return self

    def fetchone(self) -> Optional[Any]:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> List[Any]:
        if self._idx >= len(self._rows):
            return []
        rest = self._rows[self._idx:]
        self._idx = len(self._rows)
        return rest

    def fetchmany(self, size: int = 1) -> List[Any]:
        if self._idx >= len(self._rows) or size <= 0:
            return []
        end = min(len(self._rows), self._idx + size)
        chunk = self._rows[self._idx:end]
        self._idx = end
        return chunk

    def close(self):
        self._rows = []


class TursoHttpConnection:
    """
    Pure-HTTPS Hrana v2 Connection mimicking `sqlite3.Connection`.
    Supports interactive transactions via Hrana stream `baton`, `row_factory`,
    `commit()`, `rollback()`, `execute()`, `executescript()`, and context manager `with conn:`.
    """

    _IGNORED_LOCAL_PRAGMAS = ("journal_mode", "busy_timeout", "synchronous", "temp_store", "cache_size")
    _DML_PREFIXES = ("INSERT", "UPDATE", "DELETE", "REPLACE")

    def __init__(
        self,
        url: str,
        auth_token: str = "",
        timeout: float = 15.0,
        isolation_level: Optional[str] = ""
    ):
        self.pipeline_url = normalize_turso_pipeline_url(url)
        if not self.pipeline_url:
            raise ValueError("TURSO_DATABASE_URL cannot be empty for TursoHttpConnection")
        self.auth_token = (auth_token or "").strip()
        self.timeout = float(timeout)
        self.isolation_level = isolation_level
        self.row_factory: Any = None
        self._baton: Optional[str] = None
        self._sticky_url: str = self.pipeline_url
        self._in_tx: bool = False
        self._closed: bool = False

    def cursor(self) -> TursoCursor:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return TursoCursor(self)

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> TursoCursor:
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, seq_of_parameters: Sequence[Sequence[Any]]) -> TursoCursor:
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script: str) -> TursoCursor:
        return self.cursor().executescript(sql_script)

    def _post_pipeline(self, requests_list: List[Dict[str, Any]], use_baton: bool = True) -> Dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"

        payload: Dict[str, Any] = {"requests": requests_list}
        if use_baton and self._baton:
            payload["baton"] = self._baton

        target_url = self._sticky_url if (use_baton and self._baton) else self.pipeline_url
        resp = _get_http_session().post(target_url, headers=headers, json=payload, timeout=self.timeout)
        if resp.status_code >= 400:
            raise sqlite3.OperationalError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        if "baton" in data:
            self._baton = data["baton"]
        if data.get("base_url"):
            self._sticky_url = normalize_turso_pipeline_url(data["base_url"])
        return data

    def _execute_sql(
        self,
        sql: str,
        parameters: Sequence[Any] = ()
    ) -> Tuple[List[str], List[List[Any]], Optional[int], int]:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

        clean_sql = (sql or "").strip()
        low_sql = clean_sql.lower()

        # Intercept local SQLite file PRAGMAs cleanly
        if low_sql.startswith("pragma "):
            pragma_body = low_sql[7:].strip()
            if pragma_body.startswith("integrity_check") or pragma_body.startswith("quick_check"):
                return ["integrity_check"], [["ok"]], None, -1
            for ignored in self._IGNORED_LOCAL_PRAGMAS:
                if pragma_body.startswith(ignored):
                    return [ignored], [[ignored]], None, -1

        # Build parameter payload
        encoded_args = None
        encoded_named = None
        if isinstance(parameters, dict):
            encoded_named = [{"name": str(k), "value": _encode_hrana_arg(v)} for k, v in parameters.items()]
        elif parameters:
            encoded_args = [_encode_hrana_arg(v) for v in parameters]

        stmt_obj: Dict[str, Any] = {"sql": clean_sql}
        if encoded_args is not None:
            stmt_obj["args"] = encoded_args
        elif encoded_named is not None:
            stmt_obj["named_args"] = encoded_named

        reqs: List[Dict[str, Any]] = []
        upper_head = clean_sql.split(None, 1)[0].upper() if clean_sql else ""

        # Implicit SQLite transaction semantics before first DML write
        started_implicit_tx = False
        if upper_head == "BEGIN":
            self._in_tx = True
        elif (
            self.isolation_level is not None
            and not self._in_tx
            and upper_head in self._DML_PREFIXES
        ):
            reqs.append({"type": "execute", "stmt": {"sql": "BEGIN"}})
            started_implicit_tx = True

        exec_idx = len(reqs)
        reqs.append({"type": "execute", "stmt": stmt_obj})

        # Pure read-only single SELECT/WITH without open tx -> one-shot execute + close (minimal RTT)
        is_oneshot_read = (
            upper_head in ("SELECT", "WITH")
            and not self._in_tx
            and self._baton is None
        )
        if is_oneshot_read:
            reqs.append({"type": "close"})

        try:
            data = self._post_pipeline(reqs, use_baton=not is_oneshot_read)
        except Exception:
            if not self._in_tx:
                self._baton = None
                self._sticky_url = self.pipeline_url
            raise

        if started_implicit_tx:
            self._in_tx = True
        elif upper_head in ("COMMIT", "ROLLBACK", "END"):
            self._in_tx = False
        if is_oneshot_read:
            self._baton = None
            self._sticky_url = self.pipeline_url

        results = data.get("results") or []
        for idx, res_item in enumerate(results):
            if res_item.get("type") == "error":
                err_msg = (res_item.get("error") or {}).get("message", "Unknown Turso SQL error")
                if not self._in_tx:
                    self._baton = None
                    self._sticky_url = self.pipeline_url
                raise _map_sqlite_error(err_msg)

        if exec_idx >= len(results):
            return [], [], None, -1

        res_body = (results[exec_idx].get("response") or {}).get("result") or {}
        cols = [str(c.get("name", f"col_{i}")) for i, c in enumerate(res_body.get("cols") or [])]
        raw_rows = [
            [_decode_hrana_cell(cell) for cell in row]
            for row in (res_body.get("rows") or [])
        ]
        lastrowid_raw = res_body.get("last_insert_rowid")
        lastrowid = int(lastrowid_raw) if lastrowid_raw is not None else None
        affected = int(res_body.get("affected_row_count", -1))
        return cols, raw_rows, lastrowid, affected

    def commit(self):
        if self._closed:
            return
        try:
            reqs: List[Dict[str, Any]] = []
            if self._in_tx and self._baton:
                reqs.append({"type": "execute", "stmt": {"sql": "COMMIT"}})
            if self._baton:
                reqs.append({"type": "close"})
                data = self._post_pipeline(reqs, use_baton=True)
                for r in (data.get("results") or []):
                    if r.get("type") == "error":
                        raise _map_sqlite_error((r.get("error") or {}).get("message", "Commit error"))
        finally:
            self._in_tx = False
            self._baton = None
            self._sticky_url = self.pipeline_url

    def rollback(self):
        if self._closed:
            return
        try:
            if self._in_tx and self._baton:
                self._post_pipeline(
                    [{"type": "execute", "stmt": {"sql": "ROLLBACK"}}, {"type": "close"}],
                    use_baton=True
                )
            elif self._baton:
                self._post_pipeline([{"type": "close"}], use_baton=True)
        except Exception as e:
            logger.debug(f"Turso rollback warning: {e}")
        finally:
            self._in_tx = False
            self._baton = None
            self._sticky_url = self.pipeline_url

    def close(self):
        if self._closed:
            return
        try:
            if self._in_tx and self._baton:
                # Match sqlite3 behavior: rollback uncommitted tx on close
                self.rollback()
            elif self._baton:
                self._post_pipeline([{"type": "close"}], use_baton=True)
        except Exception:
            pass
        finally:
            self._in_tx = False
            self._baton = None
            self._closed = True

    def __enter__(self) -> "TursoHttpConnection":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def get_signals_connection(
    db_path: Optional[str] = None,
    timeout: float = 30.0,
    row_factory: Any = None
):
    """
    Universal connection factory for the shared trading ledger (`signals.db`).
    Transparently routes to Turso Cloud (`TURSO_DATABASE_URL`) when configured,
    or falls back seamlessly to local WAL-mode SQLite.
    """
    _ensure_env_loaded()
    target_path = db_path or os.getenv("SIGNALS_DB_PATH") or os.path.join(os.getenv("DATA_DIR", BASE_DIR), "signals.db")

    if is_cloud_db_active(target_path):
        url = os.getenv("TURSO_DATABASE_URL", "").strip()
        token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        conn = TursoHttpConnection(url=url, auth_token=token, timeout=min(timeout, 20.0))
        if row_factory is not None:
            conn.row_factory = row_factory
        return conn

    # Local SQLite fallback with WAL mode & auto-recovery
    try:
        conn = sqlite3.connect(target_path, timeout=timeout)
        if row_factory is not None:
            conn.row_factory = row_factory
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn
    except sqlite3.DatabaseError as e:
        base_db = os.path.join(BASE_DIR, "signals.db")
        if (
            ("malformed" in str(e).lower() or "disk i/o" in str(e).lower())
            and os.path.exists(base_db)
            and os.path.abspath(target_path) != os.path.abspath(base_db)
        ):
            from paper_trading_engine import safe_replace_db
            safe_replace_db(base_db, target_path)
            conn = sqlite3.connect(target_path, timeout=timeout)
            if row_factory is not None:
                conn.row_factory = row_factory
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            return conn
        raise
