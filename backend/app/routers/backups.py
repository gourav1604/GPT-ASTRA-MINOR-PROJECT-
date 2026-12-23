"""Portable event archives. Only the register, correction history and its JPEGs are exported."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Literal
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as CompressionError

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.config import settings
from app.database import get_db
from app.models import BusEvent, EventRevision
from app.routers.events import _resolve_snapshot_file
from app.security import require_admin


router = APIRouter(prefix="/api/events", tags=["Event backups"], dependencies=[Depends(require_admin)])
_MANIFEST = "events.json"
_MAX_JSON = 16 * 1024 * 1024
_MAX_JPEG = 5 * 1024 * 1024
_MAX_EVENTS = 40_000
Direction = Literal["ENTRY", "EXIT"]


def _utc(value: datetime) -> datetime:
    # SQLite stores our UTC timestamps without offsets.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


class _Record(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid", strict=True)
    event_type: Direction
    ignored: bool
    note: str | None = Field(max_length=500)

    @field_validator("occurred_at", "changed_at", check_fields=False)
    @classmethod
    def normalize_utc(cls, value: datetime) -> datetime:
        return _utc(value)


class _Revision(_Record):
    changed_at: datetime
    changed_by: str = Field(min_length=1, max_length=64)
    previous_type: Direction
    previous_ignored: bool
    note: str = Field(max_length=500)


class _Event(_Record):
    id: int = Field(gt=0)
    occurred_at: datetime
    event_date: str = Field(max_length=20)
    event_time: str = Field(max_length=16)
    source_type: str = Field(pattern=r"^[A-Z_]{1,32}$")
    session_id: str | None = Field(max_length=40)
    is_demo: bool
    corrected_by: str | None = Field(max_length=64)
    has_snapshot: bool = False
    history: list[_Revision] = Field(default_factory=list)

    @field_validator("event_date", "event_time")
    @classmethod
    def valid_label(cls, value: str, info: ValidationInfo) -> str:
        fmt = "%d %b %Y"
        if info.field_name == "event_time":
            fmt = "%I:%M:%S %p" if value.count(":") == 2 else "%I:%M %p"
        datetime.strptime(value, fmt)
        return value

    @property
    def member(self) -> str:
        return f"snapshots/{self.id}.jpg"


class _Archive(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: Literal["gatescribe-register-v1", "astra-register-v1"]
    events: list[_Event] = Field(max_length=_MAX_EVENTS)


def _check_size(total: int) -> None:
    if total > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"The archive exceeds the {settings.MAX_UPLOAD_MB} MB limit.")


@router.get("/backup")
def backup_events(db: Session = Depends(get_db)):
    # Use a consistent read transaction while a camera may be inserting events.
    db.execute(text("BEGIN"))
    archive = _Archive(format="gatescribe-register-v1", events=[])
    history = defaultdict(list)
    for revision in db.query(EventRevision).order_by(EventRevision.id):
        history[revision.event_id].append(_Revision.model_validate(revision))
    output = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        total = 0
        with ZipFile(output, "w") as bundle:
            for row in db.query(BusEvent).order_by(BusEvent.id).yield_per(500):
                event = _Event.model_validate(row)
                event.history = history[row.id]
                path = _resolve_snapshot_file(row)
                if path is not None:
                    size = path.stat().st_size
                    if size > _MAX_JPEG:
                        raise HTTPException(413, "A snapshot exceeds the 5 MB limit.")
                    total += size
                    _check_size(total)
                    bundle.write(path, event.member)
                    event.has_snapshot = True
                archive.events.append(event)
            manifest = archive.model_dump_json().encode()
            if len(manifest) > _MAX_JSON or len(archive.events) > _MAX_EVENTS:
                raise HTTPException(413, "The register is too large for one archive.")
            _check_size(total + len(manifest))
            bundle.writestr(_MANIFEST, manifest, compress_type=ZIP_DEFLATED)
        _check_size(output.tell())
        output.seek(0)
        return StreamingResponse(
            iter(lambda: output.read(1024 * 1024), b""),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="gatescribe-register.zip"', "Cache-Control": "no-store"},
            background=BackgroundTask(output.close),
        )
    except Exception:
        output.close()
        raise


def _read_manifest(bundle: ZipFile) -> _Archive:
    members = bundle.infolist()
    if len(members) > _MAX_EVENTS + 1:
        raise HTTPException(413, "Too many archive members.")
    _check_size(sum(item.file_size for item in members))
    for item in members:
        limit = _MAX_JSON if item.filename == _MANIFEST else _MAX_JPEG
        if item.file_size > limit:
            raise HTTPException(413, "An archive member is too large.")
        if (item.compress_type not in {ZIP_STORED, ZIP_DEFLATED} or item.flag_bits & 1
                or item.orig_filename != item.filename):
            raise ValueError("Unsupported archive member")
    if _MANIFEST not in bundle.namelist():
        raise ValueError("Missing manifest")
    archive = _Archive.model_validate_json(bundle.read(_MANIFEST))
    if len({event.id for event in archive.events}) != len(archive.events):
        raise ValueError("Duplicate event ID")
    expected = {_MANIFEST} | {event.member for event in archive.events if event.has_snapshot}
    # Never extract a path supplied by an upload, even for valid archives.
    if set(bundle.namelist()) != expected or len(members) != len(expected):
        raise ValueError("Unexpected or missing archive members")
    return archive


def _restore_image(payload: bytes, created: list[Path]) -> str:
    try:
        with Image.open(BytesIO(payload), formats=["JPEG"]) as image:
            if image.width * image.height > 8_000_000:
                raise ValueError("Oversize snapshot")
            image.load()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid JPEG") from exc
    path = settings.snapshots_path / f"cross_{uuid4().hex}.jpg"
    with path.open("xb") as stream:
        created.append(path)
        stream.write(payload)
    return path.name


def _merge(db: Session, bundle: ZipFile, archive: _Archive, created: list[Path]) -> dict[str, int]:
    # Serialize concurrent restores. A correction can change the direction or
    # exclusion status. Match immutable capture data and preserve multiplicity
    # when two buses in one video frame have exactly the same timestamp.
    db.execute(text("BEGIN IMMEDIATE"))
    existing = Counter(
        (_utc(when), source, session, demo)
        for when, source, session, demo in db.query(
            BusEvent.occurred_at, BusEvent.source_type, BusEvent.session_id, BusEvent.is_demo
        )
    )
    restored = 0
    for item in archive.events:
        key = (item.occurred_at, item.source_type, item.session_id, item.is_demo)
        if existing[key]:
            existing[key] -= 1
            continue
        row = BusEvent(**item.model_dump(exclude={"id", "history", "has_snapshot"}))
        if item.has_snapshot:
            row.snapshot_path = _restore_image(bundle.read(item.member), created)
        db.add(row)
        db.flush()
        for revision in item.history:
            db.add(EventRevision(event_id=row.id, **revision.model_dump()))
        restored += 1
    return {"restored": restored, "skipped": len(archive.events) - restored}


@router.post("/restore")
def restore_events(file: UploadFile = File(...), db: Session = Depends(get_db)) -> dict[str, int]:
    _check_size(file.size or 0)
    created: list[Path] = []
    try:
        try:
            with ZipFile(file.file) as bundle:
                result = _merge(db, bundle, _read_manifest(bundle), created)
        except (ValueError, BadZipFile, EOFError, CompressionError, NotImplementedError) as exc:
            raise HTTPException(400, "Invalid GateScribe AI register archive or snapshot.") from exc
        db.commit()
        return result
    except Exception:
        db.rollback()
        for path in created:
            path.unlink(missing_ok=True)
        raise
