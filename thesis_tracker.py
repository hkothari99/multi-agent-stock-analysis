"""
Structured Investment Thesis Ledger with Automated NIFTY 50 Horizon Audits.
===========================================================================
Adapted cleanly from HKUDS/Vibe-Trading (`agent/src/memory/theses.py`) for
Indian Equities (NSE/BSE), backed by SQLite/Turso cloud persistence so
investment theses survive restarts across laptop and Embarko cloud nodes.

Core Invariants:
  1. Entry price and NIFTY 50 entry benchmark are always market-fetched / caller-verified,
     never invented from memory.
  2. Every thesis stores an explicit `invalidation_trigger` (price floor, Risk-Officer veto,
     or setup breakdown condition).
  3. Fixed horizons (7D, 30D, 90D, 180D) measure absolute return, NIFTY 50 return, and
     excess alpha (%) strictly on closes on or before evaluation date.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger("thesis_tracker")


def _ensure_theses_table(conn) -> None:
    conn.execute("""
    CREATE TABLE IF NOT EXISTS investment_theses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        symbol TEXT NOT NULL,
        decision TEXT NOT NULL DEFAULT 'BUY',
        confidence INTEGER NOT NULL DEFAULT 8,
        source_agent TEXT NOT NULL DEFAULT 'TradingAgents',
        sector_name TEXT,
        thesis_summary TEXT NOT NULL,
        invalidation_trigger TEXT NOT NULL,
        entry_price REAL NOT NULL,
        stop_loss REAL,
        target_1 REAL,
        nifty_entry_price REAL,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        last_price REAL,
        last_nifty_price REAL,
        stock_return_pct REAL DEFAULT 0.0,
        nifty_return_pct REAL DEFAULT 0.0,
        excess_alpha_pct REAL DEFAULT 0.0,
        reviews_json TEXT DEFAULT '{}',
        last_evaluated_at TEXT,
        closed_at TEXT,
        close_reason TEXT
    )
    """)
    conn.commit()


def _fetch_verified_close(symbol: str) -> Optional[float]:
    """Fetch latest verified Close/LTP using Angel One primary with NSE fallback."""
    clean = symbol.strip().upper()
    if not clean.endswith((".NS", ".BO")) and not clean.startswith("^"):
        clean = f"{clean}.NS"
    try:
        from angel_data_client import fetch_ohlcv_angel_first
        df = fetch_ohlcv_angel_first(clean, days=15)
        if df is not None and not df.empty and "Close" in df:
            val = float(df["Close"].squeeze().dropna().iloc[-1])
            if math.isfinite(val) and val > 0:
                return round(val, 2)
    except Exception as e:
        logger.debug(f"Verified price fetch failed for {symbol}: {e}")
    return None


def record_investment_thesis(
    *,
    symbol: str,
    thesis_summary: str,
    invalidation_trigger: str,
    decision: str = "BUY",
    confidence: int = 8,
    source_agent: str = "TradingAgents",
    sector_name: str = "",
    entry_price: Optional[float] = None,
    stop_loss: Optional[float] = None,
    target_1: Optional[float] = None,
    nifty_entry_price: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Create or return an existing active thesis for `symbol` with verified prices.
    Avoids duplicate spam when the same active symbol thesis is logged within 24 hours.
    """
    from paper_trading_engine import get_db_connection

    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    if not clean_sym:
        raise ValueError("symbol is required")
    if not thesis_summary or not thesis_summary.strip():
        raise ValueError("thesis_summary is required")
    if not invalidation_trigger or not invalidation_trigger.strip():
        raise ValueError("invalidation_trigger is required")

    verified_entry = float(entry_price) if entry_price and float(entry_price) > 0 else _fetch_verified_close(clean_sym)
    if not verified_entry or verified_entry <= 0:
        raise ValueError(f"Could not verify market entry price for {clean_sym}")

    verified_nifty = (
        float(nifty_entry_price)
        if nifty_entry_price and float(nifty_entry_price) > 0
        else _fetch_verified_close("^NSEI")
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    _ensure_theses_table(conn)

    # Deduplicate same active symbol/decision if already active
    existing = conn.execute(
        "SELECT id, created_at, entry_price, nifty_entry_price FROM investment_theses "
        "WHERE symbol = ? AND status = 'ACTIVE' ORDER BY id DESC LIMIT 1",
        (clean_sym,),
    ).fetchone()
    if existing:
        conn.close()
        return {
            "status": "existing_active",
            "id": existing[0],
            "symbol": clean_sym,
            "created_at": existing[1],
            "entry_price": existing[2],
            "nifty_entry_price": existing[3],
        }

    cur = conn.execute(
        """
        INSERT INTO investment_theses (
            created_at, symbol, decision, confidence, source_agent, sector_name,
            thesis_summary, invalidation_trigger, entry_price, stop_loss, target_1,
            nifty_entry_price, status, last_price, last_nifty_price,
            stock_return_pct, nifty_return_pct, excess_alpha_pct, reviews_json, last_evaluated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, 0.0, 0.0, 0.0, '{}', ?)
        """,
        (
            now_iso,
            clean_sym,
            decision.upper().strip(),
            int(max(1, min(10, confidence))),
            source_agent,
            sector_name or "NSE",
            thesis_summary.strip(),
            invalidation_trigger.strip(),
            round(verified_entry, 2),
            round(float(stop_loss), 2) if stop_loss else None,
            round(float(target_1), 2) if target_1 else None,
            round(verified_nifty, 2) if verified_nifty else None,
            round(verified_entry, 2),
            round(verified_nifty, 2) if verified_nifty else None,
            now_iso,
        ),
    )
    thesis_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {
        "status": "created",
        "id": thesis_id,
        "symbol": clean_sym,
        "decision": decision.upper().strip(),
        "entry_price": round(verified_entry, 2),
        "nifty_entry_price": round(verified_nifty, 2) if verified_nifty else None,
        "created_at": now_iso,
    }


def evaluate_all_theses(price_overrides: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """
    Evaluate all ACTIVE theses against current market prices & NIFTY 50,
    stamping fixed-horizon reviews (7D, 30D, 90D, 180D) and invalidation/target triggers.
    """
    from paper_trading_engine import get_db_connection

    overrides = {k.upper().replace(".NS", ""): float(v) for k, v in (price_overrides or {}).items()}
    conn = get_db_connection()
    _ensure_theses_table(conn)
    rows = conn.execute(
        "SELECT id, created_at, symbol, decision, entry_price, stop_loss, target_1, "
        "nifty_entry_price, reviews_json FROM investment_theses WHERE status = 'ACTIVE'"
    ).fetchall()

    if not rows:
        conn.close()
        return {"evaluated": 0, "invalidated": 0, "targets_met": 0}

    nifty_now = overrides.get("^NSEI") or _fetch_verified_close("^NSEI")
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    evaluated = 0
    invalidated = 0
    targets_met = 0
    price_cache: Dict[str, Optional[float]] = {}

    for row in rows:
        tid, created_str, sym, decision, entry_px, sl_px, t1_px, nifty_entry, rev_raw = row
        sym_clean = str(sym).upper().replace(".NS", "")
        if sym_clean not in price_cache:
            price_cache[sym_clean] = overrides.get(sym_clean) or _fetch_verified_close(sym_clean)
        cur_px = price_cache[sym_clean]
        if not cur_px or not entry_px or entry_px <= 0:
            continue

        # Signed direction (BUY expects price up; AVOID expects outperformance of staying out or short-proxy drop)
        raw_ret = ((cur_px - entry_px) / entry_px) * 100.0
        stock_ret = -raw_ret if decision == "AVOID" else raw_ret
        nifty_ret = (
            ((nifty_now - nifty_entry) / nifty_entry) * 100.0
            if (nifty_now and nifty_entry and nifty_entry > 0)
            else 0.0
        )
        alpha = stock_ret - nifty_ret

        try:
            created_dt = datetime.fromisoformat(str(created_str).replace("Z", "+00:00"))
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
        except Exception:
            created_dt = now
        age_days = max(0, (now - created_dt).days)

        try:
            reviews = json.loads(rev_raw) if rev_raw else {}
        except Exception:
            reviews = {}

        for label, min_days in (("7D", 7), ("1M", 30), ("3M", 90), ("6M", 180)):
            if age_days >= min_days and label not in reviews:
                reviews[label] = {
                    "as_of": now_iso[:10],
                    "price": round(cur_px, 2),
                    "stock_return_pct": round(stock_ret, 2),
                    "nifty_return_pct": round(nifty_ret, 2),
                    "excess_alpha_pct": round(alpha, 2),
                }

        new_status = "ACTIVE"
        close_reason = None
        closed_at = None
        if decision == "BUY":
            if sl_px and cur_px <= sl_px:
                new_status = "INVALIDATED"
                close_reason = f"Stop-Loss invalidation hit at ₹{cur_px:,.2f} (<= ₹{sl_px:,.2f})"
                closed_at = now_iso
                invalidated += 1
            elif t1_px and cur_px >= t1_px:
                new_status = "TARGET_MET"
                close_reason = f"Target-1 achieved at ₹{cur_px:,.2f} (>= ₹{t1_px:,.2f})"
                closed_at = now_iso
                targets_met += 1

        conn.execute(
            """
            UPDATE investment_theses
            SET status = ?, last_price = ?, last_nifty_price = ?,
                stock_return_pct = ?, nifty_return_pct = ?, excess_alpha_pct = ?,
                reviews_json = ?, last_evaluated_at = ?, closed_at = COALESCE(?, closed_at),
                close_reason = COALESCE(?, close_reason)
            WHERE id = ?
            """,
            (
                new_status,
                round(cur_px, 2),
                round(nifty_now, 2) if nifty_now else None,
                round(stock_ret, 2),
                round(nifty_ret, 2),
                round(alpha, 2),
                json.dumps(reviews),
                now_iso,
                closed_at,
                close_reason,
                tid,
            ),
        )
        evaluated += 1

    conn.commit()
    conn.close()
    return {"evaluated": evaluated, "invalidated": invalidated, "targets_met": targets_met}


def list_theses(limit: int = 50) -> Dict[str, Any]:
    """List investment theses with summary alpha scorecard vs NIFTY 50."""
    from paper_trading_engine import get_db_connection

    conn = get_db_connection()
    _ensure_theses_table(conn)
    rows = conn.execute(
        "SELECT id, created_at, symbol, decision, confidence, source_agent, sector_name, "
        "thesis_summary, invalidation_trigger, entry_price, stop_loss, target_1, nifty_entry_price, "
        "status, last_price, last_nifty_price, stock_return_pct, nifty_return_pct, excess_alpha_pct, "
        "reviews_json, last_evaluated_at, closed_at, close_reason "
        "FROM investment_theses ORDER BY id DESC LIMIT ?",
        (int(limit),),
    ).fetchall()
    conn.close()

    now = datetime.now(timezone.utc)
    items: List[Dict[str, Any]] = []
    alphas: List[float] = []
    beating_nifty = 0

    for r in rows:
        try:
            created_dt = datetime.fromisoformat(str(r[1]).replace("Z", "+00:00"))
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
        except Exception:
            created_dt = now
        age_days = max(0, (now - created_dt).days)
        try:
            reviews = json.loads(r[19]) if r[19] else {}
        except Exception:
            reviews = {}
        alpha = float(r[18] or 0.0)
        alphas.append(alpha)
        if alpha > 0:
            beating_nifty += 1

        items.append({
            "id": r[0],
            "created_at": r[1],
            "age_days": age_days,
            "stale": (r[13] == "ACTIVE" and age_days >= 30),
            "symbol": r[2],
            "decision": r[3],
            "confidence": r[4],
            "source_agent": r[5],
            "sector_name": r[6],
            "thesis_summary": r[7],
            "invalidation_trigger": r[8],
            "entry_price": r[9],
            "stop_loss": r[10],
            "target_1": r[11],
            "nifty_entry_price": r[12],
            "status": r[13],
            "last_price": r[14],
            "last_nifty_price": r[15],
            "stock_return_pct": round(float(r[16] or 0.0), 2),
            "nifty_return_pct": round(float(r[17] or 0.0), 2),
            "excess_alpha_pct": round(alpha, 2),
            "reviews": reviews,
            "last_evaluated_at": r[20],
            "closed_at": r[21],
            "close_reason": r[22],
        })

    total = len(items)
    return {
        "status": "ok",
        "summary": {
            "total_theses": total,
            "active_count": sum(1 for x in items if x["status"] == "ACTIVE"),
            "targets_met_count": sum(1 for x in items if x["status"] == "TARGET_MET"),
            "invalidated_count": sum(1 for x in items if x["status"] == "INVALIDATED"),
            "beating_nifty_count": beating_nifty,
            "beat_rate_pct": round((beating_nifty / total) * 100.0, 1) if total > 0 else 0.0,
            "avg_excess_alpha_pct": round(sum(alphas) / total, 2) if total > 0 else 0.0,
        },
        "theses": items,
    }


def close_thesis(thesis_id: int, reason: str = "Manually closed") -> bool:
    from paper_trading_engine import get_db_connection

    conn = get_db_connection()
    _ensure_theses_table(conn)
    now_iso = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        "UPDATE investment_theses SET status = 'CLOSED', closed_at = ?, close_reason = ? WHERE id = ?",
        (now_iso, reason, int(thesis_id)),
    )
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed
