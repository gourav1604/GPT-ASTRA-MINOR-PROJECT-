from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
import uuid

import cv2
import numpy as np
from sqlalchemy.orm import Session

from app.models import BusEvent
from app.services.geometry import (
    DirectionType,
    VirtualLineConfig,
    ZoneType,
    determine_crossing_direction,
)
from app.services.time_utils import (
    format_event_date,
    format_event_time_12h,
    format_last_crossing_banner,
    now_in_configured_tz,
)
from app.services.tracker import TrackedObject


@dataclass
class TrackState:
    track_id: int
    stable_zone: Optional[ZoneType] = None
    stable_point: Optional[Tuple[float, float]] = None
    last_point: Optional[Tuple[float, float]] = None
    last_emitted_direction: Optional[DirectionType] = None
    last_emitted_time_sec: float = -1e9


@dataclass
class RecentCrossingRecord:
    direction: DirectionType
    point: Tuple[float, float]
    time_sec: float


class CrossingEventEngine:
    """Stateful virtual-line crossing and duplicate-suppression engine for bus_events."""

    def __init__(
        self,
        line_config: VirtualLineConfig,
        cooldown_sec: int = 30,
        now_fn: Callable[[], datetime] = now_in_configured_tz,
    ) -> None:
        self.line = line_config
        self.cooldown_sec = cooldown_sec
        self.now_fn = now_fn

        self.tracks: Dict[int, TrackState] = {}
        self.recent_crossings: List[RecentCrossingRecord] = []
        self.suppressed_duplicates_total: int = 0
        self.last_event_text: Optional[str] = None

    def process_frame_tracks(
        self,
        frame_width: int,
        frame_height: int,
        tracked_objects: List[TrackedObject],
        video_time_sec: float,
        db: Optional[Session] = None,
        frame_bgr: Optional[np.ndarray] = None,
        snapshots_dir: Optional[Path] = None,
    ) -> List[BusEvent]:
        """Update track positions, evaluate virtual-line crossings, and persist one BusEvent per crossing."""
        fw = max(frame_width, 1)
        fh = max(frame_height, 1)
        emitted_events: List[BusEvent] = []

        for obj in tracked_objects:
            state = self.tracks.setdefault(obj.track_id, TrackState(track_id=obj.track_id))

            bx, by = obj.bottom_center
            nx = max(0.0, min(1.0, bx / float(fw)))
            ny = max(0.0, min(1.0, by / float(fh)))
            curr_point = (nx, ny)
            curr_zone = self.line.classify_zone(nx, ny)

            direction = determine_crossing_direction(
                prev_stable_zone=state.stable_zone,
                current_zone=curr_zone,
                prev_point=state.stable_point,
                curr_point=curr_point,
                line=self.line,
            )

            if direction is not None:
                if self._is_duplicate_crossing(state, direction, curr_point, video_time_sec):
                    self.suppressed_duplicates_total += 1
                    state.stable_zone = curr_zone
                    state.stable_point = curr_point
                    state.last_point = curr_point
                    continue

                occurred_local = self.now_fn()
                event_date = format_event_date(occurred_local)
                event_time = format_event_time_12h(occurred_local)
                occurred_utc = (
                    occurred_local.astimezone(timezone.utc)
                    if occurred_local.tzinfo is not None
                    else occurred_local.replace(tzinfo=timezone.utc)
                )

                snapshot_name: Optional[str] = None
                if frame_bgr is not None and snapshots_dir is not None:
                    snapshot_name = _save_crossing_snapshot(
                        frame_bgr=frame_bgr,
                        obj=obj,
                        direction=direction,
                        event_time=event_time,
                        line=self.line,
                        snapshots_dir=snapshots_dir,
                    )

                ev = BusEvent(
                    event_type=direction,
                    occurred_at=occurred_utc,
                    event_date=event_date,
                    event_time=event_time,
                    snapshot_path=snapshot_name,
                )
                if db is not None:
                    db.add(ev)
                    db.commit()
                    db.refresh(ev)

                emitted_events.append(ev)
                self.recent_crossings.append(
                    RecentCrossingRecord(
                        direction=direction,
                        point=curr_point,
                        time_sec=video_time_sec,
                    )
                )
                self.last_event_text = format_last_crossing_banner(direction, event_time)
                state.last_emitted_direction = direction
                state.last_emitted_time_sec = video_time_sec

            if curr_zone != "DEADBAND":
                state.stable_zone = curr_zone
                state.stable_point = curr_point
            state.last_point = curr_point

        return emitted_events

    def _is_duplicate_crossing(
        self,
        state: TrackState,
        direction: DirectionType,
        curr_point: Tuple[float, float],
        video_time_sec: float,
    ) -> bool:
        # 1. Same track cannot repeat the same direction within cooldown
        if (
            state.last_emitted_direction == direction
            and (video_time_sec - state.last_emitted_time_sec) < self.cooldown_sec
        ):
            return True

        # 2. Recovering from tracking loss where ByteTrack assigns a new track_id for the same crossing
        for rec in reversed(self.recent_crossings):
            dt = video_time_sec - rec.time_sec
            if dt > self.cooldown_sec:
                break
            if rec.direction != direction:
                continue
            if dt <= 3.5:
                spatial_dist = ((curr_point[0] - rec.point[0]) ** 2 + (curr_point[1] - rec.point[1]) ** 2) ** 0.5
                if spatial_dist < 0.14:
                    return True

        return False


def _save_crossing_snapshot(
    frame_bgr: np.ndarray,
    obj: TrackedObject,
    direction: DirectionType,
    event_time: str,
    line: VirtualLineConfig,
    snapshots_dir: Path,
) -> Optional[str]:
    """Save an annotated crossing proof thumbnail and return its filename."""
    try:
        img = frame_bgr.copy()
        fh, fw = img.shape[:2]
        if fw > 640:
            scale = 640.0 / float(fw)
            img = cv2.resize(img, (640, max(1, int(round(fh * scale)))), interpolation=cv2.INTER_AREA)
            scale_x = img.shape[1] / float(max(fw, 1))
            scale_y = img.shape[0] / float(max(fh, 1))
        else:
            scale_x = 1.0
            scale_y = 1.0

        sh, sw = img.shape[:2]
        p1 = (int(line.x1 * sw), int(line.y1 * sh))
        p2 = (int(line.x2 * sw), int(line.y2 * sh))
        cv2.line(img, p1, p2, (20, 184, 166), 2)

        color = (129, 185, 16) if direction == "ENTRY" else (68, 68, 239)
        x1 = max(0, int(obj.x1 * scale_x))
        y1 = max(0, int(obj.y1 * scale_y))
        x2 = min(sw - 1, int(obj.x2 * scale_x))
        y2 = min(sh - 1, int(obj.y2 * scale_y))
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)

        tag = f"{'ENTERED' if direction == 'ENTRY' else 'EXITED'} at {event_time}"
        cv2.rectangle(img, (8, 8), (min(sw - 8, 265), 34), (15, 23, 42), -1)
        cv2.putText(img, tag, (14, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA)

        snapshots_dir.mkdir(parents=True, exist_ok=True)
        filename = f"cross_{uuid.uuid4().hex[:12]}.jpg"
        ok_enc, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok_enc:
            return None
        (snapshots_dir / filename).write_bytes(buf.tobytes())
        return filename
    except Exception:
        return None
