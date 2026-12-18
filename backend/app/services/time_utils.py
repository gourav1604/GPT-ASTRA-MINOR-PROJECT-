from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional, Tuple
from zoneinfo import ZoneInfo

from app.config import settings
from app.services.preferences import current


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


def format_event_time_12h(dt: datetime, *, seconds: bool = False) -> str:
    """Format datetime in Windows-safe 12-hour format with AM/PM and no leading zero on the hour."""
    local_dt = to_configured_tz(dt)
    hour = local_dt.hour % 12 or 12
    period = "AM" if local_dt.hour < 12 else "PM"
    sec = f":{local_dt.second:02d}" if seconds else ""
    return f"{hour}:{local_dt.minute:02d}{sec} {period}"


def format_last_crossing_banner(event_type: str, event_time: str) -> str:
    verb = "Entered" if event_type == "ENTRY" else "Exited"
    return f"Last: Bus {verb} at {event_time}"


def parse_event_local_datetime(
    event_date: str,
    event_time: str,
    fallback_dt: Optional[datetime] = None,
) -> datetime:
    """Reconstruct local timezone datetime from stored event_date and 12-hour event_time."""
    tz = get_configured_tz()
    raw = f"{(event_date or '').strip()} {(event_time or '').strip()}".strip()
    if raw:
        try:
            fmt = "%d %b %Y %I:%M:%S %p" if raw.count(":") == 2 else "%d %b %Y %I:%M %p"
            naive = datetime.strptime(raw, fmt)
            return naive.replace(tzinfo=tz)
        except ValueError:
            pass
    if fallback_dt is not None:
        return to_configured_tz(fallback_dt)
    return now_in_configured_tz()


def format_duration_minutes(minutes: int) -> str:
    mins = max(0, int(minutes))
    if mins < 60:
        return f"{mins}m"
    hours, rem = divmod(mins, 60)
    return f"{hours}h {rem}m" if rem else f"{hours}h"


def classify_arrival_punctuality(
    event_type: str,
    local_dt: datetime,
) -> Tuple[Optional[Literal["EARLY", "ON_TIME", "LATE"]], str, Optional[int], str]:
    """Evaluate the guard room schedule only for arrivals."""
    if event_type != "ENTRY":
        return None, "Exit Log", None, "—"

    local = to_configured_tz(local_dt)
    total_mins = local.hour * 60 + local.minute
    prefs = current()
    if total_mins < prefs.start:
        diff = prefs.start - total_mins
        return "EARLY", "Early", diff, f"{format_duration_minutes(diff)} early"
    if total_mins <= prefs.end:
        return "ON_TIME", "On Time", 0, "On time"
    diff = total_mins - prefs.end
    return "LATE", "Late", diff, f"+{format_duration_minutes(diff)} late"


def classify_time_slot(local_dt: datetime) -> Tuple[str, str, Literal["EARLY", "ON_TIME", "LATE"]]:
    """Map a local arrival datetime to one of the five schedule-aligned time slots."""
    local = to_configured_tz(local_dt)
    total_mins = local.hour * 60 + local.minute
    return next((key, label, kind) for lo, hi, key, label, kind in current().slots if lo <= total_mins < hi)


def get_report_date_range(
    period: Literal["daily", "weekly", "monthly"],
    anchor_date: Optional[date] = None,
) -> Tuple[date, date, str]:
    """Return inclusive (start_date, end_date, display_label) in the configured timezone."""
    tz = get_configured_tz()
    ref = anchor_date or now_in_configured_tz().date()

    if period == "daily":
        label = format_event_date(datetime(ref.year, ref.month, ref.day, 12, 0, tzinfo=tz))
        return ref, ref, label

    if period == "weekly":
        start = ref - timedelta(days=ref.weekday())
        end = start + timedelta(days=6)
        start_lbl = format_event_date(datetime(start.year, start.month, start.day, 12, 0, tzinfo=tz))
        end_lbl = format_event_date(datetime(end.year, end.month, end.day, 12, 0, tzinfo=tz))
        return start, end, f"{start_lbl} – {end_lbl}"

    start = ref.replace(day=1)
    next_month = date(ref.year + 1, 1, 1) if ref.month == 12 else date(ref.year, ref.month + 1, 1)
    end = next_month - timedelta(days=1)
    label = datetime(ref.year, ref.month, 1, 12, 0, tzinfo=tz).strftime("%b %Y")
    return start, end, label
