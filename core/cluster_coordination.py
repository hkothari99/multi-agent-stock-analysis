"""
Distributed Node Coordination & Scanner Leader Lease (`core/cluster_coordination.py`)
====================================================================================
Ensures multi-host deployments (Laptop + Embarko + Render/Railway/VPS) NEVER trigger
duplicate Telegram alerts, double-entries, or feed races against the shared Cloud DB.

Priority Rules:
  - `PRIMARY_ANGEL` (node with active Angel One SmartAPI credentials) holds priority
    and automatically takes leadership whenever online.
  - `CLOUD_STANDBY` (cloud container without Angel One keys) automatically steps in
    as leader if the primary lease expires (>4 min TTL), providing seamless 24/7 failover.
  - Daily bells & exit alerts use atomic `system_state` keys (`claim_daily_event_once`)
    so each notification dispatches strictly once across the entire cluster.
"""

import os
import socket
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Tuple
from core.db_adapter import get_signals_connection, is_cloud_db_active

logger = logging.getLogger("cluster_coordination")


def _is_cloud_container_env() -> bool:
    """Detects headless/cloud container hosts (Embarko, Fly.io, Render, Railway, Cloud Run)."""
    if os.path.exists("/.dockerenv") or (os.name != "nt" and os.path.isdir("/data")):
        return True
    return any(
        os.getenv(k, "").strip()
        for k in ("CRON_SECRET", "FLY_APP_NAME", "RENDER", "RAILWAY_ENVIRONMENT", "K_SERVICE", "DYNO", "DATA_DIR")
    )


def get_node_identity() -> Tuple[str, str]:
    """Returns (node_id, node_role) for this running process."""
    explicit_role = os.getenv("NODE_ROLE", "").strip().upper()
    has_angel = bool(os.getenv("ANGEL_API_KEY", "").strip() and os.getenv("ANGEL_CLIENT_CODE", "").strip())
    if explicit_role in ("PRIMARY_ANGEL", "CLOUD_STANDBY"):
        role = explicit_role
    elif _is_cloud_container_env():
        role = "CLOUD_STANDBY"
    else:
        role = "PRIMARY_ANGEL" if has_angel else "CLOUD_STANDBY"
    host = socket.gethostname()[:32]
    node_id = f"{role}:{host}:{os.getpid()}"
    return node_id, role


def acquire_scanner_lease(ttl_seconds: int = 240) -> Dict[str, Any]:
    """
    Attempts to acquire or renew the exclusive cluster scanner lease.
    Returns {"acquired": bool, "leader_id": str, "leader_role": str, "reason": str}.
    """
    node_id, node_role = get_node_identity()
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    exp_iso = (now_utc + timedelta(seconds=ttl_seconds)).isoformat()

    # Single-host local SQLite never needs remote lease contention
    if not is_cloud_db_active():
        return {"acquired": True, "leader_id": node_id, "leader_role": node_role, "reason": "Local single-node mode"}

    conn = None
    try:
        conn = get_signals_connection()
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS system_state (
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
        )
        """)
        cur.execute("""
        SELECT key, value FROM system_state
        WHERE key IN ('scanner_lease_owner', 'scanner_lease_role', 'scanner_lease_expires_at')
        """)
        kv = {r[0]: r[1] for r in cur.fetchall()}
        cur_owner = kv.get("scanner_lease_owner")
        cur_role = kv.get("scanner_lease_role")
        cur_exp_str = kv.get("scanner_lease_expires_at")

        lease_expired = True
        if cur_exp_str:
            try:
                exp_dt = datetime.fromisoformat(cur_exp_str.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                lease_expired = (exp_dt <= now_utc)
            except Exception:
                lease_expired = True

        can_take = (
            not cur_owner
            or lease_expired
            or cur_owner == node_id
            or (node_role == "PRIMARY_ANGEL" and cur_role == "CLOUD_STANDBY")
        )

        if can_take:
            for k, v in (
                ("scanner_lease_owner", node_id),
                ("scanner_lease_role", node_role),
                ("scanner_lease_expires_at", exp_iso),
            ):
                cur.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (k, v, now_iso)
                )
            conn.commit()
            return {
                "acquired": True,
                "leader_id": node_id,
                "leader_role": node_role,
                "reason": "Preempted standby" if (cur_owner and cur_owner != node_id and not lease_expired) else "Lease held"
            }

        return {
            "acquired": False,
            "leader_id": cur_owner,
            "leader_role": cur_role or "UNKNOWN",
            "reason": f"Standby deferred to active leader {cur_owner}"
        }
    except Exception as e:
        logger.debug(f"Scanner lease check warning: {e}")
        # Fail-open only for PRIMARY_ANGEL; fail-closed for CLOUD_STANDBY during transient DB errors
        if node_role == "PRIMARY_ANGEL":
            return {"acquired": True, "leader_id": node_id, "leader_role": node_role, "reason": "Primary fail-open fallback"}
        return {"acquired": False, "leader_id": "UNKNOWN", "leader_role": "UNKNOWN", "reason": "Standby deferred on DB error"}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def claim_daily_event_once(event_key: str) -> bool:
    """
    Atomically claims a one-time daily event key (e.g. '2026-11-30_open_bell')
    across all hosts sharing the cloud database.
    Returns True if THIS node claimed it first, False if already sent today.
    """
    if not is_cloud_db_active():
        return True

    node_id, node_role = get_node_identity()
    state_key = f"cluster_event_{event_key}"
    now_iso = datetime.now(timezone.utc).isoformat()
    conn = None
    try:
        conn = get_signals_connection()
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS system_state (
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
        )
        """)
        cur.execute("SELECT value FROM system_state WHERE key = ?", (state_key,))
        if cur.fetchone():
            return False
        cur.execute(
            "INSERT OR IGNORE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
            (state_key, node_id, now_iso)
        )
        changed = getattr(cur, "rowcount", 1)
        conn.commit()
        return changed != 0
    except Exception as e:
        logger.debug(f"Cluster event claim fallback for {event_key}: {e}")
        return node_role == "PRIMARY_ANGEL"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
