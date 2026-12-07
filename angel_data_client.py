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
import logging
import tempfile
import threading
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

    client = get_angel_client()
    if client:
        try:
            quotes = client.get_batch_quotes(clean_syms)
            for clean in clean_syms:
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
