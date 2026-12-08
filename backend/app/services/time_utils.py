from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.config import settings


def get_configured_tz() -> ZoneInfo:
    return ZoneInfo(settings.TIMEZONE)


def to_configured_tz(dt: datetime) -> datetime:
    tz = get_configured_tz()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def now_in_configured_tz() -> datetime:
    return datetime.now(get_configured_tz())


def format_event_date(dt: datetime) -> str:
    local_dt = to_configured_tz(dt)
    return local_dt.strftime("%d %b %Y")


def format_event_time_12h(dt: datetime) -> str:
    """Format datetime in Windows-safe 12-hour format with AM/PM and no leading zero on the hour."""
    local_dt = to_configured_tz(dt)
    hour = local_dt.hour % 12 or 12
    period = "AM" if local_dt.hour < 12 else "PM"
    return f"{hour}:{local_dt.minute:02d} {period}"


def format_last_crossing_banner(event_type: str, event_time: str) -> str:
    verb = "Entered" if event_type == "ENTRY" else "Exited"
    return f"Last: Bus {verb} at {event_time}"
