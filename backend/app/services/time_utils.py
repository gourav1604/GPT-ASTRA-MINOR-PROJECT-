from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional, Tuple
from zoneinfo import ZoneInfo

from app.config import settings


ENTRY_WINDOW_START_HOUR = 8
ENTRY_WINDOW_START_MINUTE = 45
ENTRY_WINDOW_END_HOUR = 9
ENTRY_WINDOW_END_MINUTE = 35
ENTRY_WINDOW_START_MINUTES = ENTRY_WINDOW_START_HOUR * 60 + ENTRY_WINDOW_START_MINUTE  # 525 (8:45 AM)
ENTRY_WINDOW_END_MINUTES = ENTRY_WINDOW_END_HOUR * 60 + ENTRY_WINDOW_END_MINUTE  # 575 (9:35 AM)
ENTRY_WINDOW_LABEL = "8:45 AM – 9:35 AM"

SCHEDULE_SLOTS: Tuple[Tuple[str, str, Literal["EARLY", "ON_TIME", "LATE"]], ...] = (
    ("BEFORE_815", "Before 8:15 AM", "EARLY"),
    ("815_844", "8:15 AM – 8:44 AM", "EARLY"),
    ("845_935", "8:45 AM – 9:35 AM", "ON_TIME"),
    ("936_1000", "9:36 AM – 10:00 AM", "LATE"),
    ("AFTER_1000", "After 10:00 AM", "LATE"),
)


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
            naive = datetime.strptime(raw, "%d %b %Y %I:%M %p")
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
    """Evaluate fixed 8:45 AM - 9:35 AM arrival window on ENTRY events; EXIT stays Exit Log."""
    if event_type != "ENTRY":
        return None, "Exit Log", None, "—"

    local = to_configured_tz(local_dt)
    total_mins = local.hour * 60 + local.minute
    if total_mins < ENTRY_WINDOW_START_MINUTES:
        diff = ENTRY_WINDOW_START_MINUTES - total_mins
        return "EARLY", "Early", diff, f"{format_duration_minutes(diff)} early"
    if total_mins <= ENTRY_WINDOW_END_MINUTES:
        return "ON_TIME", "On Time", 0, "On time"
    diff = total_mins - ENTRY_WINDOW_END_MINUTES
    return "LATE", "Late", diff, f"+{format_duration_minutes(diff)} late"


def classify_time_slot(local_dt: datetime) -> Tuple[str, str, Literal["EARLY", "ON_TIME", "LATE"]]:
    """Map a local arrival datetime to one of the five schedule-aligned time slots."""
    local = to_configured_tz(local_dt)
    total_mins = local.hour * 60 + local.minute
    if total_mins < (8 * 60 + 15):
        return SCHEDULE_SLOTS[0]
    if total_mins < ENTRY_WINDOW_START_MINUTES:
        return SCHEDULE_SLOTS[1]
    if total_mins <= ENTRY_WINDOW_END_MINUTES:
        return SCHEDULE_SLOTS[2]
    if total_mins <= (10 * 60):
        return SCHEDULE_SLOTS[3]
    return SCHEDULE_SLOTS[4]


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
