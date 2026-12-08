from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import BusEvent
from app.schemas import BusEventOut, UserOut
from app.security import require_admin, require_user_or_admin
from app.services.time_utils import format_event_date, get_configured_tz


router = APIRouter(prefix="/api/events", tags=["Bus Events"])


@router.get("", response_model=list[BusEventOut])
def list_events(
    response: Response,
    date_filter: Optional[date] = Query(default=None, alias="date"),
    _user: UserOut = Depends(require_user_or_admin),
    db: Session = Depends(get_db),
) -> list[BusEventOut]:
    response.headers["Cache-Control"] = "no-store"
    query = db.query(BusEvent)
    if date_filter is not None:
        tz = get_configured_tz()
        target_label = format_event_date(datetime(date_filter.year, date_filter.month, date_filter.day, 12, 0, tzinfo=tz))
        query = query.filter(BusEvent.event_date == target_label)

    rows = query.order_by(desc(BusEvent.occurred_at), desc(BusEvent.id)).all()
    return [
        BusEventOut(
            id=row.id,
            event_type=row.event_type,  # type: ignore[arg-type]
            label="Entered" if row.event_type == "ENTRY" else "Exited",
            date=row.event_date,
            time=row.event_time,
        )
        for row in rows
    ]


@router.delete("")
def clear_all_events(
    _admin: UserOut = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    deleted = db.query(BusEvent).delete()
    db.commit()
    return {"deleted": int(deleted)}
