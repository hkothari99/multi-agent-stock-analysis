"""
DhanHQ Zero-Trust Read-Only Market Feed Client
================================================
CRITICAL SECURITY ARCHITECTURE:
- Strictly enforces READ-ONLY access to public market ticks and candles.
- Physically rejects and raises Hard Exceptions for any calls to /orders, /holdings, /positions, or /funds.
- Does NOT store or transmit personal details, Demat holdings, or portfolio balances.
"""

import os
import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger("DhanZeroTrustClient")

FORBIDDEN_ENDPOINTS = {
    "/orders",
    "/orders/slicing",
    "/holdings",
    "/positions",
    "/funds",
    "/ledger",
    "/profile",
    "/edis",
    "/portfolio"
}

ALLOWED_MARKET_FEED_ENDPOINTS = {
    "/marketfeed/ltp",
    "/marketfeed/ohlc",
    "/marketfeed/quote",
    "/charts/historical",
    "/charts/intraday",
    "/instruments"
}

class ZeroTrustSecurityViolation(Exception):
    """Raised immediately if any prohibited operation or endpoint is accessed."""
    pass


class DhanReadOnlyMarketFeedClient:
    """
    Zero-Trust DhanHQ Client designed exclusively for real-time market data streaming.
    Guarantees no trade execution, no portfolio introspection, and no Demat access.
    """
    def __init__(self, client_id: Optional[str] = None, access_token: Optional[str] = None):
        self.client_id = client_id or os.getenv("DHAN_CLIENT_ID", "").strip()
        self.access_token = access_token or os.getenv("DHAN_ACCESS_TOKEN", "").strip()
        self.base_url = "https://api.dhan.co/v2"
        self.ws_url = "wss://api-feed.dhan.co"
        self.read_only_enforced = True

    def _guard_endpoint(self, endpoint: str):
        """Enforce strict endpoint whitelist."""
        clean_ep = endpoint.strip().lower()
        for forbidden in FORBIDDEN_ENDPOINTS:
            if forbidden in clean_ep:
                error_msg = f"ZERO-TRUST SECURITY VETO: Prohibited endpoint access attempted: '{endpoint}'. This client is strictly READ-ONLY market feed."
                logger.critical(error_msg)
                raise ZeroTrustSecurityViolation(error_msg)
        
        # Check against allowed list
        is_allowed = any(clean_ep.startswith(allowed) or allowed in clean_ep for allowed in ALLOWED_MARKET_FEED_ENDPOINTS)
        if not is_allowed:
            raise ZeroTrustSecurityViolation(f"ZERO-TRUST VETO: Endpoint '{endpoint}' is not in the approved Market Feed whitelist.")

    def get_live_quote(self, security_id: str, exchange_segment: str = "NSE_EQ") -> Dict[str, Any]:
        """
        Fetch public market quote (LTP, OHLC, Volume) for a single ticker.
        Zero personal data involved.
        """
        endpoint = "/marketfeed/quote"
        self._guard_endpoint(endpoint)
        
        if not self.access_token or not self.client_id:
            return {"error": "Dhan credentials not configured in .env", "authenticated": False}

        import requests
        url = f"{self.base_url}{endpoint}"
        headers = {
            "access-token": self.access_token,
            "client-id": self.client_id,
            "Content-Type": "application/json"
        }
        payload = {
            exchange_segment: [int(security_id) if str(security_id).isdigit() else security_id]
        }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=5)
            if resp.status_code == 200:
                return resp.json()
            return {"error": f"Dhan API returned HTTP {resp.status_code}", "raw": resp.text}
        except Exception as e:
            return {"error": str(e)}

    # Explicit blocked stubs to guarantee IDE and agent level safety
    def place_order(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("ORDER EXECUTION IS IMPOSSIBLE: place_order() is physically blocked in this client.")

    def cancel_order(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("ORDER MODIFICATION IS IMPOSSIBLE: cancel_order() is physically blocked in this client.")

    def get_holdings(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("PORTFOLIO INTROSPECTION IS IMPOSSIBLE: get_holdings() is physically blocked in this client.")

    def get_positions(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("POSITION INTROSPECTION IS IMPOSSIBLE: get_positions() is physically blocked in this client.")

    def get_funds(self, *args, **kwargs):
        raise ZeroTrustSecurityViolation("FUNDS ACCESS IS IMPOSSIBLE: get_funds() is physically blocked in this client.")
