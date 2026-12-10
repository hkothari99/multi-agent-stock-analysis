"""
Dedicated Single-Purpose Sector Momentum Agent (`sector_momentum_agent.py`)
===========================================================================
Single Mandate:
    Check which NSE sectors are currently going up (using live NSE `/api/allIndices`
    intraday change + advance/decline breadth paired with Mansfield Relative Strength
    from `sector_rotation.py`), and pass this structured sector signal to all
    downstream agents (Scout, Analysts, Bull/Bear, Trader, Risk Team, Judge, Messenger).

Non-goal:
    Does NOT score individual stocks' fundamentals or place orders. Strictly owns
    real-time Sector Direction Intelligence and agent-to-agent handoff.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from nse_market_feed import fetch_nse_all_sectoral_indices, fetch_nse_sector_gainers
from sector_rotation import (
    SECTOR_UNIVERSE,
    STOCK_TO_SECTOR,
    get_sector_for_symbol,
    get_sector_rotation_heatmap,
)

logger = logging.getLogger("sector_momentum_agent")

_SECTOR_TO_LEADERS: Dict[str, List[str]] = {}
for _sym, _sec in STOCK_TO_SECTOR.items():
    _SECTOR_TO_LEADERS.setdefault(_sec, []).append(f"{_sym}.NS")

# Canonicalizes NSE index names to `sector_rotation.SECTOR_UNIVERSE` keys
NSE_INDEX_ALIASES: Dict[str, str] = {
    "NIFTY FINANCIAL SERVICES": "NIFTY FIN SERVICE",
    "NIFTY FINANCIAL SERVICES 25/50": "NIFTY FIN SERVICE",
    "NIFTY INFRASTRUCTURE": "NIFTY INFRA",
    "NIFTY PRIVATE BANK": "NIFTY BANK",
    "NIFTY OIL & GAS": "NIFTY ENERGY",
    "NIFTY HEALTHCARE INDEX": "NIFTY PHARMA",
    "NIFTY500 HEALTHCARE": "NIFTY PHARMA",
    "NIFTY REITS & REALTY": "NIFTY REALTY",
    "NIFTY CONSUMER DURABLES": "NIFTY FMCG",
}

_SECTOR_KEYWORD_TO_CANON: Dict[str, str] = {
    "bank": "NIFTY BANK",
    "psu": "NIFTY PSU BANK",
    "it": "NIFTY IT",
    "tech": "NIFTY IT",
    "software": "NIFTY IT",
    "pharma": "NIFTY PHARMA",
    "health": "NIFTY PHARMA",
    "auto": "NIFTY AUTO",
    "metal": "NIFTY METAL",
    "fmcg": "NIFTY FMCG",
    "consumer": "NIFTY FMCG",
    "realty": "NIFTY REALTY",
    "real estate": "NIFTY REALTY",
    "energy": "NIFTY ENERGY",
    "power": "NIFTY ENERGY",
    "oil": "NIFTY ENERGY",
    "infra": "NIFTY INFRA",
    "defence": "NIFTY INFRA",
    "fin": "NIFTY FIN SERVICE",
    "nbfc": "NIFTY FIN SERVICE",
    "media": "NIFTY MEDIA",
}


def canonicalize_sector_name(raw_name: Optional[str]) -> str:
    """Normalizes NSE index titles or company profile sectors to canonical sector keys."""
    if not raw_name:
        return "BROAD MARKET"
    upper = str(raw_name).strip().upper()
    if upper in SECTOR_UNIVERSE:
        return upper
    if upper in NSE_INDEX_ALIASES:
        return NSE_INDEX_ALIASES[upper]
    lower = upper.lower()
    for kw, target in _SECTOR_KEYWORD_TO_CANON.items():
        if kw in lower:
            return target
    return upper


def _classify_sector(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Computes composite upward-momentum score & GOING_UP / NEUTRAL / GOING_DOWN label."""
    day_chg = float(entry.get("percent_change", 0.0) or 0.0)
    week_chg = float(entry.get("week_change_pct", 0.0) or 0.0)
    adv = int(entry.get("advances", 0) or 0)
    dec = int(entry.get("declines", 0) or 0)
    unch = int(entry.get("unchanged", 0) or 0)
    total = adv + dec + unch
    breadth_pct = float(entry.get("breadth_pct", 0.0) or (round((adv / total) * 100.0, 1) if total > 0 else 50.0))

    mrs = float(entry.get("mansfield_rs", 0.0) or 0.0)
    dmrs = float(entry.get("dmrs_velocity", 0.0) or 0.0)
    quad = str(entry.get("quadrant", "NEUTRAL") or "NEUTRAL").upper()

    momentum_score = round(
        (day_chg * 14.0)
        + ((breadth_pct - 50.0) * 0.45)
        + (week_chg * 3.5)
        + (mrs * 5.0)
        + (dmrs * 3.5),
        2,
    )

    is_going_up = bool(
        (day_chg >= 0.15 and (total == 0 or breadth_pct >= 45.0))
        or (day_chg > 0.0 and breadth_pct >= 55.0)
        or (
            quad in ("LEADING", "IMPROVING")
            and week_chg > 0.0
            and day_chg > -1.0
            and (total == 0 or breadth_pct >= 40.0 or dmrs > 0.0)
        )
        or (quad == "LEADING" and mrs >= 1.5 and dmrs >= 0.0 and day_chg > -1.1)
    )

    is_going_down = bool(
        not is_going_up
        and (
            (quad == "LAGGING" and day_chg <= 0.0)
            or (day_chg <= -0.6 and (total == 0 or breadth_pct < 45.0))
            or (day_chg < -0.25 and week_chg < -0.5 and breadth_pct < 40.0)
        )
    )

    status = "GOING_UP" if is_going_up else ("GOING_DOWN" if is_going_down else "NEUTRAL")
    reason_parts = [f"Intraday {day_chg:+.2f}%", f"1W {week_chg:+.2f}%"]
    if total > 0:
        reason_parts.append(f"Breadth {adv}A/{dec}D ({breadth_pct:.0f}%)")
    if quad != "NEUTRAL" or mrs != 0.0:
        reason_parts.append(f"{quad} MRS {mrs:+.2f}%")

    enriched = dict(entry)
    enriched.update({
        "breadth_pct": round(breadth_pct, 1),
        "momentum_score": momentum_score,
        "sector_going_up": is_going_up,
        "status": status,
        "reason": " | ".join(reason_parts),
    })
    return enriched


class SectorMomentumAgent:
    """
    Single-responsibility agent that answers ONE question:
    "Which NSE sectors are going up right now?"
    and hands that brief to Scout, Analysts, Bull/Bear, Trader, Risk Team, Judge & Messenger.
    """

    AGENT_NAME = "Sector Radar"

    def run(
        self,
        force_refresh: bool = False,
        live_sectoral_indices: Optional[List[Dict[str, Any]]] = None,
        sector_rotation_data: Optional[Dict[str, Any]] = None,
        include_tickers: bool = True,
        max_rising_tickers: int = 16,
    ) -> Dict[str, Any]:
        """Executes single-purpose sector scan and returns structured Sector Brief."""
        started = time.time()

        live_rows = live_sectoral_indices
        if live_rows is None:
            try:
                live_rows = fetch_nse_all_sectoral_indices(force_refresh=force_refresh)
            except Exception as e:
                logger.warning(f"NSE sectoral feed fetch failed in SectorMomentumAgent: {e}")
                live_rows = []

        rot_data = sector_rotation_data
        if rot_data is None:
            try:
                rot_data = get_sector_rotation_heatmap(force_refresh=force_refresh)
            except Exception as e:
                logger.warning(f"Sector rotation fetch failed in SectorMomentumAgent: {e}")
                rot_data = {"sectors": []}

        # Index Mansfield RS rows by canonical sector name
        rot_by_name: Dict[str, Dict[str, Any]] = {}
        for r in (rot_data or {}).get("sectors", []):
            cname = canonicalize_sector_name(r.get("name"))
            rot_by_name[cname] = r

        merged_by_name: Dict[str, Dict[str, Any]] = {}
        for row in live_rows or []:
            raw_idx = str(row.get("index", "")).strip().upper()
            cname = canonicalize_sector_name(raw_idx)
            rot = rot_by_name.get(cname, {})

            # Keep primary tracked index if both parent & sub-index map to same canonical sector
            existing = merged_by_name.get(cname)
            if existing and existing.get("nse_index") in SECTOR_UNIVERSE:
                continue

            merged_by_name[cname] = {
                "sector": cname,
                "nse_index": raw_idx,
                "last": float(row.get("last", 0.0) or 0.0),
                "percent_change": float(row.get("percent_change", 0.0) or 0.0),
                "week_change_pct": float(row.get("week_change_pct", rot.get("change_5d_pct", 0.0)) or 0.0),
                "month_change_pct": float(row.get("month_change_pct", 0.0) or 0.0),
                "advances": int(row.get("advances", 0) or 0),
                "declines": int(row.get("declines", 0) or 0),
                "unchanged": int(row.get("unchanged", 0) or 0),
                "breadth_pct": float(row.get("breadth_pct", 0.0) or 0.0),
                "mansfield_rs": float(rot.get("mansfield_rs", 0.0) or 0.0),
                "dmrs_velocity": float(rot.get("dmrs_velocity", 0.0) or 0.0),
                "quadrant": str(rot.get("quadrant", "NEUTRAL") or "NEUTRAL"),
                "source": row.get("source", "NSE_ALL_INDICES"),
            }

        # Include any sector present in Mansfield RS heatmap even if missing from NSE feed
        for cname, rot in rot_by_name.items():
            if cname not in merged_by_name:
                chg_5d = float(rot.get("change_5d_pct", 0.0) or 0.0)
                merged_by_name[cname] = {
                    "sector": cname,
                    "nse_index": cname,
                    "last": 0.0,
                    "percent_change": 0.0,
                    "week_change_pct": chg_5d,
                    "month_change_pct": 0.0,
                    "advances": 0,
                    "declines": 0,
                    "unchanged": 0,
                    "breadth_pct": 55.0 if rot.get("quadrant") in ("LEADING", "IMPROVING") else 45.0,
                    "mansfield_rs": float(rot.get("mansfield_rs", 0.0) or 0.0),
                    "dmrs_velocity": float(rot.get("dmrs_velocity", 0.0) or 0.0),
                    "quadrant": str(rot.get("quadrant", "NEUTRAL") or "NEUTRAL"),
                    "source": "MANSFIELD_RS_FALLBACK",
                }

        classified = [_classify_sector(v) for v in merged_by_name.values()]
        classified.sort(key=lambda x: (1 if x["sector_going_up"] else 0, x["momentum_score"]), reverse=True)

        rising_sectors = [s for s in classified if s["sector_going_up"]]
        falling_sectors = [s for s in classified if s["status"] == "GOING_DOWN"]
        neutral_sectors = [s for s in classified if s["status"] == "NEUTRAL"]
        top_rising = rising_sectors[0] if rising_sectors else (classified[0] if classified else None)

        # Gather rising-sector tickers to feed Scout agent directly
        rising_tickers: List[str] = []
        if include_tickers and rising_sectors:
            seen_t = set()
            for rs in rising_sectors[:4]:
                # 1. Try live NSE constituent gainers first (stock-nse-india fallback chain)
                try:
                    live_gainers = fetch_nse_sector_gainers(rs.get("nse_index", rs["sector"]), limit=4, force_refresh=force_refresh)
                except Exception:
                    live_gainers = []
                for g in live_gainers:
                    tk = g.get("nse_ticker")
                    if tk and tk not in seen_t:
                        seen_t.add(tk)
                        rising_tickers.append(tk)
                # 2. Fill from mapped NSE sector leaders
                for tk in _SECTOR_TO_LEADERS.get(rs["sector"], [])[:4]:
                    if tk not in seen_t:
                        seen_t.add(tk)
                        rising_tickers.append(tk)
                if len(rising_tickers) >= max_rising_tickers:
                    break
            rising_tickers = rising_tickers[:max_rising_tickers]

        by_sector_map = {s["sector"]: s for s in classified}
        for s in classified:
            idx_key = s.get("nse_index")
            if idx_key and idx_key not in by_sector_map:
                by_sector_map[idx_key] = s

        top_label = "NONE"
        if rising_sectors:
            top = rising_sectors[0]
            top_label = f"{top['sector']} ({top['percent_change']:+.2f}%)"
        elif top_rising:
            top_label = f"{top_rising['sector']} ({top_rising['percent_change']:+.2f}%)"

        summary_msg = (
            f"Rising sectors ({len(rising_sectors)}): "
            + (", ".join(f"{s['sector']} {s['percent_change']:+.2f}% [{s['advances']}A/{s['declines']}D]" for s in rising_sectors[:4]) or "None")
        )

        return {
            "agent": self.AGENT_NAME,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "elapsed_ms": round((time.time() - started) * 1000.0, 1),
            "total_sectors_checked": len(classified),
            "rising_count": len(rising_sectors),
            "top_rising_sector": top_label,
            "rising_sectors": rising_sectors,
            "falling_sectors": falling_sectors,
            "neutral_sectors": neutral_sectors,
            "all_sectors": classified,
            "by_sector": by_sector_map,
            "rising_sector_tickers": rising_tickers,
            "summary": summary_msg,
        }

    def get_stock_sector_signal(
        self,
        symbol: str,
        sector_brief: Optional[Dict[str, Any]] = None,
        fallback_sector_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Translates the global Sector Brief into a per-stock handoff object
        consumed by Technician, Fundamentalist, Newsdesk, Bull, Bear, Trader,
        Risk Team, Judge, Fund Manager & Messenger.
        """
        brief = sector_brief if sector_brief is not None else self.run()
        mapped_sector = get_sector_for_symbol(symbol)
        if mapped_sector == "BROAD MARKET" and fallback_sector_hint:
            mapped_sector = canonicalize_sector_name(fallback_sector_hint)

        sec_info = (brief.get("by_sector") or {}).get(mapped_sector)
        if not sec_info:
            return {
                "agent": self.AGENT_NAME,
                "sector_name": mapped_sector,
                "sector_going_up": False,
                "status": "NEUTRAL",
                "intraday_chg_pct": 0.0,
                "week_chg_pct": 0.0,
                "breadth_advances": 0,
                "breadth_declines": 0,
                "breadth_pct": 50.0,
                "mansfield_rs": 0.0,
                "quadrant": "NEUTRAL",
                "confidence_delta": 0,
                "top_rising_sectors": [s["sector"] for s in brief.get("rising_sectors", [])[:3]],
                "agent_message": (
                    f"Sector Radar: {mapped_sector} neutral. "
                    f"Active rising sectors: {', '.join(s['sector'] for s in brief.get('rising_sectors', [])[:3]) or 'None'}."
                ),
            }

        status = sec_info["status"]
        going_up = bool(sec_info["sector_going_up"])
        day_chg = float(sec_info.get("percent_change", 0.0))
        week_chg = float(sec_info.get("week_change_pct", 0.0))
        adv = int(sec_info.get("advances", 0))
        dec = int(sec_info.get("declines", 0))
        breadth = float(sec_info.get("breadth_pct", 50.0))
        mrs = float(sec_info.get("mansfield_rs", 0.0))
        quad = sec_info.get("quadrant", "NEUTRAL")

        if going_up:
            conf_delta = 10 if day_chg > 0 else 6
            msg = (
                f"Sector Radar CONFIRMS UPTREND: {mapped_sector} is GOING UP "
                f"(Intraday {day_chg:+.2f}%, 1W {week_chg:+.2f}%, Breadth {adv}A/{dec}D, {quad} MRS {mrs:+.2f}%)."
            )
        elif status == "GOING_DOWN":
            conf_delta = -10
            msg = (
                f"Sector Radar WARNING: {mapped_sector} is GOING DOWN "
                f"(Intraday {day_chg:+.2f}%, 1W {week_chg:+.2f}%, Breadth {adv}A/{dec}D, {quad} MRS {mrs:+.2f}%)."
            )
        else:
            conf_delta = 0
            msg = (
                f"Sector Radar NEUTRAL: {mapped_sector} mixed "
                f"(Intraday {day_chg:+.2f}%, 1W {week_chg:+.2f}%, Breadth {adv}A/{dec}D)."
            )

        return {
            "agent": self.AGENT_NAME,
            "sector_name": mapped_sector,
            "sector_going_up": going_up,
            "status": status,
            "intraday_chg_pct": day_chg,
            "week_chg_pct": week_chg,
            "breadth_advances": adv,
            "breadth_declines": dec,
            "breadth_pct": breadth,
            "mansfield_rs": mrs,
            "quadrant": quad,
            "confidence_delta": conf_delta,
            "top_rising_sectors": [s["sector"] for s in brief.get("rising_sectors", [])[:3]],
            "agent_message": msg,
        }


def run_sector_momentum_agent(force_refresh: bool = False) -> Dict[str, Any]:
    """Convenience entry point returning the latest Sector Radar brief."""
    return SectorMomentumAgent().run(force_refresh=force_refresh)
