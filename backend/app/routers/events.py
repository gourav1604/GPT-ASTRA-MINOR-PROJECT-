from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import BusEvent
from app.schemas import (
    BusEventOut,
    DailyScheduleRow,
    EventSummaryOut,
    ScheduleReportOut,
    TimeSlotRow,
    UserOut,
)
from app.security import get_stream_user, require_admin, require_user_or_admin
from app.services.time_utils import (
    ENTRY_WINDOW_LABEL,
    SCHEDULE_SLOTS,
    classify_arrival_punctuality,
    classify_time_slot,
    format_duration_minutes,
    format_event_date,
    get_configured_tz,
    get_report_date_range,
    now_in_configured_tz,
    parse_event_local_datetime,
)


router = APIRouter(prefix="/api/events", tags=["Bus Events"])


def _build_events_query(db: Session, date_filter: Optional[date]):
    query = db.query(BusEvent)
    if date_filter is not None:
        tz = get_configured_tz()
        target_label = format_event_date(datetime(date_filter.year, date_filter.month, date_filter.day, 12, 0, tzinfo=tz))
        query = query.filter(BusEvent.event_date == target_label)
    return query.order_by(desc(BusEvent.occurred_at), desc(BusEvent.id))


def _resolve_snapshot_file(row: BusEvent) -> Optional[Path]:
    if not row.snapshot_path:
        return None
    safe_name = Path(row.snapshot_path).name
    if not safe_name:
        return None
    snap_path = (settings.snapshots_path / safe_name).resolve()
    try:
        snap_path.relative_to(settings.snapshots_path.resolve())
    except ValueError:
        return None
    if snap_path.exists() and snap_path.is_file():
        return snap_path
    return None


def _row_to_event_out(row: BusEvent, local_dt: Optional[datetime] = None) -> BusEventOut:
    dt = local_dt or parse_event_local_datetime(row.event_date, row.event_time, row.occurred_at)
    code, p_label, delta_mins, detail = classify_arrival_punctuality(row.event_type, dt)
    has_snap = _resolve_snapshot_file(row) is not None
    return BusEventOut(
        id=row.id,
        event_type=row.event_type,  # type: ignore[arg-type]
        label="Entered" if row.event_type == "ENTRY" else "Exited",
        date=row.event_date,
        time=row.event_time,
        punctuality=code,
        punctuality_label=p_label,
        schedule_delta_minutes=delta_mins,
        schedule_detail=detail,
        has_snapshot=has_snap,
        snapshot_url=f"/api/events/{row.id}/snapshot" if has_snap else None,
    )


def _filter_event_items(
    db: Session,
    date_filter: Optional[date],
    punctuality: Optional[Literal["ALL", "EARLY", "ON_TIME", "LATE"]],
    event_type: Optional[Literal["ALL", "ENTRY", "EXIT"]],
) -> List[BusEventOut]:
    rows = _build_events_query(db, date_filter).all()
    items: List[BusEventOut] = []
    for row in rows:
        if event_type and event_type != "ALL" and row.event_type != event_type:
            continue
        item = _row_to_event_out(row)
        if punctuality and punctuality != "ALL" and item.punctuality != punctuality:
            continue
        items.append(item)
    return items


@router.get("", response_model=list[BusEventOut])
def list_events(
    response: Response,
    date_filter: Optional[date] = Query(default=None, alias="date"),
    punctuality: Optional[Literal["ALL", "EARLY", "ON_TIME", "LATE"]] = Query(default=None),
    event_type: Optional[Literal["ALL", "ENTRY", "EXIT"]] = Query(default=None),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> list[BusEventOut]:
    response.headers["Cache-Control"] = "no-store"
    return _filter_event_items(db, date_filter, punctuality, event_type)


@router.get("/summary", response_model=EventSummaryOut)
def get_events_summary(
    response: Response,
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> EventSummaryOut:
    response.headers["Cache-Control"] = "no-store"
    today_label = format_event_date(now_in_configured_tz())
    rows = db.query(BusEvent).filter(BusEvent.event_date == today_label).all()
    entries = 0
    exits = 0
    early = 0
    on_time = 0
    late = 0
    for row in rows:
        if row.event_type == "EXIT":
            exits += 1
        elif row.event_type == "ENTRY":
            entries += 1
            local_dt = parse_event_local_datetime(row.event_date, row.event_time, row.occurred_at)
            code, _, _, _ = classify_arrival_punctuality("ENTRY", local_dt)
            if code == "EARLY":
                early += 1
            elif code == "ON_TIME":
                on_time += 1
            elif code == "LATE":
                late += 1
    return EventSummaryOut(
        date=today_label,
        entries_today=entries,
        exits_today=exits,
        total_today=entries + exits,
        inside_now=max(0, entries - exits),
        early_today=early,
        on_time_today=on_time,
        late_today=late,
        schedule_window=ENTRY_WINDOW_LABEL,
    )


def _build_schedule_report(
    db: Session,
    period: Literal["daily", "weekly", "monthly"],
    anchor_date: Optional[date],
) -> Tuple[ScheduleReportOut, List[BusEventOut]]:
    start_d, end_d, period_label = get_report_date_range(period, anchor_date)
    all_rows = db.query(BusEvent).order_by(desc(BusEvent.occurred_at), desc(BusEvent.id)).all()

    total_entries = 0
    total_exits = 0
    early_count = 0
    on_time_count = 0
    late_count = 0

    daily_map: Dict[str, Dict[str, object]] = {}
    slot_counts: Dict[str, int] = {slot_key: 0 for slot_key, _, _ in SCHEDULE_SLOTS}
    detail_items: List[BusEventOut] = []

    for row in all_rows:
        local_dt = parse_event_local_datetime(row.event_date, row.event_time, row.occurred_at)
        d = local_dt.date()
        if d < start_d or d > end_d:
            continue

        item = _row_to_event_out(row, local_dt=local_dt)
        detail_items.append(item)

        iso = d.isoformat()
        day_bucket = daily_map.setdefault(
            iso,
            {
                "date_iso": iso,
                "date_label": row.event_date,
                "day_name": local_dt.strftime("%a"),
                "entries": 0,
                "exits": 0,
                "early_count": 0,
                "on_time_count": 0,
                "late_count": 0,
                "late_times": [],
            },
        )

        if row.event_type == "EXIT":
            total_exits += 1
            day_bucket["exits"] = int(day_bucket["exits"]) + 1
            continue

        total_entries += 1
        day_bucket["entries"] = int(day_bucket["entries"]) + 1

        slot_key, _, _ = classify_time_slot(local_dt)
        slot_counts[slot_key] = slot_counts.get(slot_key, 0) + 1

        if item.punctuality == "EARLY":
            early_count += 1
            day_bucket["early_count"] = int(day_bucket["early_count"]) + 1
        elif item.punctuality == "ON_TIME":
            on_time_count += 1
            day_bucket["on_time_count"] = int(day_bucket["on_time_count"]) + 1
        elif item.punctuality == "LATE":
            late_count += 1
            day_bucket["late_count"] = int(day_bucket["late_count"]) + 1
            late_times = day_bucket["late_times"]
            assert isinstance(late_times, list)
            delta_str = format_duration_minutes(item.schedule_delta_minutes or 0)
            late_times.append(f"{item.time} (+{delta_str})")

    daily_rows: List[DailyScheduleRow] = []
    flagged_days_count = 0
    for iso in sorted(daily_map.keys(), reverse=True):
        b = daily_map[iso]
        d_entries = int(b["entries"])
        d_on_time = int(b["on_time_count"])
        d_late = int(b["late_count"])

        flagged = d_late >= 2 or (d_late >= 1 and d_late > d_on_time)
        reason: Optional[str] = None
        if d_late >= 2:
            reason = f"Repeated late ({d_late} late entries)"
        elif d_late == 1 and d_late > d_on_time:
            reason = "Late arrival (>50% late)"
        elif d_late == 1:
            reason = "1 late arrival"

        if flagged:
            flagged_days_count += 1

        daily_rows.append(
            DailyScheduleRow(
                date_iso=str(b["date_iso"]),
                date_label=str(b["date_label"]),
                day_name=str(b["day_name"]),
                entries=d_entries,
                exits=int(b["exits"]),
                early_count=int(b["early_count"]),
                on_time_count=d_on_time,
                late_count=d_late,
                flagged_late=flagged,
                flag_reason=reason,
                late_times=list(b["late_times"]),  # type: ignore[arg-type]
            )
        )

    slot_rows: List[TimeSlotRow] = []
    flagged_slots_count = 0
    for slot_key, slot_label, category in SCHEDULE_SLOTS:
        arrivals = slot_counts.get(slot_key, 0)
        share = round((arrivals * 100.0) / total_entries, 1) if total_entries > 0 else 0.0
        flagged_slot = category == "LATE" and arrivals >= 2
        if flagged_slot:
            flagged_slots_count += 1
        slot_reason: Optional[str] = None
        if flagged_slot:
            slot_reason = f"Repeated late slot ({arrivals} arrivals)"
        elif category == "LATE" and arrivals == 1:
            slot_reason = "Late arrival"
        slot_rows.append(
            TimeSlotRow(
                slot_key=slot_key,
                slot_label=slot_label,
                category=category,
                arrivals=arrivals,
                share_pct=share,
                flagged_late=flagged_slot,
                flag_reason=slot_reason,
            )
        )

    on_time_rate = round((on_time_count * 100.0) / total_entries, 1) if total_entries > 0 else 0.0
    report = ScheduleReportOut(
        period=period,
        period_label=period_label,
        start_date=start_d.isoformat(),
        end_date=end_d.isoformat(),
        schedule_window=ENTRY_WINDOW_LABEL,
        total_entries=total_entries,
        total_exits=total_exits,
        early_count=early_count,
        on_time_count=on_time_count,
        late_count=late_count,
        on_time_rate_pct=on_time_rate,
        flagged_days_count=flagged_days_count,
        flagged_slots_count=flagged_slots_count,
        daily_breakdown=daily_rows,
        time_slots=slot_rows,
    )
    return report, detail_items


@router.get("/report", response_model=ScheduleReportOut)
def get_schedule_report(
    response: Response,
    period: Literal["daily", "weekly", "monthly"] = Query(default="weekly"),
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> ScheduleReportOut:
    response.headers["Cache-Control"] = "no-store"
    report, _ = _build_schedule_report(db, period, date_filter)
    return report


@router.get("/export")
def export_events_csv(
    date_filter: Optional[date] = Query(default=None, alias="date"),
    punctuality: Optional[Literal["ALL", "EARLY", "ON_TIME", "LATE"]] = Query(default=None),
    event_type: Optional[Literal["ALL", "ENTRY", "EXIT"]] = Query(default=None),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    items = _filter_event_items(db, date_filter, punctuality, event_type)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["No.", "Event", "Date", "Time", "Snapshot", "Punctuality", "Variance"])
    for idx, item in enumerate(items, start=1):
        has_snap = "Available" if item.has_snapshot else "None"
        writer.writerow([
            idx,
            item.label,
            item.date,
            item.time,
            has_snap,
            item.punctuality_label,
            item.schedule_detail,
        ])

    filename = f"bus_events_{date_filter.isoformat()}.csv" if date_filter else "bus_events_report.csv"
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/report/export")
def export_schedule_report_csv(
    period: Literal["daily", "weekly", "monthly"] = Query(default="weekly"),
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    report, detail_items = _build_schedule_report(db, period, date_filter)
    buf = io.StringIO()
    writer = csv.writer(buf)

    writer.writerow(["Bus Entry/Exit Schedule Report", report.period.upper(), report.period_label])
    writer.writerow(["Expected Entry Window", report.schedule_window])
    writer.writerow([
        "Total Entries",
        report.total_entries,
        "Early",
        report.early_count,
        "On Time",
        report.on_time_count,
        "Late",
        report.late_count,
        "On-Time Rate (%)",
        report.on_time_rate_pct,
        "Flagged Days",
        report.flagged_days_count,
        "Flagged Late Slots",
        report.flagged_slots_count,
    ])
    writer.writerow([])

    writer.writerow(["Daily Schedule Breakdown"])
    writer.writerow(["Date", "Day", "Entries", "Exits", "Early", "On Time", "Late", "Flagged", "Note", "Late Times"])
    for drow in report.daily_breakdown:
        writer.writerow([
            drow.date_label,
            drow.day_name,
            drow.entries,
            drow.exits,
            drow.early_count,
            drow.on_time_count,
            drow.late_count,
            "YES" if drow.flagged_late else "NO",
            drow.flag_reason or "Normal",
            "; ".join(drow.late_times),
        ])
    writer.writerow([])

    writer.writerow(["Time Slot Summary"])
    writer.writerow(["Time Slot", "Category", "Arrivals", "Share (%)", "Flagged", "Note"])
    for srow in report.time_slots:
        writer.writerow([
            srow.slot_label,
            srow.category,
            srow.arrivals,
            srow.share_pct,
            "YES" if srow.flagged_late else "NO",
            srow.flag_reason or "Normal",
        ])
    writer.writerow([])

    writer.writerow(["Detailed Events"])
    writer.writerow(["No.", "Event", "Date", "Time", "Punctuality", "Variance"])
    for idx, item in enumerate(detail_items, start=1):
        writer.writerow([idx, item.label, item.date, item.time, item.punctuality_label, item.schedule_detail])

    filename = f"bus_schedule_{report.period}_{report.start_date}_to_{report.end_date}.csv"
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{event_id}/snapshot")
def get_event_snapshot(
    event_id: int,
    _user: UserOut = Depends(get_stream_user),
    db: Session = Depends(get_db),
):
    row = db.query(BusEvent).filter(BusEvent.id == event_id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")
    snap_path = _resolve_snapshot_file(row)
    if snap_path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not available for this event.")
    return Response(
        content=snap_path.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.delete("")
def clear_all_events(
    _admin: UserOut = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    deleted = db.query(BusEvent).delete()
    db.commit()
    if settings.snapshots_path.exists():
        for snap_file in settings.snapshots_path.glob("*.jpg"):
            try:
                snap_file.unlink(missing_ok=True)
            except OSError:
                pass
    return {"deleted": int(deleted)}
