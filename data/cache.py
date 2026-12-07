"""
Thread-Safe In-Memory Cache & Provider Rate Limiter.
Prevents duplicate HTTP requests and safeguards against vendor rate limits.
"""

import time
import threading
from typing import Dict, Any, Optional, Tuple


class MarketDataCache:
    """Thread-safe in-memory cache with Time-To-Live (TTL) expiration."""

    def __init__(self, default_ttl_seconds: int = 300):
        self.default_ttl = default_ttl_seconds
        self._cache: Dict[str, Tuple[Any, float]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Any]:
        """Retrieve value if unexpired; returns None if expired or absent."""
        with self._lock:
            record = self._cache.get(key)
            if not record:
                return None
            val, expiry = record
            if time.time() > expiry:
                self._cache.pop(key, None)
                return None
            return val

    def set(self, key: str, value: Any, ttl_seconds: Optional[int] = None):
        """Store value with specified or default TTL."""
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        expiry = time.time() + ttl
        with self._lock:
            self._cache[key] = (value, expiry)

    def clear(self):
        """Clear all cached items."""
        with self._lock:
            self._cache.clear()

    def size(self) -> int:
        """Return number of currently stored keys."""
        with self._lock:
            return len(self._cache)


class SymbolRateLimiter:
    """Enforces minimum interval between consecutive queries for a given symbol."""

    def __init__(self, min_interval_seconds: float = 1.0):
        self.min_interval = min_interval_seconds
        self._last_access: Dict[str, float] = {}
        self._lock = threading.Lock()

    def wait_if_needed(self, symbol: str):
        """Sleeps the calling thread if cooldown interval has not elapsed."""
        with self._lock:
            last = self._last_access.get(symbol, 0.0)
            now = time.time()
            elapsed = now - last
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_access[symbol] = time.time()


# Global singleton cache instance
global_market_cache = MarketDataCache(default_ttl_seconds=300)
global_rate_limiter = SymbolRateLimiter(min_interval_seconds=0.3)
