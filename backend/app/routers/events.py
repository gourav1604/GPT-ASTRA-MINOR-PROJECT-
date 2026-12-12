from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import BusEvent
from app.schemas import BusEventOut, EventSummaryOut, UserOut
from app.security import get_stream_user, require_admin, require_user_or_admin
from app.services.time_utils import format_event_date, get_configured_tz, now_in_configured_tz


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


@router.get("", response_model=list[BusEventOut])
def list_events(
    response: Response,
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> list[BusEventOut]:
    response.headers["Cache-Control"] = "no-store"
    rows = _build_events_query(db, date_filter).all()
    items: list[BusEventOut] = []
    for row in rows:
        has_snap = _resolve_snapshot_file(row) is not None
        items.append(
            BusEventOut(
                id=row.id,
                event_type=row.event_type,  # type: ignore[arg-type]
                label="Entered" if row.event_type == "ENTRY" else "Exited",
                date=row.event_date,
                time=row.event_time,
                has_snapshot=has_snap,
                snapshot_url=f"/api/events/{row.id}/snapshot" if has_snap else None,
            )
        )
    return items


@router.get("/summary", response_model=EventSummaryOut)
def get_events_summary(
    response: Response,
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> EventSummaryOut:
    response.headers["Cache-Control"] = "no-store"
    today_label = format_event_date(now_in_configured_tz())
    rows = db.query(BusEvent.event_type).filter(BusEvent.event_date == today_label).all()
    entries = sum(1 for (ev_type,) in rows if ev_type == "ENTRY")
    exits = sum(1 for (ev_type,) in rows if ev_type == "EXIT")
    return EventSummaryOut(
        date=today_label,
        entries_today=entries,
        exits_today=exits,
        total_today=entries + exits,
        inside_now=max(0, entries - exits),
    )


@router.get("/export")
def export_events_csv(
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
):
    rows = _build_events_query(db, date_filter).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["No.", "Event", "Date", "Time", "Snapshot"])
    for idx, row in enumerate(rows, start=1):
        label = "Entered" if row.event_type == "ENTRY" else "Exited"
        has_snap = "Available" if _resolve_snapshot_file(row) is not None else "None"
        writer.writerow([idx, label, row.event_date, row.event_time, has_snap])

    filename = f"bus_events_{date_filter.isoformat()}.csv" if date_filter else "bus_events_report.csv"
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
