"""One campus schedule and an opt-in snapshot retention policy."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from threading import RLock
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import settings

_lock = RLock()
_CLOCK = r"^(?:[01]\d|2[0-3]):[0-5]\d$"


def clock(minutes: int) -> str:
    hour, minute = divmod(minutes, 60)
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def minutes(raw: str) -> int:
    hh, mm = raw.split(":")
    return int(hh) * 60 + int(mm)


class Preferences(BaseModel):
    model_config = ConfigDict(frozen=True)
    entry_start: str = Field(default="08:45", pattern=_CLOCK)
    entry_end: str = Field(default="09:35", pattern=_CLOCK)
    retention_days: int = Field(default=0, ge=0, le=3650)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.entry_end <= self.entry_start:
            raise ValueError("Entry end must be later than start on the same day.")
        return self

    @property
    def start(self):
        return minutes(self.entry_start)

    @property
    def end(self):
        return minutes(self.entry_end)

    @property
    def label(self):
        return f"{clock(self.start)} – {clock(self.end)}"

    @property
    def slots(self):
        def key(m):
            return f"{m//60}{m%60:02}"
        bounds = [0, max(0, self.start - 30), self.start, self.end+1, min(1440,self.end+26), 1440]
        result = []
        for start, end, kind in zip(bounds, bounds[1:], ("EARLY","EARLY","ON_TIME","LATE","LATE")):
            if start >= end:
                continue
            result.append((start, end, f"{key(start)}_{key(end-1)}", f"{clock(start)} – {clock(end-1)}", kind))
        return result


@lru_cache(maxsize=8)
def _read(path: Path):
    return Preferences.model_validate_json(path.read_bytes()) if path.is_file() else Preferences()


def current():
    with _lock:
        return _read(settings.data_path / "guard_settings.json")


def save(prefs: Preferences):
    with _lock:
        path = settings.data_path / "guard_settings.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(prefs.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)
        _read.cache_clear()


def clean_snapshots():
    """Expire evidence by file age, never the event records or the demo asset."""
    days = current().retention_days
    if not days:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    for path in settings.snapshots_path.glob("cross_*.jpg"):
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            continue
