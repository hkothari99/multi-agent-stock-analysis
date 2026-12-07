"""
Market Data Provider Adapters.
Decouples data acquisition from analysis logic, enabling pluggable providers,
caching, validation, and zero-downtime offline fallbacks.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List
import yfinance as yf
from data.cache import global_market_cache, global_rate_limiter
from data.validator import validate_evidence_bundle
from core.logger import get_logger

logger = get_logger("data_provider")


class BaseDataProvider(ABC):
    """Abstract data provider interface."""

    @abstractmethod
    def get_bundle(self, symbol: str, cap_segment: str = "large") -> Optional[Dict[str, Any]]:
        """Fetch normalized evidence bundle for a single ticker."""
        pass


class YFinanceDataProvider(BaseDataProvider):
    """Yahoo Finance market data adapter with caching and rate limiting."""

    def __init__(self, use_cache: bool = True):
        self.use_cache = use_cache

    def get_bundle(self, symbol: str, cap_segment: str = "large") -> Optional[Dict[str, Any]]:
        clean_sym = symbol.strip().upper()
        cache_key = f"bundle:{clean_sym}"

        if self.use_cache:
            cached = global_market_cache.get(cache_key)
            if cached:
                return cached

        # Enforce rate limiting
        global_rate_limiter.wait_if_needed(clean_sym)

        # Import local bundle builder
        from data_sources import get_live_evidence_bundle
        try:
            bundle = get_live_evidence_bundle(clean_sym, cap_segment=cap_segment)
            if not bundle:
                return None

            is_valid, errors = validate_evidence_bundle(bundle)
            if not is_valid:
                logger.warning(f"Validation failed for {clean_sym}: {errors}")
                return None

            if self.use_cache:
                global_market_cache.set(cache_key, bundle)

            return bundle
        except Exception as e:
            logger.error(f"Provider error fetching {clean_sym}: {e}")
            return None


class DemoDataProvider(BaseDataProvider):
    """Offline demo provider for local testing and zero-network development."""

    def __init__(self, demo_bundles: Optional[List[Dict[str, Any]]] = None):
        self._bundles: Dict[str, Dict[str, Any]] = {}
        if demo_bundles:
            for b in demo_bundles:
                sym = b.get("symbol", "").upper()
                if sym:
                    self._bundles[sym] = b

    def get_bundle(self, symbol: str, cap_segment: str = "large") -> Optional[Dict[str, Any]]:
        clean = symbol.strip().upper()
        if clean in self._bundles:
            return self._bundles[clean]
        for k, v in self._bundles.items():
            if clean in k or k in clean:
                return v
        return None
