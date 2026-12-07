"""Timezone helpers enforcing Asia/Kolkata timestamps across scraper and monitoring."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

IST_ZONE = ZoneInfo("Asia/Kolkata")


def now_ist() -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata (IST)."""
    return datetime.now(IST_ZONE)
