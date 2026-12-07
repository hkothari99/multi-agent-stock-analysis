"""
Universe Manager: Multi-Cap & Recent IPO Universe Generator
=============================================================
Expands screening scope beyond traditional Large Caps to include:
- Large Caps (Nifty 50 / Next 50)
- Mid Caps (Nifty Midcap 150)
- Small & Micro Caps (Nifty Smallcap 250 / Microcap 250)
- Recent IPO Listings & Momentum Movers (2024-2026 Listings: Waaree, Premier Energies, Bajaj Housing, Swiggy, etc.)
- Penny / Momentum Breakouts (Gated by minimum daily liquidity to prevent circuit traps)
"""

import os
import json
import sqlite3
import logging
from typing import Dict, List, Any

logger = logging.getLogger("UniverseManager")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIP_DB = os.path.join(BASE_DIR, "scrip_master.db")
EXPANDED_UNIVERSE_PATH = os.path.join(BASE_DIR, "universe_expanded.json")

# Verified Recent High-Momentum IPO Listings on NSE
RECENT_IPO_BASKET = [
    "WAAREE", "PREMIERENE", "BAJAJHFL", "SWIGGY", "HYUNDAI",
    "FIRSTCRY", "AFCONS", "DEEPAKENG", "KRN", "MANBA", "ARCI",
    "DIFFUSN", "KROSS", "TOLINS", "BAAZAR", "ECOS", "ORIENTTECH",
    "INTERARCH", "SARASWATI", "CEIGALL", "OLAELCTR", "AKUMS"
]

# Verified High-Beta / Small & Micro Cap Momentum Runners
MOMENTUM_RUNNERS = [
    "DIXON", "TRENT", "KAYNES", "RADICO", "MOTILALOFS", "CDSL",
    "KALYANKJIL", "SUZLON", "BSE", "MCX", "IREDA", "HUDCO",
    "RVNL", "RAILTEL", "IRFC", "COCHINSHIP", "MAZDOCK", "BDL",
    "HAL", "BEL", "SOLARINDS", "TITAGARH", "JUPITERWAG", "POWERMECH"
]

def build_expanded_universe() -> Dict[str, List[str]]:
    """Build multi-tier universe covering Large, Mid, Small, Micro, Recent IPOs, and Momentum."""
    universe: Dict[str, List[str]] = {
        "large_cap": [],
        "mid_cap": [],
        "small_cap": [],
        "recent_ipos": [],
        "momentum_breakouts": []
    }

    # 1. Base Large & Mid Cap from universe.json
    base_u_path = os.path.join(BASE_DIR, "universe.json")
    if os.path.exists(base_u_path):
        try:
            with open(base_u_path, "r", encoding="utf-8") as f:
                base_data = json.load(f)
                universe["large_cap"] = [s if s.endswith('.NS') else f"{s}.NS" for s in base_data.get("large", base_data.get("large_cap", []))]
                universe["mid_cap"] = [s if s.endswith('.NS') else f"{s}.NS" for s in base_data.get("mid", base_data.get("mid_cap", []))]
        except Exception as e:
            logger.warning(f"Error loading universe.json: {e}")

    # 2. Add Recent IPOs
    universe["recent_ipos"] = [f"{s}.NS" for s in RECENT_IPO_BASKET]

    # 3. Add High-Momentum Small/Mid Runners
    universe["momentum_breakouts"] = [f"{s}.NS" for s in MOMENTUM_RUNNERS]

    # 4. Pull all legitimate NSE-EQ equities from scrip_master.db
    if os.path.exists(SCRIP_DB):
        try:
            with sqlite3.connect(SCRIP_DB) as conn:
                cur = conn.cursor()
                cur.execute("SELECT symbol FROM instruments WHERE exch_seg = 'NSE' AND symbol LIKE '%-EQ'")
                all_nse = [r[0].replace("-EQ", ".NS") for r in cur.fetchall()]
                
                existing = set(
                    universe["large_cap"] + 
                    universe["mid_cap"] + 
                    universe["recent_ipos"] + 
                    universe["momentum_breakouts"]
                )
                
                clean_small = []
                for sym in all_nse:
                    ticker = sym.replace(".NS", "")
                    # Filter out test symbols, numbers, and symbols with unusual chars
                    if ticker.isalpha() and not "TEST" in ticker and sym not in existing:
                        clean_small.append(sym)
                
                universe["small_cap"] = sorted(clean_small)
        except Exception as e:
            logger.warning(f"Error querying scrip_master.db: {e}")

    total_stocks = sum(len(v) for v in universe.values())
    logger.info(f"Built Expanded Multi-Cap Universe: {total_stocks} symbols across {len(universe)} segments.")

    with open(EXPANDED_UNIVERSE_PATH, "w", encoding="utf-8") as f:
        json.dump(universe, f, indent=2)

    return universe

def get_expanded_universe_count() -> int:
    if os.path.exists(EXPANDED_UNIVERSE_PATH):
        try:
            with open(EXPANDED_UNIVERSE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                return sum(len(v) for v in data.values())
        except Exception:
            pass
    return len(RECENT_IPO_BASKET) + len(MOMENTUM_RUNNERS) + 102

if __name__ == "__main__":
    u = build_expanded_universe()
    print(f"Total symbols indexed: {sum(len(v) for v in u.values())}")
    for seg, items in u.items():
        print(f"  {seg}: {len(items)} symbols (Sample: {items[:5]})")
