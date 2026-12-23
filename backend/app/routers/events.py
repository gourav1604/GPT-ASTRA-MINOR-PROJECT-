from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import desc, func, case, Integer
from pydantic import BaseModel, Field, ConfigDict
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import BusEvent, EventRevision
from app.services.preferences import current, clock
from app.services.video_processor import serialized_control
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


Source = Literal["demo", "live"]
Period = Literal["daily", "weekly", "monthly", "custom"]
Format = Literal["csv", "xlsx"]


def _query(db, source, session_id=None, include_ignored=False):
    q = db.query(BusEvent)
    if source is not None:
        q = q.filter(BusEvent.is_demo == (source == "demo"))
    if session_id:
        q = q.filter(BusEvent.session_id == session_id)
    if not include_ignored:
        q = q.filter(BusEvent.ignored.is_(False))
    return q


def _range(q, start, end):
    if start and end and start > end:
        raise HTTPException(422, "End date precedes start date.")
    if start and start == end:
        return q.filter(BusEvent.event_date == start.strftime("%d %b %Y"))
    tz = get_configured_tz()
    if start:
        q = q.filter(BusEvent.occurred_at >= datetime.combine(start,time.min,tz).astimezone(timezone.utc))
    if end:
        q = q.filter(BusEvent.occurred_at <= datetime.combine(end,time.max,tz).astimezone(timezone.utc))
    return q


def _order(q):
    return q.order_by(desc(BusEvent.occurred_at), desc(BusEvent.id))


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
        id=row.id, source_type=row.source_type, session_id=row.session_id, is_demo=row.is_demo,
        ignored=row.ignored, note=row.note, corrected_by=row.corrected_by,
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


def filtered_events(
    date_filter: date | None = Query(default=None, alias="date"),
    from_date: date | None = None,
    to_date: date | None = None,
    source: Source | None = None,
    session_id: str | None = None,
    include_ignored: bool = False,
    punctuality: Literal["ALL", "EARLY", "ON_TIME", "LATE"] = "ALL",
    event_type: Literal["ALL", "ENTRY", "EXIT"] = "ALL",
    user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    if include_ignored and user.role != "admin":
        raise HTTPException(403, "Only administrators can view excluded events.")
    q = _query(db, source, session_id, include_ignored)
    q = _range(q, date_filter or from_date, date_filter or to_date)
    if event_type != "ALL":
        q = q.filter(BusEvent.event_type == event_type)
    if punctuality != "ALL":
        # Legacy rows have no seconds. Read local hours/minutes in both formats.
        t = BusEvent.event_time
        colon = func.instr(t, ":")
        hour = func.substr(t, 1, colon - 1).cast(Integer) % 12
        mins = hour * 60 + func.substr(t, colon + 1, 2).cast(Integer) + case((t.endswith("PM"), 720), else_=0)
        prefs = current()
        predicate = {"EARLY": mins < prefs.start, "ON_TIME": mins.between(prefs.start,prefs.end),
                     "LATE": mins > prefs.end}[punctuality]
        q = q.filter(BusEvent.event_type == "ENTRY", predicate)
    return q


@router.get("", response_model=list[BusEventOut])
def list_events(response: Response, limit: int | None = Query(None, ge=1, le=500),
                offset: int = Query(0, ge=0), query=Depends(filtered_events)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Total-Count"] = str(query.count())
    return [_row_to_event_out(row) for row in _order(query).offset(offset).limit(limit)]


@router.get("/summary", response_model=EventSummaryOut)
def get_events_summary(
    response: Response,
    source: Source | None = None,
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    now = now_in_configured_tz()
    q = _query(db,source)
    today = format_event_date(now)
    counts = {"ENTRY":0, "EXIT":0, "EARLY":0, "ON_TIME":0, "LATE":0}
    histogram = {}
    for row in q.filter(BusEvent.event_date == today):
        counts[row.event_type] += 1
        local = parse_event_local_datetime(row.event_date, row.event_time, row.occurred_at)
        slot = local.hour * 2 + local.minute // 30
        histogram.setdefault(slot, {"ENTRY":0,"EXIT":0})[row.event_type] += 1
        if row.event_type == "ENTRY":
            code = classify_arrival_punctuality("ENTRY", local)[0]
            counts[code] += 1
    activity = []
    if histogram:
        for idx in range(min(histogram), max(histogram)+1):
            bucket = histogram.get(idx,{})
            activity.append(dict(label=clock(idx*30), entries=bucket.get("ENTRY",0), exits=bucket.get("EXIT",0)))
    # Include yesterday's outstanding balance. No persistent bus identity is assumed.
    balance = q.with_entities(func.sum(case((BusEvent.event_type == "ENTRY",1),else_=-1))).scalar()
    return EventSummaryOut(date=today, date_iso=now.date().isoformat(), entries_today=counts["ENTRY"],
        exits_today=counts["EXIT"], total_today=counts["ENTRY"]+counts["EXIT"], inside_now=max(0,balance or 0),
        early_today=counts["EARLY"], on_time_today=counts["ON_TIME"], late_today=counts["LATE"],
        schedule_window=current().label, activity=activity)


def _build_schedule_report(
    db: Session,
    period: Period,
    anchor_date: Optional[date],
    source: Source | None, from_date: date | None, to_date: date | None,
) -> Tuple[ScheduleReportOut, List[BusEventOut]]:
    if period == "custom":
        if not from_date or not to_date:
            raise HTTPException(422, "Select both dates for a custom report.")
        start_d, end_d = from_date, to_date
        period_label = f"{start_d:%d %b %Y} – {end_d:%d %b %Y}"
    else:
        start_d, end_d, period_label = get_report_date_range(period, anchor_date)
    prefs = current()
    slots = [(key, label, kind) for _, _, key, label, kind in prefs.slots]
    all_rows = _order(_range(_query(db, source), start_d, end_d))

    total_entries = 0
    total_exits = 0
    early_count = 0
    on_time_count = 0
    late_count = 0

    daily_map: Dict[str, Dict[str, object]] = {}
    slot_counts: Dict[str, int] = {slot_key: 0 for slot_key, _, _ in slots}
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

        flagged = d_late >= 2 or (d_late >= 1 and 2 * d_late > d_entries)
        reason: Optional[str] = None
        if d_late >= 2:
            reason = f"Repeated late ({d_late} late entries)"
        elif d_late == 1 and 2 * d_late > d_entries:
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
    for slot_key, slot_label, category in slots:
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
        schedule_window=prefs.label,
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
    period: Period = "weekly", source: Source | None = None,
    from_date: date | None = None, to_date: date | None = None,
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> ScheduleReportOut:
    response.headers["Cache-Control"] = "no-store"
    report, _ = _build_schedule_report(db, period, date_filter, source, from_date, to_date)
    return report


def _download(buf: io.StringIO, filename: str, fmt: Format):
    if fmt == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "GateScribe AI · SISTec"
        buf.seek(0)
        for row in csv.reader(buf):
            values = [int(cell) if cell.isdecimal() and len(cell) <= 9 else cell for cell in row]
            sheet.append(values)
            if row and row[0] in {"No.", "Date", "Total Entries", "Time Slot", "Bus Entry/Exit Schedule Report"}:
                for cell in sheet[sheet.max_row]:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="111E33")
        for i, column in enumerate(sheet.columns,1):
            sheet.column_dimensions[get_column_letter(i)].width = min(64,max(12,max(len(str(c.value)) for c in column)+3))
        sheet.freeze_panes = "A2"
        binary = io.BytesIO()
        workbook.save(binary)
        filename = filename[:-4]+".xlsx"
        payload = binary.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        payload = buf.getvalue().encode("utf-8-sig")
        mime = "text/csv; charset=utf-8"
    return Response(content=payload, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control":"no-store"})


@router.get("/export")
def export_events_csv(format: Format = "csv", date_filter: date | None = Query(None, alias="date"), query=Depends(filtered_events)):
    items = (_row_to_event_out(row) for row in _order(query))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["No.", "Event", "Date", "Time", "Snapshot", "Punctuality", "Variance", "Source", "Excluded"])
    for idx, item in enumerate(items, start=1):
        has_snap = "Available" if item.has_snapshot else "None"
        writer.writerow([
            idx,
            item.label,
            item.date,
            item.time,
            has_snap,
            item.punctuality_label,
            item.schedule_detail, item.source_type, "Yes" if item.ignored else "No",
        ])

    filename = f"bus_events_{date_filter.isoformat()}.csv" if date_filter else "bus_events_report.csv"
    return _download(buf, filename, format)


@router.get("/report/export")
def export_schedule_report_csv(
    format: Format = "csv",
    period: Period = "weekly", source: Source | None = None,
    from_date: date | None = None, to_date: date | None = None,
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    report, detail_items = _build_schedule_report(db, period, date_filter, source, from_date, to_date)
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
    return _download(buf, filename, format)


class Correction(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    event_type: Literal["ENTRY", "EXIT"]
    ignored: bool = False
    note: str = Field(min_length=1, max_length=500)


@router.patch("/{event_id}", response_model=BusEventOut)
def correct_event(event_id: int, patch: Correction, admin: UserOut = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.get(BusEvent, event_id)
    if row is None:
        raise HTTPException(404, "Event not found.")
    db.add(EventRevision(event_id=row.id, changed_by=admin.username, previous_type=row.event_type,
                         previous_ignored=row.ignored, **patch.model_dump()))
    row.event_type, row.ignored = patch.event_type, patch.ignored
    row.corrected_by, row.note = admin.username, patch.note
    db.commit()
    return _row_to_event_out(row)


@router.get("/{event_id}/history", dependencies=[Depends(require_admin)])
def history(event_id: int, db: Session = Depends(get_db)):
    items = db.query(EventRevision).filter_by(event_id=event_id).order_by(EventRevision.id.desc())
    return [dict(changed_at=r.changed_at.replace(tzinfo=timezone.utc), changed_by=r.changed_by,
                 previous_type=r.previous_type, previous_ignored=r.previous_ignored,
                 event_type=r.event_type, ignored=r.ignored, note=r.note) for r in items]


@router.get("/{event_id}/snapshot")
def get_event_snapshot(
    event_id: int,
    _user: UserOut = Depends(get_stream_user),
    db: Session = Depends(get_db),
):
    row = db.query(BusEvent).filter(BusEvent.id == event_id).first()
    if row is None or (row.ignored and _user.role != "admin"):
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
    source: Source | None = None,
    _admin: UserOut = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    return _clear_register(db, source)


@serialized_control
def _clear_register(db: Session, source: Source | None) -> dict[str, int]:
    from app.services.video_processor import camera_runner, live_runner, load_camera_config, phone_runner
    if any(runner.is_running() for runner in (camera_runner, live_runner, phone_runner)):
        raise HTTPException(409, "Stop monitoring before clearing a register.")
    q = _query(db,source,include_ignored=True)
    files = [_resolve_snapshot_file(row) for row in q if row.snapshot_path]
    deleted = q.delete(synchronize_session=False)
    db.commit()
    cfg = load_camera_config()
    if source != "live" and cfg.source_type == "RECORDED_VIDEO":
        camera_runner.reset_preview(None)
    for path in files:
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return {"deleted": int(deleted)}
