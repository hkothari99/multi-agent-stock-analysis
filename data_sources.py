"""
Data Sources & Evidence Bundle Builder for Indian Stocks.
Supports:
  1. Demo mode: loads static JSON evidence bundles from demo_data/*.json
  2. Live mode: queries Yahoo Finance (yfinance) for NSE tickers (.NS)
     and builds normalized evidence bundles.
"""

import os
import json
import re
import math
import time
import tempfile
import threading
import logging
from typing import Dict, Any, List, Optional, Tuple
import numpy as np
import xml.etree.ElementTree as ET
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)

# Thread-safe telemetry tracking primary (Angel One / Screener / NSE) vs fallback (Yahoo) calls
_TELEMETRY_LOCK = threading.Lock()
_FEED_TELEMETRY: Dict[str, int] = {
    "angel_candles": 0,
    "angel_live_quotes": 0,
    "angel_intraday_15m": 0,
    "screener_fundamentals": 0,
    "google_news_rss": 0,
    "scrip_master_resolutions": 0,
    "yahoo_candles_fallback": 0,
    "yahoo_info_fallback": 0,
}


def _bump_telemetry(key: str, count: int = 1) -> None:
    with _TELEMETRY_LOCK:
        _FEED_TELEMETRY[key] = _FEED_TELEMETRY.get(key, 0) + count


def get_data_feed_telemetry() -> Dict[str, int]:
    """Returns thread-safe counters showing Angel/Screener primary vs Yahoo fallback usage."""
    with _TELEMETRY_LOCK:
        return dict(_FEED_TELEMETRY)


_SCREENER_CACHE: Dict[str, Dict[str, Any]] = {}
_SCREENER_CACHE_TTL = 3600  # 1 hour cache for fundamentals


def fetch_screener_fundamentals(symbol: str, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Fetches fundamental ratios for Indian equities directly from Screener.in
    without depending on Yahoo Finance `.info`:
      Market Cap (INR), Stock P/E, Book Value, Dividend Yield %, ROCE %, ROE %, 52W High/Low, Sector, Name.
    """
    clean = symbol.upper().replace(".NS", "").replace(".BO", "").replace("-EQ", "").strip()
    if not clean:
        return {}

    if not force_refresh:
        cached = _SCREENER_CACHE.get(clean)
        if cached and (time.time() - cached["ts"]) < _SCREENER_CACHE_TTL:
            return dict(cached["data"])

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    html = ""
    for url in (
        f"https://www.screener.in/company/{requests.utils.quote(clean)}/consolidated/",
        f"https://www.screener.in/company/{requests.utils.quote(clean)}/",
    ):
        try:
            resp = _session.get(url, headers=headers, timeout=8)
            if resp.status_code == 200 and "top-ratios" in resp.text:
                html = resp.text
                break
        except Exception as e:
            logger.debug(f"Screener fetch warning ({url}): {e}")

    if not html:
        return {}

    def _to_float(val: str) -> Optional[float]:
        try:
            return float(str(val).replace(",", "").strip())
        except Exception:
            return None

    parsed: Dict[str, Any] = {"source": "SCREENER_IN"}

    # Extract company title / h1
    m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    if m_h1:
        parsed["name"] = re.sub(r"<[^>]+>", "", m_h1.group(1)).strip()

    # Extract sector breadcrumb if present
    sec_links = re.findall(r'<a[^>]*href="/market/[^"]*"[^>]*>(.*?)</a>', html, re.S)
    if sec_links:
        parsed["sector"] = re.sub(r"<[^>]+>", "", sec_links[-1]).replace("&amp;", "&").strip()

    # Extract standard ratios list
    pairs = re.findall(
        r'<span class="name">\s*(.*?)\s*</span>.*?<span class="number">([0-9.,\-]+)</span>',
        html,
        re.S,
    )
    ratios = {re.sub(r"\s+", " ", k).strip().lower(): _to_float(v) for k, v in pairs}

    if ratios.get("market cap") is not None:
        # Screener reports Market Cap in ₹ Crores -> convert to INR
        parsed["market_cap"] = round(ratios["market cap"] * 1e7, 2)
    if ratios.get("stock p/e") is not None:
        parsed["pe_ratio"] = ratios["stock p/e"]
    if ratios.get("roe") is not None:
        # Decimal matches scoring.py convention (e.g. 0.155 -> 15.5%)
        parsed["roe"] = round(ratios["roe"] / 100.0, 4)
    if ratios.get("roce") is not None:
        parsed["roce"] = round(ratios["roce"] / 100.0, 4)
    if ratios.get("book value") is not None:
        parsed["book_value"] = ratios["book value"]
    if ratios.get("dividend yield") is not None:
        parsed["dividend_yield"] = ratios["dividend yield"]

    # High / Low has two numbers inside one <li>: High / Low
    m_hl = re.search(
        r'<span class="name">\s*High / Low\s*</span>.*?<span class="number">([0-9.,]+)</span>\s*/\s*<span class="number">([0-9.,]+)</span>',
        html,
        re.S,
    )
    if m_hl:
        parsed["hi_52w"] = _to_float(m_hl.group(1))
        parsed["lo_52w"] = _to_float(m_hl.group(2))

    _SCREENER_CACHE[clean] = {"ts": time.time(), "data": dict(parsed)}
    _bump_telemetry("screener_fundamentals")
    return parsed

# Redirect yfinance timezone/cookie caches to a writable temp directory on read-only containers
try:
    import yfinance as _yf_init
    _yf_cache_dir = os.path.join(tempfile.gettempdir(), "py-yfinance")
    os.makedirs(_yf_cache_dir, exist_ok=True)
    if hasattr(_yf_init, "set_tz_cache_location"):
        _yf_init.set_tz_cache_location(_yf_cache_dir)
except Exception:
    pass

# Reusable HTTP session with browser headers for robust live data fetching
_session = requests.Session()
_session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
})

POSITIVE_WORDS = {
    "surge", "surges", "surging", "gain", "gains", "gaining", "rise", "rises", "rising",
    "jump", "jumps", "jumping", "profit", "profits", "profitable", "rally", "rallies",
    "record", "beat", "beats", "beating", "high", "growth", "upgrade", "upgrades",
    "bullish", "win", "wins", "order", "expansion", "strong", "robust", "dividend",
    "partnership", "buy", "outperform", "breakout", "boost", "boosts", "soar", "soars"
}

NEGATIVE_WORDS = {
    "fall", "falls", "falling", "drop", "drops", "dropping", "slump", "slumps",
    "decline", "declines", "loss", "losses", "plunge", "plunges", "miss", "misses",
    "cut", "cuts", "cutting", "downgrade", "downgrades", "bearish", "weak", "penalty",
    "debt", "probe", "investigation", "default", "warning", "fraud", "crash", "crisis",
    "down", "drag", "drags", "tumble", "tumbles", "lawsuit", "scam"
}


def analyze_headline_sentiment(title: str) -> str:
    """Analyze simple headline sentiment from words."""
    words = set(re.findall(r'\b[a-zA-Z]+\b', title.lower()))
    pos = len(words.intersection(POSITIVE_WORDS))
    neg = len(words.intersection(NEGATIVE_WORDS))
    if pos > neg:
        return "positive"
    if neg > pos:
        return "negative"
    return "neutral"


def fetch_google_news_rss(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Fetch recent news from Google News RSS as fallback or supplemental news."""
    items = []
    try:
        url = f"https://news.google.com/rss/search?q={requests.utils.quote(query)}+stock+NSE&hl=en-IN&gl=IN&ceid=IN:en"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:limit]:
                title = item.findtext("title") or ""
                link = item.findtext("link") or ""
                source_elem = item.find("source")
                publisher = source_elem.text if source_elem is not None else "Financial News"
                sentiment = analyze_headline_sentiment(title)
                items.append({
                    "title": title,
                    "publisher": publisher,
                    "sentiment": sentiment,
                    "link": link
                })
    except Exception as e:
        logger.warning(f"Error fetching Google News RSS for {query}: {e}")
    return items


def load_universe(filepath: str) -> Dict[str, List[str]]:
    """Load stock universe categorized by large, mid, small."""
    if not os.path.exists(filepath):
        return {"large": [], "mid": [], "small": []}
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


def load_demo_data(demo_dir: str) -> List[Dict[str, Any]]:
    """Load pre-built evidence bundles from demo_data/*.json."""
    bundles = []
    if not os.path.exists(demo_dir):
        return bundles
    for fname in sorted(os.listdir(demo_dir)):
        if fname.endswith(".json"):
            fpath = os.path.join(demo_dir, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    bundle = json.load(f)
                    bundles.append(bundle)
            except Exception as e:
                logger.error(f"Error loading demo bundle {fname}: {e}")
    return bundles


def _safe_float(val: Any, fallback: Optional[float] = None) -> Optional[float]:
    """Convert value to float safely; returns fallback if None, NaN, or Inf."""
    if val is None:
        return fallback
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return fallback
        return f
    except (ValueError, TypeError):
        return fallback


def compute_adx_and_di(df, period: int = 14) -> Tuple[float, float, float]:
    """Computes ADX(14), +DI, and -DI for trend strength verification (Linda Raschke)."""
    import pandas as pd
    import numpy as np
    if len(df) < period + 5:
        return 28.0, 26.0, 14.0
    try:
        high = df['High']
        low = df['Low']
        close = df['Close']
        tr1 = high - low
        tr2 = abs(high - close.shift(1))
        tr3 = abs(low - close.shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

        up_move = high - high.shift(1)
        down_move = low.shift(1) - low

        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

        tr_smooth = pd.Series(tr).rolling(window=period).sum()
        plus_smooth = pd.Series(plus_dm, index=df.index).rolling(window=period).sum()
        minus_smooth = pd.Series(minus_dm, index=df.index).rolling(window=period).sum()

        plus_di = (plus_smooth / tr_smooth.replace(0, np.nan)) * 100.0
        minus_di = (minus_smooth / tr_smooth.replace(0, np.nan)) * 100.0

        dx = (abs(plus_di - minus_di) / (plus_di + minus_di).replace(0, np.nan)) * 100.0
        adx = dx.rolling(window=period).mean()

        last_adx = float(adx.iloc[-1]) if not math.isnan(adx.iloc[-1]) else 28.0
        last_plus = float(plus_di.iloc[-1]) if not math.isnan(plus_di.iloc[-1]) else 26.0
        last_minus = float(minus_di.iloc[-1]) if not math.isnan(minus_di.iloc[-1]) else 14.0
        return round(last_adx, 2), round(last_plus, 2), round(last_minus, 2)
    except Exception:
        return 28.0, 26.0, 14.0


def get_live_evidence_bundle(symbol: str, cap_segment: str) -> Optional[Dict[str, Any]]:
    """
    Pulls data for a single Indian equity and returns normalized evidence bundle.
    Provider Priority (Yahoo-Optional Architecture):
      1. OHLCV Daily & 15m Intraday Candles: Angel One SmartAPI `getCandleData` + Live Quote
      2. Fundamentals & Ratios: Screener.in (`fetch_screener_fundamentals`)
      3. News Headlines: Google News RSS
      4. Last-Resort Fallback: Yahoo Finance (`yfinance`) only if Angel/Screener fail
    """
    try:
        hist = None
        candle_source = "NONE"
        live_quote = {}
        ticker = None

        # 1A. Primary OHLCV History via Angel One SmartAPI
        if symbol.endswith(".NS") or symbol.endswith(".BO"):
            try:
                from angel_data_client import get_angel_historical_df, get_angel_client
                hist = get_angel_historical_df(symbol, days=365, interval="ONE_DAY")
                if hist is not None and len(hist) >= 2:
                    candle_source = "ANGEL_ONE"
                    _bump_telemetry("angel_candles")
                cli = get_angel_client()
                if cli:
                    bq = cli.get_batch_quotes([symbol])
                    live_quote = bq.get(symbol) or bq.get(symbol.replace(".NS", "").replace(".BO", "")) or {}
                    if live_quote:
                        _bump_telemetry("angel_live_quotes")
            except Exception as e_angel:
                logger.debug(f"Angel One bundle fetch warning for {symbol}: {e_angel}")

        # 1B. Fallback to Yahoo Finance only if Angel One returned insufficient history
        if hist is None or len(hist) < 2:
            import yfinance as yf
            ticker = yf.Ticker(symbol, session=_session)
            hist = ticker.history(period="1y", interval="1d")
            if hist.empty or len(hist) < 2:
                hist = ticker.history(period="1mo", interval="1d")
            if hist is not None and len(hist) >= 2:
                candle_source = "YFINANCE_FALLBACK"
                _bump_telemetry("yahoo_candles_fallback")

        if hist is None or hist.empty or len(hist) < 2:
            logger.warning(f"Insufficient history for {symbol}")
            return None

        # 2. Primary Fundamentals via Screener.in; Yahoo `.info` only as fallback
        screener_data = fetch_screener_fundamentals(symbol)
        info = {}
        funda_source = "SCREENER_IN" if screener_data else "NONE"
        if not screener_data and candle_source != "ANGEL_ONE":
            try:
                if ticker is None:
                    import yfinance as yf
                    ticker = yf.Ticker(symbol, session=_session)
                info = ticker.info or {}
                if info:
                    funda_source = "YFINANCE_FALLBACK"
                    _bump_telemetry("yahoo_info_fallback")
            except Exception as e:
                logger.debug(f"Could not fetch info fallback for {symbol}: {e}")

        data_gaps = []

        # Name and Sector
        name = screener_data.get("name") or info.get("shortName") or info.get("longName") or symbol.replace(".NS", "")
        sector = screener_data.get("sector") or info.get("sector") or "Unknown"

        # Price calculations (Live Angel quote overrides daily close when available)
        last_close = _safe_float(hist["Close"].iloc[-1] if "Close" in hist and len(hist) > 0 else None, 100.0)
        prev_close = _safe_float(hist["Close"].iloc[-2] if "Close" in hist and len(hist) >= 2 else None, last_close)
        if live_quote and float(live_quote.get("close") or 0) > 0:
            prev_close = float(live_quote["close"])

        raw_live = (live_quote.get("ltp") if float(live_quote.get("ltp") or 0) > 0 else None) or info.get("currentPrice") or info.get("regularMarketPrice") or last_close
        live_price = _safe_float(raw_live, last_close)

        raw_open = (live_quote.get("open") if float(live_quote.get("open") or 0) > 0 else None) or (hist["Open"].iloc[-1] if "Open" in hist and len(hist) > 0 else None)
        day_open = _safe_float(raw_open, live_price)

        raw_high = (live_quote.get("high") if float(live_quote.get("high") or 0) > 0 else None) or (hist["High"].iloc[-1] if "High" in hist and len(hist) > 0 else None)
        day_high = _safe_float(raw_high, round(live_price * 1.01, 2))

        raw_low = (live_quote.get("low") if float(live_quote.get("low") or 0) > 0 else None) or (hist["Low"].iloc[-1] if "Low" in hist and len(hist) > 0 else None)
        day_low = _safe_float(raw_low, round(live_price * 0.99, 2))

        raw_vol = (live_quote.get("volume") if int(live_quote.get("volume") or 0) > 0 else None) or (hist["Volume"].iloc[-1] if "Volume" in hist and len(hist) > 0 else info.get("volume", 0))
        volume = int(_safe_float(raw_vol, 0))

        if live_quote and live_quote.get("day_change_pct") is not None and float(live_quote.get("ltp") or 0) > 0:
            day_change_pct = round(float(live_quote["day_change_pct"]), 2)
        else:
            day_change_pct = round(((live_price - prev_close) / prev_close) * 100, 2) if prev_close else 0.0

        # 52-week range (Angel live 52W -> Screener High/Low -> Yahoo info -> Candle max/min)
        hi_52w = _safe_float(
            (live_quote.get("52w_high") if float(live_quote.get("52w_high") or 0) > 0 else None)
            or screener_data.get("hi_52w")
            or info.get("fiftyTwoWeekHigh")
        )
        lo_52w = _safe_float(
            (live_quote.get("52w_low") if float(live_quote.get("52w_low") or 0) > 0 else None)
            or screener_data.get("lo_52w")
            or info.get("fiftyTwoWeekLow")
        )
        if hi_52w is None:
            hi_52w = _safe_float(hist["High"].max() if "High" in hist else None, round(live_price * 1.15, 2))
            data_gaps.append("range_52w.high")
        if lo_52w is None:
            lo_52w = _safe_float(hist["Low"].min() if "Low" in hist else None, round(live_price * 0.85, 2))
            data_gaps.append("range_52w.low")

        pct_from_high = round(((live_price - hi_52w) / hi_52w) * 100, 2) if (hi_52w and hi_52w > 0) else 0.0
        if hi_52w and lo_52w and hi_52w > lo_52w:
            pos_pct = round(((live_price - lo_52w) / (hi_52w - lo_52w)) * 100, 2)
        else:
            pos_pct = 50.0

        # Technicals
        # RVOL
        prior_vols = hist["Volume"].iloc[:-1] if "Volume" in hist and len(hist) > 1 else []
        avg_vol = float(prior_vols.mean()) if len(prior_vols) > 0 else 0
        if avg_vol > 0:
            rvol = round(volume / avg_vol, 2)
        else:
            rvol = 1.0
            data_gaps.append("technicals.rvol")

        # 20-day SMA or available window SMA
        sma = _safe_float(hist["Close"].mean() if "Close" in hist else None, live_price)
        price_vs_sma_pct = round(((live_price - sma) / sma) * 100, 2) if (sma and sma > 0) else 0.0

        # Window return
        first_close = _safe_float(hist["Close"].iloc[0] if "Close" in hist and len(hist) > 0 else None, live_price)
        window_return_pct = round(((live_price - first_close) / first_close) * 100, 2) if (first_close and first_close > 0) else 0.0

        swing_high = round(_safe_float(hist["High"].max() if "High" in hist else None, live_price * 1.05), 2)
        swing_low = round(_safe_float(hist["Low"].min() if "Low" in hist else None, live_price * 0.95), 2)

        if day_high and day_low and day_high > day_low:
            day_range_pos = round(((live_price - day_low) / (day_high - day_low)) * 100, 2)
        else:
            day_range_pos = 50.0

        # Trend definition
        if price_vs_sma_pct > 1.0 and window_return_pct > 0:
            trend = "up"
        elif price_vs_sma_pct < -1.0 and window_return_pct < 0:
            trend = "down"
        else:
            trend = "sideways"

        # Quantitative Classical Indicators (Weinstein, Minervini, Raschke, Zarattini ORB)
        close_series = hist["Close"] if "Close" in hist and len(hist) > 0 else None
        
        # 8 EMA & 8 EMA Slope (TRADEMOVES Intraday ORB + 8 EMA)
        if close_series is not None and len(close_series) >= 5:
            ema_8_series = close_series.ewm(span=8, adjust=False).mean()
            ema_8 = round(float(ema_8_series.iloc[-1]), 2)
            prev_ema_8 = round(float(ema_8_series.iloc[-2]), 2) if len(ema_8_series) >= 2 else ema_8
            ema_8_slope = "up" if ema_8 >= prev_ema_8 else "down"
        else:
            ema_8 = live_price
            prev_ema_8 = live_price
            ema_8_slope = "up" if price_vs_sma_pct >= 0 else "down"

        # 10 EMA & 10 EMA Slope (The Wealth Star - Rahul Katekar 10 EMA Pullback)
        if close_series is not None and len(close_series) >= 5:
            ema_10_series = close_series.ewm(span=10, adjust=False).mean()
            ema_10 = round(float(ema_10_series.iloc[-1]), 2)
            prev_ema_10 = round(float(ema_10_series.iloc[-2]), 2) if len(ema_10_series) >= 2 else ema_10
            ema_10_slope = "up" if ema_10 >= prev_ema_10 else "down"
        else:
            ema_10 = live_price
            prev_ema_10 = live_price
            ema_10_slope = "up" if price_vs_sma_pct >= 0 else "down"

        # 20 EMA
        if close_series is not None and len(close_series) >= 5:
            ema_20 = round(float(close_series.ewm(span=20, adjust=False).mean().iloc[-1]), 2)
        else:
            ema_20 = live_price

        # 50 SMA & 50 EMA
        if close_series is not None and len(close_series) >= 50:
            sma_50 = round(float(close_series.rolling(window=50).mean().iloc[-1]), 2)
            ema_50 = round(float(close_series.ewm(span=50, adjust=False).mean().iloc[-1]), 2)
        else:
            sma_50 = sma or live_price
            ema_50 = sma_50

        # RSI(14)
        if close_series is not None and len(close_series) >= 15:
            delta = close_series.diff()
            gain = delta.where(delta > 0, 0.0)
            loss = -delta.where(delta < 0, 0.0)
            avg_gain = gain.rolling(window=14, min_periods=14).mean().iloc[-1]
            avg_loss = loss.rolling(window=14, min_periods=14).mean().iloc[-1]
            if avg_loss == 0 or np.isnan(avg_loss):
                rsi_14 = 100.0 if (avg_gain and avg_gain > 0) else 50.0
            else:
                rs_val = avg_gain / avg_loss
                rsi_14 = round(100.0 - (100.0 / (1.0 + rs_val)), 2)
        else:
            rsi_14 = 50.0

        # 150 SMA (Stan Weinstein 30-week MA) & slope
        if close_series is not None and len(close_series) >= 150:
            sma_150_series = close_series.rolling(window=150).mean()
            sma_150 = round(float(sma_150_series.iloc[-1]), 2)
            sma_150_past = float(sma_150_series.iloc[-20]) if len(sma_150_series) >= 170 else float(sma_150_series.dropna().iloc[0])
            sma_150_rising = bool(sma_150 >= sma_150_past)
        else:
            sma_150 = sma_50
            sma_150_rising = bool(price_vs_sma_pct >= 0)

        # 200 SMA
        if close_series is not None and len(close_series) >= 200:
            sma_200 = round(float(close_series.rolling(window=200).mean().iloc[-1]), 2)
        else:
            sma_200 = sma_150

        # ADX(14), +DI, -DI (Linda Bradford Raschke Holy Grail)
        adx_14, plus_di, minus_di = compute_adx_and_di(hist, period=14)

        # 20-day high and low (for Turtle Soup 20-day liquidity sweeps and Minervini VCP)
        if len(hist) >= 21:
            high_20 = round(float(hist["High"].iloc[-21:-1].max()), 2)
            low_20 = round(float(hist["Low"].iloc[-21:-1].min()), 2)
            prev_high_20 = round(float(hist["High"].iloc[-22:-2].max()), 2) if len(hist) >= 22 else high_20
            prev_low_20 = round(float(hist["Low"].iloc[-22:-2].min()), 2) if len(hist) >= 22 else low_20
        else:
            high_20 = swing_high
            low_20 = swing_low
            prev_high_20 = high_20
            prev_low_20 = low_20

        # Minervini VCP base depth %
        vcp_base_depth_pct = round((abs(high_20 - low_20) / max(live_price, 0.01)) * 100.0, 2)

        # 3-Month Relative Momentum (63 trading days)
        if close_series is not None and len(close_series) >= 63:
            c_63 = float(close_series.iloc[-63])
            rs_3m_pct = round(((live_price - c_63) / c_63) * 100.0, 2) if c_63 > 0 else window_return_pct
        else:
            rs_3m_pct = window_return_pct

        # Real Intraday 15m VWAP + ORB Microstructure via Angel One SmartAPI
        intra_stats = None
        if candle_source == "ANGEL_ONE" and (symbol.endswith(".NS") or symbol.endswith(".BO")):
            try:
                from angel_data_client import compute_intraday_vwap_and_orb
                intra_stats = compute_intraday_vwap_and_orb(symbol)
                if intra_stats:
                    _bump_telemetry("angel_intraday_15m")
            except Exception as e_intra:
                logger.debug(f"Angel One 15m VWAP/ORB skipped for {symbol}: {e_intra}")

        rvol_5m = float(intra_stats["rvol_15m"]) if (intra_stats and intra_stats.get("rvol_15m")) else rvol

        # Analyst consensus
        consensus = info.get("recommendationKey")
        num_analysts = info.get("numberOfAnalystOpinions")
        target_mean = info.get("targetMeanPrice")
        target_low = info.get("targetLowPrice")
        target_high = info.get("targetHighPrice")

        if consensus is None:
            data_gaps.append("analyst.consensus")
        if num_analysts is None:
            data_gaps.append("analyst.num_analysts")
        if target_mean is None:
            data_gaps.append("analyst.target_mean")

        target_mean = _safe_float(target_mean, None)
        target_low = _safe_float(target_low, None)
        target_high = _safe_float(target_high, None)
        upside_pct = None
        if target_mean and live_price:
            upside_pct = round(((target_mean - live_price) / live_price) * 100, 2)

        # Estimate buy/hold/sell breakdown from recommendation key if not explicit
        buy_pct, hold_pct, sell_pct = None, None, None
        if consensus:
            c_lower = str(consensus).lower()
            if "strong_buy" in c_lower or "strongbuy" in c_lower:
                buy_pct, hold_pct, sell_pct = 85.0, 10.0, 5.0
            elif "buy" in c_lower:
                buy_pct, hold_pct, sell_pct = 75.0, 15.0, 10.0
            elif "hold" in c_lower:
                buy_pct, hold_pct, sell_pct = 30.0, 50.0, 20.0
            elif "sell" in c_lower or "underperform" in c_lower:
                buy_pct, hold_pct, sell_pct = 15.0, 25.0, 60.0
            else:
                buy_pct, hold_pct, sell_pct = 50.0, 30.0, 20.0
        else:
            data_gaps.append("analyst.buy_pct")

        # News: Google News RSS first (fast & Indian-focused); Yahoo news fallback only if needed
        news_items = fetch_google_news_rss(name or symbol.replace(".NS", ""), limit=4)
        if news_items:
            _bump_telemetry("google_news_rss")
        elif ticker is not None:
            try:
                raw_news = ticker.news
                if raw_news and isinstance(raw_news, list):
                    for n in raw_news[:5]:
                        title = n.get("title") or n.get("content", {}).get("title") or ""
                        publisher = n.get("publisher") or n.get("content", {}).get("provider", {}).get("displayName") or "News"
                        link = n.get("link") or n.get("content", {}).get("canonicalUrl", {}).get("url") or ""
                        if title:
                            news_items.append({
                                "title": title,
                                "publisher": publisher,
                                "sentiment": analyze_headline_sentiment(title),
                                "link": link
                            })
            except Exception:
                pass

        if not news_items:
            data_gaps.append("news")

        pos_count = sum(1 for n in news_items if n.get("sentiment") == "positive")
        neg_count = sum(1 for n in news_items if n.get("sentiment") == "negative")
        neu_count = sum(1 for n in news_items if n.get("sentiment") == "neutral")

        fundamentals = {
            "market_cap": screener_data.get("market_cap") or info.get("marketCap"),
            "pe_ratio": _safe_float(screener_data.get("pe_ratio") or info.get("trailingPE") or info.get("forwardPE")),
            "price_to_sales": _safe_float(info.get("priceToSalesTrailing12Months")),
            "roe": _safe_float(screener_data.get("roe") if screener_data.get("roe") is not None else info.get("returnOnEquity")),
            "roce": _safe_float(screener_data.get("roce")),
            "roa": _safe_float(info.get("returnOnAssets")),
            "revenue_growth": _safe_float(info.get("revenueGrowth")),
            "operating_margins": _safe_float(info.get("operatingMargins")),
            "debt_to_equity": _safe_float(info.get("debtToEquity")),
            "book_value": _safe_float(screener_data.get("book_value")),
            "dividend_yield": _safe_float(screener_data.get("dividend_yield")),
        }

        bundle = {
            "symbol": symbol,
            "name": name,
            "cap_segment": cap_segment,
            "sector": sector,
            "fundamentals": fundamentals,
            "data_source_primary": candle_source,
            "data_provenance": {
                "candles": candle_source,
                "live_quote": "ANGEL_ONE" if live_quote else candle_source,
                "fundamentals": funda_source,
                "news": "GOOGLE_NEWS_RSS" if news_items else "NONE",
                "intraday_vwap_orb": (intra_stats or {}).get("source", "NONE"),
            },
            "intraday_microstructure": intra_stats,
            "data_timestamp": str(hist.index[-1]) if not hist.empty else None,
            "price": {
                "live": live_price,
                "day_open": day_open,
                "day_high": day_high,
                "day_low": day_low,
                "prev_close": prev_close,
                "day_change_pct": day_change_pct,
                "volume": volume
            },
            "range_52w": {
                "high": hi_52w,
                "low": lo_52w,
                "pct_from_high": pct_from_high,
                "position_pct": pos_pct
            },
            "technicals": {
                "rvol": rvol,
                "price_vs_sma_pct": price_vs_sma_pct,
                "window_return_pct": window_return_pct,
                "swing_high": swing_high,
                "swing_low": swing_low,
                "day_range_position_pct": day_range_pos,
                "trend": trend,
                "ema_8": ema_8,
                "ema_8_slope": ema_8_slope,
                "prev_ema_8": prev_ema_8,
                "ema_10": ema_10,
                "ema_10_slope": ema_10_slope,
                "prev_ema_10": prev_ema_10,
                "ema_20": ema_20,
                "ema_50": ema_50,
                "sma_50": sma_50,
                "rsi_14": rsi_14,
                "sma_150": sma_150,
                "sma_150_rising": sma_150_rising,
                "sma_200": sma_200,
                "adx_14": adx_14,
                "plus_di": plus_di,
                "minus_di": minus_di,
                "high_20": high_20,
                "low_20": low_20,
                "prev_high_20": prev_high_20,
                "prev_low_20": prev_low_20,
                "vcp_base_depth_pct": vcp_base_depth_pct,
                "rs_3m_pct": rs_3m_pct,
                "rvol_5m": rvol_5m,
                "vwap": (intra_stats or {}).get("vwap"),
                "vwap_distance_pct": (intra_stats or {}).get("vwap_distance_pct"),
                "above_vwap": (intra_stats or {}).get("above_vwap"),
                "orb_high": (intra_stats or {}).get("orb_high"),
                "orb_low": (intra_stats or {}).get("orb_low"),
                "orb_breakout": (intra_stats or {}).get("orb_breakout"),
            },
            "analyst": {
                "consensus": consensus,
                "num_analysts": num_analysts,
                "buy_pct": buy_pct,
                "hold_pct": hold_pct,
                "sell_pct": sell_pct,
                "target_mean": target_mean,
                "target_low": target_low,
                "target_high": target_high,
                "upside_pct": upside_pct
            },
            "news": {
                "total": len(news_items),
                "positive": pos_count,
                "negative": neg_count,
                "neutral": neu_count,
                "recent": news_items
            },
            "data_gaps": data_gaps
        }
        return bundle
    except Exception as e:
        logger.error(f"Failed to fetch live bundle for {symbol}: {e}")
        return None


def resolve_company_name_to_ticker(query: str) -> Optional[str]:
    """Resolve full company name or search phrase into an NSE or BSE ticker symbol."""
    if not query:
        return None
    raw = query.strip()
    norm_key = re.sub(r'[^a-zA-Z0-9 ]', '', raw.lower()).strip()

    KNOWN_ALIASES = {
        "zomato": "ETERNAL.NS",
        "zomato ltd": "ETERNAL.NS",
        "zomato limited": "ETERNAL.NS",
        "eternal": "ETERNAL.NS",
        "eternal ltd": "ETERNAL.NS",
        "eternal limited": "ETERNAL.NS",
        "jio finance": "JIOFIN.NS",
        "jio financial": "JIOFIN.NS",
        "jio financial services": "JIOFIN.NS",
        "jio financial services ltd": "JIOFIN.NS",
        "dixon": "DIXON.NS",
        "dixon tech": "DIXON.NS",
        "dixon technologies": "DIXON.NS",
        "dixon technologies ltd": "DIXON.NS",
        "waaree": "WAAREEENER.NS",
        "waaree energies": "WAAREEENER.NS",
        "waaree energies ltd": "WAAREEENER.NS",
        "tata motors": "TMPV.NS",
        "tata motors ltd": "TMPV.NS",
        "tata motors passenger": "TMPV.NS",
        "tata motors commercial": "TMCV.NS",
        "tatamotors": "TMPV.NS",
        "tmpv": "TMPV.NS",
        "tmcv": "TMCV.NS",
        "reliance": "RELIANCE.NS",
        "reliance industries": "RELIANCE.NS",
        "reliance industries ltd": "RELIANCE.NS",
        "radico": "RADICO.NS",
        "radico khaitan": "RADICO.NS",
        "radico khaitan ltd": "RADICO.NS",
        "coforge": "COFORGE.NS",
        "cdsl": "CDSL.NS",
        "kpit": "KPITTECH.NS",
        "kpit tech": "KPITTECH.NS",
        "kpit technologies": "KPITTECH.NS",
    }
    if norm_key in KNOWN_ALIASES:
        return KNOWN_ALIASES[norm_key]
    for k, v in KNOWN_ALIASES.items():
        if k in norm_key:
            return v

    # Primary local SQLite ScripMaster resolution (< 1ms, zero external dependency)
    try:
        import scrip_master
        local_match = scrip_master.search_symbol_by_name(raw)
        if local_match:
            _bump_telemetry("scrip_master_resolutions")
            return local_match
    except Exception:
        pass

    def _query_yahoo(q_str: str) -> Optional[str]:
        try:
            url = f"https://query2.finance.yahoo.com/v1/finance/search?q={requests.utils.quote(q_str)}&quotesCount=10&newsCount=0"
            resp = _session.get(url, timeout=5).json()
            quotes = resp.get("quotes", [])
            # Priority 1: NSE (.NS)
            for q in quotes:
                sym = q.get("symbol", "")
                if sym.endswith(".NS"):
                    return sym
            # Priority 2: BSE (.BO)
            for q in quotes:
                sym = q.get("symbol", "")
                if sym.endswith(".BO"):
                    return sym
        except Exception:
            pass
        return None

    # Step 1: Direct query
    direct = _query_yahoo(raw)
    if direct:
        return direct

    # Step 2: Strip common corporate suffixes
    cleaned = re.sub(r'\b(ltd|limited|pvt|private|inc|corp|corporation|co|company|shares?|stocks?)\b', '', raw, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r'\s+', ' ', cleaned)
    if cleaned and cleaned.lower() != raw.lower():
        res = _query_yahoo(cleaned)
        if res:
            return res

    # Step 3: Common sector synonyms (finance <-> financial, auto <-> motors, tech <-> technologies)
    target = cleaned if cleaned else raw
    replacements = [
        (r'\bfinance\b', 'financial'),
        (r'\bfinancial\b', 'finance'),
        (r'\btechnologies\b', 'techno'),
        (r'\bauto\b', 'motors'),
        (r'\band\b', '&'),
        (r'&', 'and')
    ]
    for pattern, repl in replacements:
        subbed = re.sub(pattern, repl, target, flags=re.IGNORECASE).strip()
        if subbed.lower() != target.lower():
            res = _query_yahoo(subbed)
            if res:
                return res

    # Step 4: Multi-word prefix (e.g. 'jio finance' -> first word 'jio')
    words = target.split()
    if len(words) > 1 and len(words[0]) >= 3:
        res = _query_yahoo(words[0])
        if res:
            return res

    return None


def fetch_single_stock_evidence(ticker_input: str) -> Optional[Dict[str, Any]]:
    """
    On-demand single stock fetcher supporting both NSE (.NS) and BSE (.BO).
    Cleans user input:
      - 'DIXON' -> 'DIXON.NS'
      - 'Dixon Technologies' -> resolves to 'DIXON.NS'
      - '500325' -> '500325.BO' (BSE security code)
      - 'RELIANCE.BO' -> 'RELIANCE.BO'
    """
    raw = ticker_input.strip()
    if not raw:
        return None

    clean = raw.upper()

    # If user provided spaces or words (e.g. 'Dixon Technologies', 'State Bank of India')
    if " " in raw or len(raw.split()) > 1:
        resolved = resolve_company_name_to_ticker(raw)
        if resolved:
            clean = resolved.upper()

    if clean.endswith(".NS") or clean.endswith(".BO"):
        symbol = clean
    elif clean.isdigit():
        # Pure numeric ticker is BSE security code
        symbol = f"{clean}.BO"
    else:
        # Check direct NSE ticker first
        symbol = f"{clean}.NS"

    # Determine rough cap segment
    cap = "mid"
    large_caps = {"RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "BHARTIARTL.NS", "INFY.NS", "ITC.NS", "LT.NS", "SBIN.NS", "TATAMOTORS.NS"}
    if symbol in large_caps:
        cap = "large"

    bundle = get_live_evidence_bundle(symbol, cap)
    # If failed, try resolving via search API if not already tried
    if not bundle and " " not in raw:
        resolved = resolve_company_name_to_ticker(raw)
        if resolved and resolved != symbol:
            bundle = get_live_evidence_bundle(resolved, cap)
            if bundle:
                return bundle

    # If NSE ticker fails, attempt BSE fallback
    if not bundle and symbol.endswith(".NS"):
        bse_symbol = symbol.replace(".NS", ".BO")
        bundle = get_live_evidence_bundle(bse_symbol, cap)

    return bundle


def fetch_and_screen_universe(
    universe_path: str,
    shortlist_per_bucket: int = 4,
    progress_callback=None,
    sector_brief: Optional[Dict[str, Any]] = None,
) -> tuple[List[Dict[str, Any]], int]:
    """
    Two-Stage Institutional Universe Screener:
    Stage 1: Fast breadth ranking across buckets using Angel One SmartAPI live quotes
             (or liquid momentum ranking), selecting top contenders per bucket.
    Stage 2: Deep quantitative evidence bundling only for top contenders.
    Guarantees fast execution and non-empty candidates for agent panel debate.
    """
    universe = load_universe(universe_path)
    if not universe:
        universe = {"large": [], "mid": [], "small": []}

    all_bundles_by_bucket = {b: [] for b in universe.keys()}
    total_tickers = sum(len(tickers) for tickers in universe.values())
    total_scanned = 0

    # Stage 1: Fast Breadth Ranking (Angel One batch quotes across broad/rotating universe slices)
    candidate_symbols = []
    candidates_by_bucket = {}
    slice_window = int(time.time() // 300)

    for bucket, tickers in universe.items():
        if not tickers:
            candidates_by_bucket[bucket] = []
            continue
        batch_cap = max(shortlist_per_bucket * 6, 80)
        if len(tickers) <= batch_cap:
            subset = list(tickers)
        else:
            # Deterministic time-rotating stride through huge buckets (e.g. 2,357 small-caps)
            offset = (slice_window * batch_cap) % len(tickers)
            wrapped = tickers[offset:] + tickers[:offset]
            subset = wrapped[:batch_cap]
        candidates_by_bucket[bucket] = subset
        candidate_symbols.extend(subset)

    # Inject high-conviction Institutional Block Deals (> ₹10 Cr) & Volume Gainers (> 2x-15x)
    try:
        from nse_market_feed import get_institutional_momentum_candidates
        inst_cands = get_institutional_momentum_candidates()
        if inst_cands:
            candidates_by_bucket["institutional_momentum"] = inst_cands
            candidate_symbols.extend(inst_cands)
    except Exception as e_inst:
        logger.debug(f"NSE institutional feed screening error: {e_inst}")

    # Inject leaders from sectors confirmed GOING UP by upstream Sector Momentum Agent
    try:
        sec_tickers = (sector_brief or {}).get("rising_sector_tickers") or []
        if sec_tickers:
            candidates_by_bucket["rising_sector_leaders"] = list(sec_tickers)
            candidate_symbols.extend(sec_tickers)
    except Exception as e_sec:
        logger.debug(f"Sector Radar candidate injection error: {e_sec}")

    # Attempt ultra-fast batch quotes via Angel One
    quotes = {}
    try:
        from angel_data_client import get_angel_client
        client = get_angel_client()
        if client:
            quotes = client.get_batch_quotes(candidate_symbols)
    except Exception as e:
        logger.debug(f"Angel One batch screening fallback: {e}")

    # Rank each bucket by momentum and volume
    items_to_fetch = []
    for bucket, tickers in candidates_by_bucket.items():
        def _rank(sym):
            clean = sym.replace(".NS", "").replace(".BO", "")
            q = quotes.get(sym) or quotes.get(clean) or {}
            return (float(q.get("day_change_pct", 0.0)), int(q.get("volume", 0)))

        ranked = sorted(tickers, key=_rank, reverse=True)
        selected = ranked[:shortlist_per_bucket]
        for sym in selected:
            items_to_fetch.append((sym, bucket))

    # Stage 2: Deep Evidence Bundling in Parallel
    with ThreadPoolExecutor(max_workers=8) as executor:
        future_to_item = {
            executor.submit(get_live_evidence_bundle, symbol, bucket): (symbol, bucket)
            for symbol, bucket in items_to_fetch
        }
        for future in as_completed(future_to_item):
            symbol, bucket = future_to_item[future]
            total_scanned += 1
            if progress_callback:
                progress_callback("scanning", symbol, total_scanned, total_tickers)
            try:
                bundle = future.result()
                if bundle:
                    if sector_brief is not None:
                        try:
                            from sector_momentum_agent import SectorMomentumAgent
                            bundle["sector_agent_signal"] = SectorMomentumAgent().get_stock_sector_signal(
                                symbol,
                                sector_brief=sector_brief,
                                fallback_sector_hint=bundle.get("sector"),
                            )
                        except Exception:
                            pass
                    all_bundles_by_bucket[bucket].append(bundle)
            except Exception as e:
                logger.warning(f"Error fetching {symbol}: {e}")

    # Final sort per bucket
    shortlisted = []
    for bucket, bundles in all_bundles_by_bucket.items():
        sorted_bucket = sorted(
            bundles,
            key=lambda b: (b["price"]["day_change_pct"], b["technicals"]["rvol"]),
            reverse=True
        )
        shortlisted.extend(sorted_bucket[:shortlist_per_bucket])

    # Failsafe: If live feed returns 0 bundles (market closed, weekend, rate limit),
    # load high-conviction demo bundles so agent committee ALWAYS debates!
    if not shortlisted:
        demo_dir = os.path.join(os.path.dirname(universe_path), "demo_data")
        shortlisted = load_demo_data(demo_dir)
        logger.info(f"Market offline or zero live quotes; loaded {len(shortlisted)} high-conviction candidates for agent debate.")

    return shortlisted, total_tickers
