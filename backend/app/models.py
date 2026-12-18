from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BusEvent(Base):
    __tablename__ = "bus_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    event_date: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    event_time: Mapped[str] = mapped_column(String(16), nullable=False)
    snapshot_path: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="LIVE", nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(40), index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(500))
    corrected_by: Mapped[Optional[str]] = mapped_column(String(64))


class EventRevision(Base):
    __tablename__ = "event_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("bus_events.id", ondelete="CASCADE"), index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    changed_by: Mapped[str] = mapped_column(String(64))
    previous_type: Mapped[str] = mapped_column(String(16))
    previous_ignored: Mapped[bool] = mapped_column(Boolean)
    event_type: Mapped[str] = mapped_column(String(16))
    ignored: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str] = mapped_column(String(500))
