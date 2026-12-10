"""
NSE Institutional Market Feed & Large Deals Engine (`nse_market_feed.py`)
========================================================================
Pulls and parses:
1. NSE Official Block Deals (Trades >= ₹10 Crore institutional window).
2. NSE Live Volume Gainers & Volume Spurts (Unusual turnover & momentum).
3. EOD Historical & Live Institutional Watchlist Builder.

Zero external heavy dependencies. Built-in resilient caching under DATA_DIR.
"""

import os
import json
import time
import threading
import logging
import tempfile
import urllib.parse
import requests
from typing import Dict, Any, List, Optional

logger = logging.getLogger("nse_market_feed")

CACHE_DIR = os.getenv("DATA_DIR", tempfile.gettempdir())
BLOCK_DEALS_CACHE = os.path.join(CACHE_DIR, "nse_block_deals_cache.json")
PREV_DAY_DEALS_CACHE = os.path.join(CACHE_DIR, "nse_prev_day_deals_cache.json")
VOL_GAINERS_CACHE = os.path.join(CACHE_DIR, "nse_volume_gainers_cache.json")
ALL_INDICES_CACHE = os.path.join(CACHE_DIR, "nse_all_sectoral_indices_cache.json")
SECTOR_GAINERS_CACHE = os.path.join(CACHE_DIR, "nse_sector_gainers_cache.json")
CACHE_TTL_SECONDS = 900  # 15 minutes cache
PREV_DAY_CACHE_TTL_SECONDS = 3600  # 60 minutes cache for EOD snapshot
SECTOR_INDICES_CACHE_TTL_SECONDS = 300  # 5 minutes live intraday sector cache

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/market-data/large-deals",
}


def _read_cache(cache_path: str, ttl_seconds: int = CACHE_TTL_SECONDS) -> Optional[Any]:
    try:
        if os.path.exists(cache_path):
            with open(cache_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            if time.time() - payload.get("cached_at", 0) < ttl_seconds:
                return payload.get("data")
    except Exception as e:
        logger.debug(f"Cache read error for {cache_path}: {e}")
    return None


def _write_cache(cache_path: str, data: Any) -> None:
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump({"cached_at": time.time(), "data": data}, f)
    except Exception as e:
        logger.debug(f"Cache write error for {cache_path}: {e}")


def fetch_nse_block_deals(min_value_cr: float = 10.0, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Fetches live / current day NSE Block Deals from official NSE endpoint.
    Filters exclusively for institutional transactions >= min_value_cr (default ₹10 Crore).
    """
    if not force_refresh:
        cached = _read_cache(BLOCK_DEALS_CACHE)
        if cached is not None:
            return cached

    url = "https://www.nseindia.com/api/block-deal"
    deals = []
    try:
        resp = requests.get(url, headers=NSE_HEADERS, timeout=12)
        if resp.status_code == 200:
            raw = resp.json()
            raw_deals = raw.get("data", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for row in raw_deals:
                val_raw = float(row.get("totalTradedValue", 0.0) or 0.0)
                val_cr = round(val_raw / 1e7, 2)
                if val_cr >= min_value_cr:
                    symbol = str(row.get("symbol", "")).strip().upper()
                    if symbol:
                        deals.append({
                            "symbol": symbol,
                            "nse_ticker": f"{symbol}.NS",
                            "series": row.get("series", "EQ"),
                            "session": row.get("session", "Session 1"),
                            "last_price": float(row.get("lastPrice", 0.0) or 0.0),
                            "pchange": float(row.get("pchange", 0.0) or 0.0),
                            "value_cr": val_cr,
                            "volume": int(row.get("totalTradedVolume", 0) or 0),
                            "timestamp": row.get("lastUpdateTime") or raw.get("timestamp", ""),
                            "is_institutional_large": True,
                        })
            deals.sort(key=lambda d: d["value_cr"], reverse=True)
            _write_cache(BLOCK_DEALS_CACHE, deals)
            logger.info(f"Ingested {len(deals)} NSE block deals >= ₹{min_value_cr:.1f} Cr.")
            return deals
        else:
            logger.warning(f"NSE block-deal endpoint returned HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error fetching NSE block deals: {e}")

    cached = _read_cache(BLOCK_DEALS_CACHE)
    return cached or []


def fetch_nse_volume_gainers(min_vol_mult: float = 2.0, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Fetches official NSE Volume Gainers / Spurt in Volume.
    Filters for equities with weekly volume change >= min_vol_mult (e.g. 2x - 15x normal volume)
    and positive price momentum.
    """
    if not force_refresh:
        cached = _read_cache(VOL_GAINERS_CACHE)
        if cached is not None:
            return cached

    url = "https://www.nseindia.com/api/live-analysis-volume-gainers"
    gainers = []
    try:
        headers = dict(NSE_HEADERS)
        headers["Referer"] = "https://www.nseindia.com/market-data/volume-gainers"
        resp = requests.get(url, headers=headers, timeout=12)
        if resp.status_code == 200:
            raw = resp.json()
            raw_data = raw.get("data", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for row in raw_data:
                w1_mult = float(row.get("week1volChange", 0.0) or 0.0)
                w2_mult = float(row.get("week2volChange", 0.0) or 0.0)
                effective_mult = max(w1_mult, w2_mult)
                pchange = float(row.get("pChange", 0.0) or 0.0)

                if effective_mult >= min_vol_mult:
                    symbol = str(row.get("symbol", "")).strip().upper()
                    if symbol:
                        gainers.append({
                            "symbol": symbol,
                            "nse_ticker": f"{symbol}.NS",
                            "company_name": row.get("companyName", symbol),
                            "ltp": float(row.get("ltp", 0.0) or 0.0),
                            "pchange": pchange,
                            "volume": row.get("volume", ""),
                            "turnover": row.get("turnover", ""),
                            "week1_mult": round(w1_mult, 2),
                            "week2_mult": round(w2_mult, 2),
                            "effective_mult": round(effective_mult, 2),
                        })
            gainers.sort(key=lambda g: g["effective_mult"], reverse=True)
            _write_cache(VOL_GAINERS_CACHE, gainers)
            logger.info(f"Ingested {len(gainers)} NSE volume spurts >= {min_vol_mult}x.")
            return gainers
        else:
            logger.warning(f"NSE volume-gainers endpoint returned HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error fetching NSE volume gainers: {e}")

    cached = _read_cache(VOL_GAINERS_CACHE)
    return cached or []


def _parse_num(val: Any) -> float:
    try:
        return float(str(val or "0").replace(",", "").strip() or 0.0)
    except (TypeError, ValueError):
        return 0.0


def fetch_nse_previous_day_deals(
    min_value_cr: float = 10.0,
    deal_side: str = "ALL",
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Fetches NSE EOD Large Deals (previous trading session's Block + Bulk deals)
    from `snapshot-capital-market-largedeal` using an NSE cookie session.
    Filters for institutional deals >= min_value_cr (default ₹10 Crore).
    Returns {"as_on_date": str, "deals": List[Dict]}.
    """
    side_norm = (deal_side or "ALL").strip().upper()

    def _filter_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        filtered = [
            d for d in payload.get("deals", [])
            if d.get("value_cr", 0.0) >= min_value_cr
            and (side_norm == "ALL" or d.get("buy_sell", "").upper() == side_norm)
        ]
        return {"as_on_date": payload.get("as_on_date", ""), "deals": filtered}

    if not force_refresh:
        cached = _read_cache(PREV_DAY_DEALS_CACHE, ttl_seconds=PREV_DAY_CACHE_TTL_SECONDS)
        if isinstance(cached, dict) and "deals" in cached:
            return _filter_payload(cached)

    snapshot_url = "https://www.nseindia.com/api/snapshot-capital-market-largedeal"
    landing_url = "https://www.nseindia.com/market-data/large-deals"
    raw = None
    try:
        sess = requests.Session()
        sess.get(landing_url, headers=NSE_HEADERS, timeout=10)
        resp = sess.get(snapshot_url, headers=NSE_HEADERS, timeout=12)
        if resp.status_code == 200:
            raw = resp.json()
        else:
            logger.warning(f"NSE large-deal snapshot returned HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error fetching NSE previous-day large deals: {e}")

    if isinstance(raw, dict):
        as_on_date = str(raw.get("as_on_date", "")).strip()
        seen_keys = set()
        parsed_all: List[Dict[str, Any]] = []
        for bucket_key, dtype in (("BLOCK_DEALS_DATA", "BLOCK"), ("BULK_DEALS_DATA", "BULK")):
            for row in raw.get(bucket_key, []) or []:
                symbol = str(row.get("symbol", "")).strip().upper()
                if not symbol:
                    continue
                qty = int(_parse_num(row.get("qty")))
                watp = _parse_num(row.get("watp"))
                val_cr = round((qty * watp) / 1e7, 2)
                if val_cr < 10.0:
                    continue
                buy_sell = str(row.get("buySell", "")).strip().upper()
                client_name = str(row.get("clientName", "")).strip()
                deal_date = str(row.get("date", as_on_date)).strip()
                dedup_key = (symbol, buy_sell, client_name, qty, round(watp, 2), deal_date)
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                parsed_all.append({
                    "symbol": symbol,
                    "nse_ticker": f"{symbol}.NS",
                    "company_name": str(row.get("name", symbol)).strip(),
                    "deal_type": dtype,
                    "buy_sell": buy_sell,
                    "client_name": client_name,
                    "date": deal_date,
                    "qty": qty,
                    "watp": round(watp, 2),
                    "value_cr": val_cr,
                    "is_institutional_large": True,
                })
        parsed_all.sort(key=lambda d: d["value_cr"], reverse=True)
        payload = {"as_on_date": as_on_date, "deals": parsed_all}
        _write_cache(PREV_DAY_DEALS_CACHE, payload)
        logger.info(f"Ingested {len(parsed_all)} NSE previous-day large deals (as_on={as_on_date}).")
        return _filter_payload(payload)

    cached = _read_cache(PREV_DAY_DEALS_CACHE, ttl_seconds=PREV_DAY_CACHE_TTL_SECONDS)
    if isinstance(cached, dict) and "deals" in cached:
        return _filter_payload(cached)
    return {"as_on_date": "", "deals": []}


def get_institutional_momentum_candidates() -> List[str]:
    """
    Returns unique list of Yahoo/NSE tickers (e.g. ['ITCHOTELS.NS', 'ABCAPITAL.NS'])
    that have confirmed institutional block deals >= ₹10 Cr (today live OR previous-day BUY),
    OR volume spurts >= 2x.
    """
    deals = fetch_nse_block_deals()
    gainers = fetch_nse_volume_gainers()
    prev_buys = fetch_nse_previous_day_deals(min_value_cr=10.0, deal_side="BUY").get("deals", [])

    candidates = set()
    for d in deals:
        candidates.add(d["nse_ticker"])
    for pd in prev_buys[:25]:
        candidates.add(pd["nse_ticker"])
    for g in gainers:
        # Prioritize volume spurts that are gaining price momentum (pchange >= 0)
        if g.get("pchange", 0.0) >= -0.5:
            candidates.add(g["nse_ticker"])

    return sorted(list(candidates))


def get_deal_context_for_symbol(symbol: str) -> Optional[Dict[str, Any]]:
    """
    Looks up institutional context (today Block deal, prev-day BUY deal, volume spurt) for a symbol.
    Returns dictionary with badges or None if no institutional deal recorded.
    """
    clean_sym = symbol.replace(".NS", "").replace(".BO", "").strip().upper()
    deals = fetch_nse_block_deals()
    gainers = fetch_nse_volume_gainers()
    prev_buys = fetch_nse_previous_day_deals(min_value_cr=10.0, deal_side="BUY").get("deals", [])

    context = {}
    for d in deals:
        if d["symbol"] == clean_sym:
            context["block_deal"] = d
            break

    for pd in prev_buys:
        if pd["symbol"] == clean_sym:
            context["prev_day_deal"] = pd
            break

    for g in gainers:
        if g["symbol"] == clean_sym:
            context["volume_gainer"] = g
            break

    return context if context else None


# ---------------------------------------------------------------------------
# NSE Cookie-Jar Session & Live Sectoral Indices (stock-nse-india patterns)
# ---------------------------------------------------------------------------
class _NseSessionManager:
    """
    Maintains a reusable NSE requests.Session with homepage cookie warm-up
    and automatic invalidation on HTTP 401/403 or stale cookie TTL.
    Adopted from hi-imcodeman/stock-nse-india session patterns in pure Python.
    """

    def __init__(self, cookie_ttl_sec: int = 60, max_uses: int = 10):
        self._lock = threading.Lock()
        self._session: Optional[requests.Session] = None
        self._cookie_expiry: float = 0.0
        self._use_count: int = 0
        self._cookie_ttl = cookie_ttl_sec
        self._max_uses = max_uses

    def invalidate(self) -> None:
        with self._lock:
            self._session = None
            self._cookie_expiry = 0.0
            self._use_count = 0

    def _ensure_session(self, force: bool = False) -> requests.Session:
        now = time.time()
        if (
            not force
            and self._session is not None
            and self._use_count < self._max_uses
            and now < self._cookie_expiry
        ):
            return self._session

        sess = requests.Session()
        warm_headers = {
            **NSE_HEADERS,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": "https://www.nseindia.com/",
        }
        try:
            sess.get("https://www.nseindia.com/", headers=warm_headers, timeout=10)
        except Exception as e:
            logger.debug(f"NSE homepage cookie warmup warning: {e}")

        self._session = sess
        self._cookie_expiry = now + self._cookie_ttl
        self._use_count = 0
        return sess

    def get_json(self, url: str, timeout: int = 10, max_retries: int = 2) -> Optional[Dict[str, Any]]:
        """Fetches NSE JSON with automatic 401/403 cookie refresh retry."""
        for attempt in range(max_retries):
            with self._lock:
                sess = self._ensure_session(force=(attempt > 0))
                self._use_count += 1
            try:
                resp = sess.get(url, headers=NSE_HEADERS, timeout=timeout)
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code in (401, 403):
                    logger.debug(f"NSE session auth {resp.status_code} on {url}; refreshing cookies.")
                    self.invalidate()
                    continue
                if resp.status_code == 404:
                    return None
                logger.debug(f"NSE endpoint {url} returned HTTP {resp.status_code}")
            except Exception as e:
                logger.debug(f"NSE fetch error on {url}: {e}")
        return None


_NSE_SESSION = _NseSessionManager()


def fetch_nse_all_sectoral_indices(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Fetches official NSE live sectoral indices from `/api/allIndices` with
    intraday % change, 1-week / 30-day % change, and advance/decline breadth.
    """
    if not force_refresh:
        cached = _read_cache(ALL_INDICES_CACHE, ttl_seconds=SECTOR_INDICES_CACHE_TTL_SECONDS)
        if isinstance(cached, list):
            return cached

    CORE_TRACKED_SECTORS = {
        "NIFTY BANK",
        "NIFTY FINANCIAL SERVICES",
        "NIFTY ENERGY",
        "NIFTY INFRASTRUCTURE",
    }

    raw = _NSE_SESSION.get_json("https://www.nseindia.com/api/allIndices", timeout=12)
    if isinstance(raw, dict) and isinstance(raw.get("data"), list):
        sectors: List[Dict[str, Any]] = []
        seen_indices = set()
        for row in raw["data"]:
            if not isinstance(row, dict):
                continue
            key_group = str(row.get("key", "")).strip().upper()
            idx_name = str(row.get("index", "")).strip().upper()
            if not idx_name or idx_name in seen_indices:
                continue
            if key_group != "SECTORAL INDICES" and idx_name not in CORE_TRACKED_SECTORS:
                continue
            seen_indices.add(idx_name)

            last = _parse_num(row.get("last"))
            pct_chg = round(_parse_num(row.get("percentChange")), 2)
            one_week_val = _parse_num(row.get("oneWeekAgoVal"))
            week_chg = round(((last - one_week_val) / one_week_val) * 100.0, 2) if one_week_val > 0 and last > 0 else pct_chg
            chg_30d = round(_parse_num(row.get("perChange30d")), 2)
            advances = int(_parse_num(row.get("advances")))
            declines = int(_parse_num(row.get("declines")))
            unchanged = int(_parse_num(row.get("unchanged")))
            total_const = max(1, advances + declines + unchanged)
            breadth_pct = round((advances / total_const) * 100.0, 1)

            sectors.append({
                "index": idx_name,
                "last": round(last, 2),
                "percent_change": pct_chg,
                "week_change_pct": week_chg,
                "month_change_pct": chg_30d,
                "advances": advances,
                "declines": declines,
                "unchanged": unchanged,
                "breadth_pct": breadth_pct,
                "source": "NSE_ALL_INDICES",
            })

        sectors.sort(key=lambda x: (x["percent_change"], x["breadth_pct"]), reverse=True)
        if sectors:
            _write_cache(ALL_INDICES_CACHE, sectors)
        return sectors

    cached = _read_cache(ALL_INDICES_CACHE, ttl_seconds=SECTOR_INDICES_CACHE_TTL_SECONDS * 6)
    return cached if isinstance(cached, list) else []


def fetch_nse_sector_gainers(
    index_name: str,
    limit: int = 8,
    force_refresh: bool = False,
) -> List[Dict[str, Any]]:
    """
    Fetches constituent equities for a rising NSE sectoral index and ranks top gainers.
    Uses `stock-nse-india`'s fallback chain:
      1. `/api/equity-stockIndices?index=<INDEX>`
      2. `/api/equity-stockIndex?index=<INDEX>` (active NSE endpoint fallback)
    """
    idx_clean = str(index_name or "").strip().upper()
    if not idx_clean:
        return []

    cache_map: Dict[str, Any] = {}
    if not force_refresh:
        cached = _read_cache(SECTOR_GAINERS_CACHE, ttl_seconds=SECTOR_INDICES_CACHE_TTL_SECONDS)
        if isinstance(cached, dict) and idx_clean in cached:
            return cached[idx_clean][:limit]
        if isinstance(cached, dict):
            cache_map = cached

    encoded = urllib.parse.quote(idx_clean)
    urls = [
        f"https://www.nseindia.com/api/equity-stockIndices?index={encoded}",
        f"https://www.nseindia.com/api/equity-stockIndex?index={encoded}",
    ]
    raw = None
    for url in urls:
        payload = _NSE_SESSION.get_json(url, timeout=10)
        if isinstance(payload, dict) and isinstance(payload.get("data"), list) and payload["data"]:
            raw = payload
            break

    gainers: List[Dict[str, Any]] = []
    if isinstance(raw, dict):
        for row in raw.get("data", []):
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol", "")).strip().upper()
            # Filter out the aggregate index summary row (e.g. 'NIFTY IT' / 'NIFTY BANK')
            if not sym or sym == idx_clean or " " in sym or sym.startswith("NIFTY "):
                continue
            pchange = round(_parse_num(row.get("pChange") if row.get("pChange") is not None else row.get("percChange")), 2)
            last_p = round(_parse_num(row.get("lastPrice")), 2)
            val_cr = round(_parse_num(row.get("totalTradedValue")) / 1e7, 2)
            vol = int(_parse_num(row.get("totalTradedVolume")))
            if last_p <= 0 or pchange <= 0:
                continue
            gainers.append({
                "symbol": sym,
                "nse_ticker": f"{sym}.NS",
                "index": idx_clean,
                "last_price": last_p,
                "pchange": pchange,
                "value_cr": val_cr,
                "volume": vol,
            })

        gainers.sort(key=lambda x: (x["pchange"], x["value_cr"]), reverse=True)
        cache_map[idx_clean] = gainers
        _write_cache(SECTOR_GAINERS_CACHE, cache_map)
        return gainers[:limit]

    if isinstance(cache_map.get(idx_clean), list):
        return cache_map[idx_clean][:limit]
    return []
