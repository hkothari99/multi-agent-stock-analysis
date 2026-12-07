"""
Core Configuration & Settings Management.
Loads and validates environment variables with sensible local defaults.
Never leaks secrets to logs or external endpoints.
"""

import os
import secrets
from typing import Dict, Any, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_env_file(filepath: str):
    """Minimal local .env parser without external dependencies."""
    if not os.path.exists(filepath):
        return
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


# Load .env if present
_load_env_file(os.path.join(BASE_DIR, ".env"))


class Settings:
    """Central typed configuration for the trading platform."""

    # Project Paths
    BASE_DIR: str = BASE_DIR
    DATA_DIR: str = os.getenv("DATA_DIR", BASE_DIR)
    DEMO_DIR: str = os.path.join(BASE_DIR, "demo_data")
    UNIVERSE_PATH: str = os.path.join(BASE_DIR, "universe.json")
    SIGNALS_DB_PATH: str = os.getenv("SIGNALS_DB_PATH", os.path.join(DATA_DIR, "signals.db"))
    AUDIT_DB_PATH: str = os.path.join(DATA_DIR, "audit.db")

    # Security & Access Control
    # Rotated Access Key: Never use default keys in public environments
    DASHBOARD_ACCESS_KEY: str = os.getenv("DASHBOARD_ACCESS_KEY", "dev-local-access-key").strip()
    SESSION_SECRET: str = os.getenv("SESSION_SECRET", secrets.token_hex(32))
    SESSION_COOKIE_NAME: str = "quant_session_token"
    SESSION_MAX_AGE_SECONDS: int = 7 * 86400  # 7 days

    # Telegram Integration
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    # Application Parameters
    BRAND: str = os.getenv("BRAND", "Antigravity Quant")
    CONFIDENCE_THRESHOLD: int = int(os.getenv("CONFIDENCE_THRESHOLD", "7"))
    SHORTLIST_PER_BUCKET: int = int(os.getenv("SHORTLIST_PER_BUCKET", "4"))
    AGENT_DELAY: float = float(os.getenv("AGENT_DELAY", "0.4"))
    PORT: int = int(os.getenv("PORT", "5000"))

    # Capital & Risk Defaults
    DEFAULT_CAPITAL_INR: float = 5000.0
    MAX_CAPITAL_RISK_PCT: float = 2.0   # Max 2% capital risk per trade
    MAX_COST_FRICTION_RATIO: float = 0.35  # Max 35% roundtrip friction/taxes of gross profit
    MAX_INTRADAY_TRADES_PER_DAY: int = 2   # SEBI overtrading cap
    MAX_INTRADAY_TRADES_PER_WEEK: int = 5  # SEBI overtrading cap

    # Data Settings
    MAX_CANDLE_DELAY_MINUTES: int = 20     # Data staleness rejection window
    CACHE_TTL_SECONDS: int = 300           # 5 minutes in-memory cache

    @classmethod
    def validate(cls) -> Dict[str, Any]:
        """Validates critical settings and returns a health status."""
        issues = []
        if not cls.DASHBOARD_ACCESS_KEY or cls.DASHBOARD_ACCESS_KEY in ("hardik_secure_2026", "password", "123456"):
            issues.append("DASHBOARD_ACCESS_KEY is set to an insecure or previously deprecated value.")
        if not cls.TELEGRAM_BOT_TOKEN:
            issues.append("TELEGRAM_BOT_TOKEN is empty (interactive Telegram alerts will be simulated).")
        return {
            "valid": len(issues) == 0,
            "issues": issues,
            "brand": cls.BRAND,
            "port": cls.PORT,
            "default_capital": cls.DEFAULT_CAPITAL_INR
        }


settings = Settings()
