from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, Integer, String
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
