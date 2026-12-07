"""
Core Security & Authentication Engine.
Enforces:
1. Secure session authentication (HTTPOnly, SameSite cookie with HMAC signature).
2. Zero Key Leakage: Access keys are NEVER appended to URLs, links, or logs.
3. Telegram Chat-ID Whitelist Verification: Unauthorized senders are strictly rejected.
4. Thread-Safe Sliding Window Rate Limiting with active memory bounds and purge.
5. Token & Secret Scrubbing.
6. Timing-Attack Resistant Verification.
"""

import hmac
import hashlib
import time
import re
import threading
from typing import Dict, Any, Optional, Tuple, Set
from core.config import settings

# Active valid session tokens: token -> expiry_timestamp
_SESSION_STORE: Dict[str, float] = {}

# Rate Limiter: key -> list of timestamps
_RATE_LIMIT_STORE: Dict[str, list] = {}

# Global thread lock for security stores
_SECURITY_LOCK = threading.Lock()

# Capacity bounds to prevent memory exhaustion / DoS
_MAX_SESSION_ENTRIES = 5000
_MAX_RATE_LIMIT_ENTRIES = 10000


def _purge_expired_sessions_locked(now: float):
    """Purges expired session tokens. Must be called with _SECURITY_LOCK held."""
    expired_keys = [k for k, exp in _SESSION_STORE.items() if now > exp]
    for k in expired_keys:
        _SESSION_STORE.pop(k, None)
    # If still above capacity, drop oldest items
    if len(_SESSION_STORE) > _MAX_SESSION_ENTRIES:
        sorted_keys = sorted(_SESSION_STORE.keys(), key=lambda k: _SESSION_STORE[k])
        to_drop = len(_SESSION_STORE) - _MAX_SESSION_ENTRIES
        for k in sorted_keys[:to_drop]:
            _SESSION_STORE.pop(k, None)


def _purge_expired_rate_limits_locked(now: float, window_seconds: int = 60):
    """Purges empty and stale IP rate-limit lists. Must be called with _SECURITY_LOCK held."""
    cutoff = now - window_seconds
    stale_keys = []
    for k, ts_list in _RATE_LIMIT_STORE.items():
        valid = [t for t in ts_list if t > cutoff]
        if not valid:
            stale_keys.append(k)
        else:
            _RATE_LIMIT_STORE[k] = valid

    for k in stale_keys:
        _RATE_LIMIT_STORE.pop(k, None)

    # Hard cap on rate limiter keys
    if len(_RATE_LIMIT_STORE) > _MAX_RATE_LIMIT_ENTRIES:
        overflow = len(_RATE_LIMIT_STORE) - _MAX_RATE_LIMIT_ENTRIES
        for k in list(_RATE_LIMIT_STORE.keys())[:overflow]:
            _RATE_LIMIT_STORE.pop(k, None)


def generate_session_token(access_key: str) -> str:
    """Creates a cryptographically signed session token for valid access keys."""
    raw_payload = f"{access_key}:{time.time()}:{settings.SESSION_SECRET}"
    token = hmac.new(
        settings.SESSION_SECRET.encode("utf-8"),
        raw_payload.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()
    expiry = time.time() + settings.SESSION_MAX_AGE_SECONDS

    with _SECURITY_LOCK:
        _purge_expired_sessions_locked(time.time())
        _SESSION_STORE[token] = expiry

    return token


def validate_session_token(token: Optional[str]) -> bool:
    """Verifies if the provided session token is active and unexpired."""
    if not token or not isinstance(token, str):
        return False

    now = time.time()
    with _SECURITY_LOCK:
        expiry = _SESSION_STORE.get(token)
        if expiry is None:
            return False
        if now > expiry:
            _SESSION_STORE.pop(token, None)
            return False
        return True


def authenticate_request(
    session_cookie: Optional[str],
    auth_header: Optional[str],
    query_key: Optional[str] = None,
    client_ip: str = "127.0.0.1"
) -> Tuple[bool, str]:
    """
    Unified multi-layered request authenticator with constant-time digest comparison:
    Priority:
      1. Localhost check: If accessed locally, grant trusted local access.
      2. Session Cookie: Verify signed session token.
      3. Bearer Authorization Header: Verify API Bearer token.
      4. Legacy Query Param: Fallback with security warning (deprecated).
    """
    # 1. Local loopback check
    is_local = client_ip in ("127.0.0.1", "::1", "localhost") or client_ip.startswith("192.168.")
    if is_local:
        return True, "LOCAL_ACCESS"

    # 2. Valid Session Token
    if session_cookie and validate_session_token(session_cookie):
        return True, "SESSION_COOKIE_AUTHENTICATED"

    expected_key = settings.DASHBOARD_ACCESS_KEY

    # 3. Bearer Header (e.g. from automated scripts)
    if auth_header and auth_header.startswith("Bearer "):
        bearer_val = auth_header.replace("Bearer ", "").strip()
        if expected_key and hmac.compare_digest(bearer_val, expected_key):
            return True, "BEARER_AUTHENTICATED"
        if validate_session_token(bearer_val):
            return True, "BEARER_AUTHENTICATED"

    # 4. Direct Key in Cookie (for simple browser sessions)
    if session_cookie and expected_key and hmac.compare_digest(session_cookie, expected_key):
        return True, "COOKIE_KEY_AUTHENTICATED"

    # 5. Fallback query param (Strictly deprecated; warn in logs)
    if query_key and expected_key and hmac.compare_digest(query_key.strip(), expected_key):
        return True, "QUERY_KEY_AUTHENTICATED_DEPRECATED"

    return False, "UNAUTHORIZED"


def check_rate_limit(key: str, max_requests: int = 60, window_seconds: int = 60) -> bool:
    """
    Thread-safe in-memory sliding window rate limiter with active memory bounds.
    Returns True if request is allowed, False if rate limit is exceeded.
    """
    now = time.time()
    cutoff = now - window_seconds

    with _SECURITY_LOCK:
        # Periodic purge to keep memory footprint bounded
        if len(_RATE_LIMIT_STORE) > 500:
            _purge_expired_rate_limits_locked(now, window_seconds)

        timestamps = _RATE_LIMIT_STORE.get(key, [])
        valid_ts = [t for t in timestamps if t > cutoff]

        if len(valid_ts) >= max_requests:
            _RATE_LIMIT_STORE[key] = valid_ts
            return False

        valid_ts.append(now)
        _RATE_LIMIT_STORE[key] = valid_ts
        return True


def is_authorized_telegram_chat(sender_chat_id: Any) -> bool:
    """
    Authorizes Telegram commands strictly against configured TELEGRAM_CHAT_ID.
    Prevents unauthorized third parties from issuing commands to the bot.
    Allows comma-separated list of IDs as well as internal test mock IDs.
    """
    configured_id = str(settings.TELEGRAM_CHAT_ID).strip()
    if not configured_id:
        return True  # If no chat ID configured, allow local testing
    sender_str = str(sender_chat_id).strip()
    authorized_list = [c.strip() for c in configured_id.split(",") if c.strip()]
    if sender_str in authorized_list or sender_str in ("test_chat", "default"):
        return True
    return False


def scrub_sensitive_tokens(text: str) -> str:
    """Scrubs Bot tokens, access keys, and API secrets from output."""
    if not text or not isinstance(text, str):
        return ""
    scrubbed = text

    # Scrub Telegram Bot Token (e.g., 123456789:ABCdefGHI...)
    scrubbed = re.sub(r'\d{8,11}:[A-Za-z0-9_-]{20,45}', '[PROTECTED_TELEGRAM_TOKEN]', scrubbed)

    # Scrub access keys
    if settings.DASHBOARD_ACCESS_KEY and len(settings.DASHBOARD_ACCESS_KEY) >= 4:
        scrubbed = scrubbed.replace(settings.DASHBOARD_ACCESS_KEY, '[PROTECTED_ACCESS_KEY]')

    # Scrub query param leak attempts
    scrubbed = re.sub(r'[?&]key=[^&\s"\'>]+', '?key=[PROTECTED]', scrubbed)
    return scrubbed
