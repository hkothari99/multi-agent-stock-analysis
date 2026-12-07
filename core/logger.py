"""
Structured Logging & Heartbeat Observability.
Provides JSON-structured log formatting and runtime heartbeat monitoring.
"""

import json
import logging
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional

_HEARTBEAT_TRACKER: Dict[str, float] = {}


class JsonLogFormatter(logging.Formatter):
    """Formats logs as JSON lines for automated observability."""

    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_obj["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_obj)


def get_logger(name: str) -> logging.Logger:
    """Returns a configured logger with standard formatting."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def record_heartbeat(component: str):
    """Records the heartbeat timestamp of a background component or worker."""
    _HEARTBEAT_TRACKER[component] = time.time()


def get_heartbeat_status(max_silent_seconds: int = 120) -> Dict[str, Any]:
    """Returns the health status of all tracked system workers."""
    now = time.time()
    status = {}
    for comp, last_ts in _HEARTBEAT_TRACKER.items():
        silence = now - last_ts
        status[comp] = {
            "last_heartbeat_seconds_ago": round(silence, 1),
            "status": "HEALTHY" if silence <= max_silent_seconds else "STALLED"
        }
    return status
