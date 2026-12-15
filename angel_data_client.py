"""
Angel One SmartAPI Zero-Trust Read-Only Market Feed Client
============================================================
CRITICAL SECURITY ARCHITECTURE:
- Automated TOTP login: refreshes daily session automatically at runtime without daily manual copy-pasting.
- Read-Only Market Data Whitelist: only pulls live quotes, candles, and WebSocket ticks.
- PHYSICAL VETO: placeOrder, modifyOrder, cancelOrder, getHolding, getPosition are strictly blocked with Hard Exceptions.
- Zero portfolio introspection: Demat holdings and fund details are never queried.
"""

import os
import time
import logging
import tempfile
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
import pyotp

logger = logging.getLogger("AngelOneZeroTrustClient")
_SMARTCONNECT_INIT_LOCK = threading.Lock()


def _create_smartconnect_client(api_key: str):
    """Instantiate SmartConnect even when CWD (e.g. /app container mount) is read-only."""
    from SmartApi import SmartConnect

    try:
        os.makedirs("logs", exist_ok=True)
        return SmartConnect(api_key=api_key)
    except OSError:
        with _SMARTCONNECT_INIT_LOCK:
            prev_cwd = os.getcwd()
            try:
                os.chdir(tempfile.gettempdir())
                return SmartConnect(api_key=api_key)
            finally:
                try:
                    os.chdir(prev_cwd)
                except OSError:
                    pass

# Auto-load .env for standalone execution and worker sub-processes
def _auto_load_env():
    for base in [os.path.dirname(__file__), os.getcwd()]:
        env_path = os.path.join(base, ".env")
        if os.path.exists(env_path):
            try:
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            k = k.strip()
                            v = v.strip().strip("'\"")
                            if k and k not in os.environ:
                                os.environ[k] = v
                break
            except Exception:
                pass

_auto_load_env()

class ZeroTrustSecurityViolation(Exception):
    """Raised immediately if order placement or portfolio inspection is attempted."""
    pass

class AngelOneReadOnlyMarketClient:
    """
    Zero-Trust Angel One SmartAPI Client.
    Exclusively provides real-time tick streaming and market candles with zero trade rights.
    """
    def __init__(
        self,
        api_key: Optional[str] = None,
        client_code: Optional[str] = None,
        pin: Optional[str] = None,
        totp_key: Optional[str] = None
    ):
        self.api_key = api_key or os.getenv("ANGEL_API_KEY", "").strip()
        self.client_code = client_code or os.getenv("ANGEL_CLIENT_CODE", "").strip()
        self.pin = pin or os.getenv("ANGEL_PIN", "").strip()
        self.totp_key = totp_key or os.getenv("ANGEL_TOTP_KEY", "").strip()
        
        self.smart_api = None
        self.auth_token = None
        self.feed_token = None
        self.refresh_token = None
        self.is_authenticated = False
        self.read_only_enforced = True

    def authenticate_session(self) -> Dict[str, Any]:
        """
        Authenticate once using TOTP automation.
        Generates JWT session without requiring manual browser login or copy-pasting.
        """
        if not (self.api_key and self.client_code and self.pin and self.totp_key):
            return {
                "authenticated": False,
                "error": "Missing Angel One credentials in .env (ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_KEY)"
            }

        try:
            self.smart_api = _create_smartconnect_client(self.api_key)
            
            # Generate 6-digit TOTP dynamically
            totp = pyotp.TOTP(self.totp_key)
            current_totp = totp.now()

            data = self.smart_api.generateSession(self.client_code, self.pin, current_totp)
            if data and data.get("status"):
                self.auth_token = data.get("data", {}).get("jwtToken")
                self.feed_token = self.smart_api.getfeedToken()
                self.refresh_token = data.get("data", {}).get("refreshToken")
                self.is_authenticated = True
                logger.info("Angel One SmartAPI authenticated successfully (READ-ONLY Mode).")
                return {"authenticated": True, "feed_token_available": bool(self.feed_token)}
            else:
                msg = data.get("message", "Unknown authentication error")
                logger.error(f"Angel One auth failed: {msg}")
                return {"authenticated": False, "error": msg}
        except Exception as e:
            logger.error(f"Angel One session error: {e}")
            return {"authenticated": False, "error": str(e)}

    def get_live_quote(self, symbol_or_token: str, exchange: str = "NSE") -> Dict[str, Any]:
        """Fetch public market LTP and OHLC for a symbol (e.g. 'RELIANCE') or token (e.g. '2885')."""
        if not self.is_authenticated:
            auth_res = self.authenticate_session()
            if not auth_res.get("authenticated"):
                return {"error": auth_res.get("error")}

        # Auto-resolve symbol to numeric token if needed
        token = symbol_or_token
        if not str(symbol_or_token).isdigit():
            try:
                import scrip_master
                resolved = scrip_master.get_token_for_symbol(symbol_or_token, exchange)
                if resolved:
                    token = resolved
            except Exception as e:
                logger.warning(f"Failed to resolve token for {symbol_or_token}: {e}")

        try:
            quote_data = self.smart_api.getMarketData(
                mode="FULL",
                exchangeTokens={exchange: [str(token)]}
            )
            return quote_data
        except Exception as e:
            return {"error": str(e)}

    def get_batch_quotes(self, symbols: List[str], exchange: str = "NSE") -> Dict[str, Dict[str, Any]]:
        """
        Ultra-fast batch quote fetcher for up to hundreds of symbols via Angel One SmartAPI.
        Chunks into batches of 40 tokens to stay well within SmartAPI payload limits.
        Returns a normalized dict keyed by both raw symbol and symbol.NS.
        """
        if not self.is_authenticated:
            auth_res = self.authenticate_session()
            if not auth_res.get("authenticated"):
                logger.warning(
                    f"Angel One SmartAPI session authentication failed: {auth_res.get('error')} -> "
                    f"Falling back to alternate data sources."
                )
                return {}

        try:
            import scrip_master
        except Exception as e:
            logger.warning(f"Could not import scrip_master: {e}")
            return {}

        token_to_syms = {}
        tokens_to_fetch = []
        for s in symbols:
            clean = s.upper().replace(".NS", "").replace(".BO", "").replace("-EQ", "")
            tok = scrip_master.get_token_for_symbol(clean, exchange)
            if tok:
                if tok not in token_to_syms:
                    token_to_syms[tok] = []
                    tokens_to_fetch.append(tok)
                token_to_syms[tok].extend([clean, f"{clean}.NS"])

        results = {}
        if not tokens_to_fetch:
            return results

        chunk_size = 40
        for i in range(0, len(tokens_to_fetch), chunk_size):
            chunk = tokens_to_fetch[i : i + chunk_size]
            try:
                res = self.smart_api.getMarketData(mode="FULL", exchangeTokens={exchange: chunk})
                
                # Proactive Token Expiration Recovery (e.g. AG8001 / Invalid Token at midnight reset)
                if res and (not res.get("status")) and (
                    str(res.get("errorCode")) in ("AG8001", "AG8002", "AG8003", "AB1004")
                    or "token" in str(res.get("message", "")).lower()
                ):
                    logger.info(f"Angel One session expired ({res.get('message')}, code={res.get('errorCode')}). Performing automated TOTP re-authentication...")
                    self.is_authenticated = False
                    auth_res = self.authenticate_session()
                    if auth_res.get("authenticated"):
                        res = self.smart_api.getMarketData(mode="FULL", exchangeTokens={exchange: chunk})

                if res and res.get("status"):
                    fetched = res.get("data", {}).get("fetched", [])
                    for item in fetched:
                        tok = str(item.get("symbolToken"))
                        quote_obj = {
                            "symbol": item.get("tradingSymbol", "").replace("-EQ", ""),
                            "token": tok,
                            "ltp": float(item.get("ltp") or 0.0),
                            "open": float(item.get("open") or 0.0),
                            "high": float(item.get("high") or 0.0),
                            "low": float(item.get("low") or 0.0),
                            "close": float(item.get("close") or 0.0),
                            "net_change": float(item.get("netChange") or 0.0),
                            "day_change_pct": float(item.get("percentChange") or 0.0),
                            "volume": int(item.get("tradeVolume") or 0),
                            "52w_high": float(item.get("52WeekHigh") or 0.0),
                            "52w_low": float(item.get("52WeekLow") or 0.0),
                        }
                        mapped_syms = token_to_syms.get(tok, [quote_obj["symbol"]])
                        for ms in mapped_syms:
                            results[ms] = quote_obj
            except Exception as e:
                logger.warning(f"Error in Angel One batch quote chunk {i}: {e}")

        return results

    # =========================================================================
    # ZERO-TRUST SECURITY FIREWALL: PROHIBITED ENDPOINTS HARD BLOCKED
    # =========================================================================
    def place_order(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("ORDER EXECUTION IS FORBIDDEN: place_order() is physically blocked in AngelOneReadOnlyMarketClient.")

    def modify_order(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("ORDER MODIFICATION IS FORBIDDEN: modify_order() is physically blocked.")

    def cancel_order(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("ORDER CANCELLATION IS FORBIDDEN: cancel_order() is physically blocked.")

    def get_holdings(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("PORTFOLIO INTROSPECTION IS FORBIDDEN: get_holdings() is physically blocked.")

    def get_positions(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("POSITION INTROSPECTION IS FORBIDDEN: get_positions() is physically blocked.")


# =========================================================================
# GLOBAL SINGLETON CLIENT & REAL-TIME HELPERS
# =========================================================================
import threading

_global_angel_client: Optional[AngelOneReadOnlyMarketClient] = None
_client_lock = threading.Lock()
_candle_rate_lock = threading.Lock()
_last_candle_call_ts: float = 0.0
_CANDLE_CACHE: Dict[str, Dict[str, Any]] = {}
_CANDLE_CACHE_TTL_DAY = 900      # 15 min cache for daily candles
_CANDLE_CACHE_TTL_INTRA = 180    # 3 min cache for 15-min intraday candles
_WS_LOCK = threading.Lock()
_WS_LTP_CACHE: Dict[str, Dict[str, Any]] = {}
_WS_INSTANCE: Any = None
_WS_THREAD: Optional[threading.Thread] = None
_WS_SUBSCRIBED_TOKENS: set = set()

def get_angel_client() -> Optional[AngelOneReadOnlyMarketClient]:
    """Thread-safe singleton accessor for authenticated Angel One SmartAPI client."""
    global _global_angel_client
    with _client_lock:
        if _global_angel_client is None:
            try:
                c = AngelOneReadOnlyMarketClient()
                res = c.authenticate_session()
                if res.get("authenticated"):
                    _global_angel_client = c
                else:
                    logger.debug(f"Angel One credentials not active or login failed: {res.get('error')}")
            except Exception as e:
                logger.debug(f"Angel One client init error: {e}")
        elif not _global_angel_client.is_authenticated:
            try:
                res = _global_angel_client.authenticate_session()
                if not res.get("authenticated"):
                    logger.debug(f"Angel One re-authentication failed: {res.get('error')}")
            except Exception as e:
                logger.debug(f"Angel One re-authentication exception: {e}")
        return _global_angel_client


def get_realtime_batch_ohlc(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    """
    Sub-millisecond batch OHLC + LTP fetcher.
    Attempts Angel One SmartAPI FULL quote first (returns live Open, High, Low, Close, LTP).
    Falls back gracefully to yfinance daily bar for any missing symbols or cloud environments.
    Returns dict keyed by both exact requested symbol and normalized uppercase NSE symbol.
    """
    results: Dict[str, Dict[str, Any]] = {}
    if not symbols:
        return results

    # Normalize requested symbols mapping: exact -> clean
    clean_map: Dict[str, List[str]] = {}
    for s in symbols:
        if not s:
            continue
        clean = s.upper().replace(".NS", "").replace(".BO", "").replace("-EQ", "").strip()
        if clean:
            clean_map.setdefault(clean, []).append(s)

    clean_syms = list(clean_map.keys())
    if not clean_syms:
        return results

    # Priority 0: Fresh SmartWebSocketV2 streaming ticks (< 15s old)
    now_ts = time.time()
    with _WS_LOCK:
        for clean in list(clean_syms):
            ws_tick = _WS_LTP_CACHE.get(clean)
            if ws_tick and (now_ts - float(ws_tick.get("ts", 0.0))) < 15.0 and float(ws_tick.get("ltp") or 0.0) > 0:
                entry = dict(ws_tick)
                results[clean] = entry
                for orig in clean_map[clean]:
                    results[orig] = entry

    rem_syms = [c for c in clean_syms if c not in results]
    if not rem_syms:
        return results

    client = get_angel_client()
    if client:
        try:
            quotes = client.get_batch_quotes(rem_syms)
            for clean in rem_syms:
                q = quotes.get(clean) or quotes.get(f"{clean}.NS")
                if q and float(q.get("ltp") or 0.0) > 0:
                    ltp = float(q["ltp"])
                    ohlc_entry = {
                        "symbol": clean,
                        "ltp": ltp,
                        "open": float(q.get("open") or ltp),
                        "high": float(q.get("high") or ltp),
                        "low": float(q.get("low") or ltp),
                        "close": float(q.get("close") or ltp),
                        "day_change_pct": float(q.get("day_change_pct") or 0.0),
                        "volume": int(q.get("volume") or 0),
                        "source": "ANGEL_ONE",
                    }
                    results[clean] = ohlc_entry
                    for orig in clean_map[clean]:
                        results[orig] = ohlc_entry
        except Exception as e:
            logger.warning(f"Angel One SmartAPI batch OHLC error: {e} -> Falling back to Yahoo Finance.")

    missing = [clean for clean in clean_syms if clean not in results]
    if missing:
        logger.info(
            f"Market OHLC feed: {len(clean_syms) - len(missing)}/{len(clean_syms)} from Angel One SmartAPI, "
            f"{len(missing)} falling back to Yahoo Finance."
        )
        import yfinance as yf
        for clean in missing:
            try:
                t = yf.Ticker(f"{clean}.NS")
                hist = t.history(period="5d")
                if not hist.empty:
                    last = hist.iloc[-1]
                    close_val = float(last["Close"])
                    prev_close = float(hist["Close"].iloc[-2]) if len(hist) >= 2 else close_val
                    chg_pct = round(((close_val - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
                    ohlc_entry = {
                        "symbol": clean,
                        "ltp": close_val,
                        "open": float(last["Open"]),
                        "high": float(last["High"]),
                        "low": float(last["Low"]),
                        "close": close_val,
                        "day_date": str(hist.index[-1])[:10],
                        "day_change_pct": chg_pct,
                        "volume": int(last.get("Volume") or 0),
                        "source": "YFINANCE",
                    }
                    results[clean] = ohlc_entry
                    for orig in clean_map[clean]:
                        results[orig] = ohlc_entry
            except Exception as ex:
                logger.debug(f"Yahoo Finance fallback failed for {clean}: {ex}")

    return results


def get_realtime_batch_ltp(symbols: List[str]) -> Dict[str, float]:
    """
    Sub-millisecond batch LTP fetcher.
    Attempts Angel One SmartAPI first, falls back gracefully to yfinance.
    """
    ohlc = get_realtime_batch_ohlc(symbols)
    results: Dict[str, float] = {}
    for s in symbols:
        entry = ohlc.get(s) or ohlc.get(s.upper().replace(".NS", "").replace(".BO", "").strip())
        if entry and entry.get("ltp"):
            results[s] = float(entry["ltp"])
    return results


def get_realtime_ltp(symbol: str) -> Optional[float]:
    """Get single realtime price with Angel One priority and yfinance fallback."""
    batch = get_realtime_batch_ltp([symbol])
    return batch.get(symbol)


def get_angel_historical_df(
    symbol: str,
    days: int = 365,
    interval: str = "ONE_DAY",
    exchange: str = "NSE",
    force_refresh: bool = False,
    client: Optional[AngelOneReadOnlyMarketClient] = None,
):
    """
    Fetches historical OHLCV candles from Angel One SmartAPI `getCandleData()`
    with built-in rate-limit pacing (0.38s/req), session recovery, and 15m caching.
    Returns a yfinance-compatible DataFrame (Open, High, Low, Close, Volume) or None.
    """
    import pandas as pd
    if not symbol:
        return None

    clean_req = symbol.upper().strip()
    inferred_exch = "BSE" if clean_req.endswith(".BO") else exchange

    cli = client or get_angel_client()
    if not cli or not getattr(cli, "smart_api", None):
        return None

    try:
        import scrip_master
        tok = scrip_master.get_token_for_symbol(clean_req, inferred_exch)
        if not tok and inferred_exch != "NSE":
            tok = scrip_master.get_token_for_symbol(clean_req, "NSE")
            if tok:
                inferred_exch = "NSE"
    except Exception as e:
        logger.debug(f"Token resolution failed for {symbol}: {e}")
        return None

    if not tok:
        return None

    ttl = _CANDLE_CACHE_TTL_DAY if interval == "ONE_DAY" else _CANDLE_CACHE_TTL_INTRA
    cache_key = f"{inferred_exch}:{tok}:{interval}:{days}"
    if not force_refresh:
        cached = _CANDLE_CACHE.get(cache_key)
        if cached and (time.time() - cached["ts"]) < ttl:
            return cached["df"].copy()

    # SmartAPI intraday intervals typically allow shorter lookbacks; cap safely
    lookback = int(days)
    if interval in ("FIVE_MINUTE", "FIFTEEN_MINUTE", "ONE_MINUTE"):
        lookback = min(lookback, 25)

    to_dt = datetime.now()
    from_dt = to_dt - timedelta(days=lookback)
    params = {
        "exchange": inferred_exch,
        "symboltoken": str(tok),
        "interval": interval,
        "fromdate": from_dt.strftime("%Y-%m-%d %H:%M"),
        "todate": to_dt.strftime("%Y-%m-%d %H:%M"),
    }

    global _last_candle_call_ts
    rows = None
    for attempt in range(3):
        with _candle_rate_lock:
            wait = 0.50 - (time.time() - _last_candle_call_ts)
            if wait > 0:
                time.sleep(wait)
            try:
                res = cli.smart_api.getCandleData(params)
            except Exception as exc:
                _last_candle_call_ts = time.time()
                err_str = str(exc).lower()
                if "exceeding access rate" in err_str or "rate" in err_str or "too many" in err_str:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                if "token" in err_str or "ag8001" in err_str:
                    cli.is_authenticated = False
                    cli.authenticate_session()
                    continue
                logger.debug(f"Angel One getCandleData exception for {symbol}: {exc}")
                return None
            _last_candle_call_ts = time.time()

        if isinstance(res, dict) and res.get("status") and res.get("data"):
            rows = res["data"]
            break

        msg = str((res or {}).get("message", "")).lower() if isinstance(res, dict) else ""
        code = str((res or {}).get("errorcode") or (res or {}).get("errorCode") or "").upper() if isinstance(res, dict) else ""
        if code in ("AG8001", "AG8002", "AG8003", "AB1004") or "token" in msg:
            cli.is_authenticated = False
            if cli.authenticate_session().get("authenticated"):
                continue
        elif code == "AB1021" or "rate" in msg or "too many" in msg:
            time.sleep(1.0 * (attempt + 1))
            continue
        else:
            break

    if not rows:
        return None

    try:
        df = pd.DataFrame(rows, columns=["Datetime", "Open", "High", "Low", "Close", "Volume"])
        df["Datetime"] = pd.to_datetime(df["Datetime"])
        df = df.set_index("Datetime").sort_index()
        for col in ["Open", "High", "Low", "Close", "Volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["Close"])
        if df.empty:
            return None
        _CANDLE_CACHE[cache_key] = {"ts": time.time(), "df": df.copy()}
        return df
    except Exception as e:
        logger.debug(f"Failed to parse Angel One candle DataFrame for {symbol}: {e}")
        return None


def compute_intraday_vwap_and_orb(
    symbol: str,
    client: Optional[AngelOneReadOnlyMarketClient] = None,
) -> Optional[Dict[str, Any]]:
    """
    Computes genuine intraday institutional microstructure from Angel One 15-min candles:
      - Session VWAP & distance from VWAP (%)
      - 15-Minute Opening Range High / Low (first candle of latest trading day)
      - ORB Breakout confirmation & First-Hour Relative Volume (rvol_intraday)
    """
    df = get_angel_historical_df(symbol, days=5, interval="FIFTEEN_MINUTE", client=client)
    if df is None or df.empty:
        return None

    try:
        latest_day = df.index.date[-1]
        today_df = df[df.index.date == latest_day]
        prior_df = df[df.index.date < latest_day]
        if today_df.empty:
            return None

        typical = (today_df["High"] + today_df["Low"] + today_df["Close"]) / 3.0
        vol_sum = float(today_df["Volume"].sum())
        if vol_sum > 0:
            vwap = round(float((typical * today_df["Volume"]).sum() / vol_sum), 2)
        else:
            vwap = round(float(typical.mean()), 2)

        last_price = float(today_df["Close"].iloc[-1])
        orb_high = round(float(today_df["High"].iloc[0]), 2)
        orb_low = round(float(today_df["Low"].iloc[0]), 2)
        vwap_dist_pct = round(((last_price - vwap) / vwap) * 100.0, 2) if vwap > 0 else 0.0

        # Compare today's first candle volume vs average prior-day first-candle volume
        first_bar_vol = float(today_df["Volume"].iloc[0] or 0.0)
        rvol_15m = 1.0
        if not prior_df.empty:
            prior_first_vols = prior_df.groupby(prior_df.index.date)["Volume"].first()
            avg_prior = float(prior_first_vols.mean() or 0.0)
            if avg_prior > 0:
                rvol_15m = round(first_bar_vol / avg_prior, 2)

        return {
            "session_date": str(latest_day),
            "vwap": vwap,
            "vwap_distance_pct": vwap_dist_pct,
            "above_vwap": bool(last_price >= vwap),
            "orb_high": orb_high,
            "orb_low": orb_low,
            "orb_breakout": bool(last_price > orb_high and last_price >= vwap),
            "orb_breakdown": bool(last_price < orb_low),
            "rvol_15m": rvol_15m,
            "bars_today": int(len(today_df)),
            "source": "ANGEL_ONE_15M",
        }
    except Exception as e:
        logger.debug(f"Intraday VWAP/ORB calc error for {symbol}: {e}")
        return None


def fetch_ohlcv_angel_first(
    symbol: str,
    days: int = 365,
    interval: str = "ONE_DAY",
    exchange: str = "NSE",
    fallback_to_yahoo: bool = True,
    force_refresh: bool = False,
):
    """
    Canonical project-wide OHLCV DataFrame fetcher:
      1. Primary: Angel One SmartAPI `getCandleData` (normalized Open/High/Low/Close/Volume)
      2. Fallback (only if Angel One unavailable/empty): Yahoo Finance `yfinance`
    Ensures every scanner, risk check, backtest, and monitor uses Angel One first.
    """
    import pandas as pd

    df = get_angel_historical_df(
        symbol,
        days=days,
        interval=interval,
        exchange=exchange,
        force_refresh=force_refresh,
    )
    if df is not None and not df.empty:
        return df

    if not fallback_to_yahoo or not symbol:
        return None

    yf_interval_map = {
        "ONE_DAY": "1d",
        "ONE_MINUTE": "1m",
        "FIVE_MINUTE": "5m",
        "FIFTEEN_MINUTE": "15m",
        "ONE_HOUR": "1h",
    }
    yf_interval = yf_interval_map.get(interval, "1d")
    period = "5d" if yf_interval in ("1m", "5m") else ("1mo" if yf_interval in ("15m", "1h") else ("2y" if days > 370 else ("1y" if days > 180 else ("6mo" if days > 90 else ("3mo" if days > 30 else "1mo")))))
    try:
        import yfinance as yf
        yf_sym = symbol.strip().upper()
        if not yf_sym.startswith("^") and "." not in yf_sym and "=" not in yf_sym:
            yf_sym = f"{yf_sym}.BO" if str(exchange).upper() == "BSE" else f"{yf_sym}.NS"
        t = yf.Ticker(yf_sym)
        hist = t.history(period=period, interval=yf_interval)
        if hist is not None and not hist.empty:
            return hist
    except Exception as e:
        logger.debug(f"OHLCV Yahoo fallback error for {symbol}: {e}")
    return None


def start_live_tick_stream(symbols: List[str]) -> Dict[str, Any]:
    """
    Starts / updates background Angel One SmartWebSocketV2 live LTP stream
    for open positions & watchlist symbols. Non-blocking and safe if offline.
    """
    global _WS_INSTANCE, _WS_THREAD
    if not symbols:
        return {"started": False, "reason": "no symbols"}

    cli = get_angel_client()
    if not cli or not cli.auth_token or not cli.feed_token:
        return {"started": False, "reason": "Angel One session not authenticated"}

    try:
        import scrip_master
        token_to_sym: Dict[str, str] = {}
        for s in symbols:
            clean = s.upper().replace(".NS", "").replace(".BO", "").replace("-EQ", "").strip()
            tok = scrip_master.get_token_for_symbol(clean, "NSE")
            if tok and clean:
                token_to_sym[str(tok)] = clean

        if not token_to_sym:
            return {"started": False, "reason": "no tokens resolved"}

        new_tokens = list(token_to_sym.keys())
        with _WS_LOCK:
            if _WS_INSTANCE is not None and _WS_THREAD is not None and _WS_THREAD.is_alive():
                missing = [t for t in new_tokens if t not in _WS_SUBSCRIBED_TOKENS]
                if missing:
                    _WS_INSTANCE.subscribe("live_mon", 2, [{"exchangeType": 1, "tokens": missing}])
                    _WS_SUBSCRIBED_TOKENS.update(missing)
                return {"started": True, "subscribed": len(_WS_SUBSCRIBED_TOKENS), "mode": "updated"}

            from SmartApi.smartWebSocketV2 import SmartWebSocketV2
            sws = SmartWebSocketV2(cli.auth_token, cli.api_key, cli.client_code, cli.feed_token)

            def _on_data(_wsapp, msg):
                try:
                    if not isinstance(msg, dict):
                        return
                    tok = str(msg.get("token") or "")
                    sym = token_to_sym.get(tok)
                    if not sym:
                        return
                    raw_ltp = float(msg.get("last_traded_price") or 0.0)
                    ltp = raw_ltp / 100.0 if raw_ltp > 0 else 0.0
                    if ltp <= 0:
                        return
                    close_p = float(msg.get("closed_price") or 0.0) / 100.0 or ltp
                    chg_pct = round(((ltp - close_p) / close_p) * 100.0, 2) if close_p > 0 else 0.0
                    with _WS_LOCK:
                        _WS_LTP_CACHE[sym] = {
                            "symbol": sym,
                            "ltp": ltp,
                            "open": (float(msg.get("open_price_of_the_day") or 0.0) / 100.0) or ltp,
                            "high": (float(msg.get("high_price_of_the_day") or 0.0) / 100.0) or ltp,
                            "low": (float(msg.get("low_price_of_the_day") or 0.0) / 100.0) or ltp,
                            "close": close_p,
                            "day_change_pct": chg_pct,
                            "volume": int(msg.get("volume_trade_for_the_day") or 0),
                            "ts": time.time(),
                            "source": "ANGEL_ONE_WS",
                        }
                except Exception:
                    pass

            def _on_open(_wsapp):
                try:
                    sws.subscribe("live_mon", 2, [{"exchangeType": 1, "tokens": new_tokens}])
                except Exception as exc:
                    logger.debug(f"SmartWebSocketV2 subscribe warning: {exc}")

            sws.on_open = _on_open
            sws.on_data = _on_data
            sws.on_error = lambda _ws, err: logger.debug(f"SmartWebSocketV2 error: {err}")
            sws.on_close = lambda _ws: logger.debug("SmartWebSocketV2 closed.")

            _WS_INSTANCE = sws
            _WS_SUBSCRIBED_TOKENS.clear()
            _WS_SUBSCRIBED_TOKENS.update(new_tokens)
            _WS_THREAD = threading.Thread(target=sws.connect, daemon=True, name="angel-ws-v2")
            _WS_THREAD.start()
            return {"started": True, "subscribed": len(new_tokens), "mode": "connected"}
    except Exception as e:
        logger.debug(f"SmartWebSocketV2 unavailable: {e}")
        return {"started": False, "reason": str(e)}


def get_ws_stream_stats() -> Dict[str, Any]:
    """Returns health & fresh tick count for Angel One SmartWebSocketV2 stream."""
    now_ts = time.time()
    with _WS_LOCK:
        fresh = sum(1 for v in _WS_LTP_CACHE.values() if (now_ts - float(v.get("ts", 0.0))) < 30.0)
        alive = bool(_WS_THREAD is not None and _WS_THREAD.is_alive())
        return {
            "ws_alive": alive,
            "subscribed_tokens": len(_WS_SUBSCRIBED_TOKENS),
            "cached_symbols": len(_WS_LTP_CACHE),
            "fresh_ticks_30s": fresh,
        }
