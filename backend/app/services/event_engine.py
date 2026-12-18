from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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
    get_configured_tz,
    now_in_configured_tz,
)
from app.services.tracker import TrackedObject


# Bridge only short ID changes at the gate. An established second track is
# independent even if both buses cross the same part of the line together.
_ID_SWITCH_GAP_SEC = 0.75
_TRACK_RETENTION_SEC = 5.0


@dataclass
class TrackState:
    first_seen_sec: float
    last_seen_sec: float
    observations: int = 0
    stable_zone: Optional[ZoneType] = None
    stable_point: Optional[Tuple[float, float]] = None
    pending_zone: Optional[ZoneType] = None
    last_point: Optional[Tuple[float, float]] = None
    box_size: Tuple[float, float] = (0, 0)
    last_emitted_direction: Optional[DirectionType] = None
    last_emitted_time_sec: float = -1e9
    last_emitted_point: Optional[Tuple[float, float]] = None

    def similar_size(self, size: Tuple[float, float]) -> bool:
        return all(0.65 * old <= new <= 1.5 * old for old, new in zip(self.box_size, size))


class CrossingEventEngine:
    """Stateful virtual-line crossing and duplicate-suppression engine for bus_events."""

    def __init__(
        self,
        line_config: VirtualLineConfig,
        cooldown_sec: int = 30,
        now_fn: Callable[[], datetime] = now_in_configured_tz,
        *,
        source_type: str = "LIVE",
        session_id: str | None = None,
        recording_start: datetime | None = None,
        is_demo: bool = False,
    ) -> None:
        self.line = line_config
        self.cooldown_sec = cooldown_sec
        self.now_fn = now_fn
        self.source_type = source_type
        self.session_id = session_id
        self.is_demo = is_demo
        if recording_start is not None and recording_start.tzinfo is None:
            recording_start = recording_start.replace(tzinfo=get_configured_tz())
        self.recording_start_utc = recording_start.astimezone(timezone.utc) if recording_start else None

        self.tracks: Dict[int, TrackState] = {}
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
        self.tracks = {
            key: state for key, state in self.tracks.items()
            if 0 <= video_time_sec - state.last_seen_sec <= _TRACK_RETENTION_SEC
        }
        visible_ids = {obj.track_id for obj in tracked_objects}
        new_ids = visible_ids - self.tracks.keys()

        for obj in tracked_objects:
            bx, by = obj.bottom_center
            nx = max(0.0, min(1.0, bx / float(fw)))
            ny = max(0.0, min(1.0, by / float(fh)))
            curr_point = (nx, ny)
            curr_zone = self.line.classify_zone(nx, ny)
            size = ((obj.x2 - obj.x1) / fw, (obj.y2 - obj.y1) / fh)
            if obj.track_id in new_ids and len(new_ids) == 1:
                self._recover_lost_track(obj.track_id, curr_point, size, video_time_sec, visible_ids)
            state = self.tracks.setdefault(obj.track_id, TrackState(video_time_sec, video_time_sec))
            state.observations += 1
            state.last_seen_sec = video_time_sec
            state.box_size = size
            state.last_point = curr_point

            direction = determine_crossing_direction(
                prev_stable_zone=state.stable_zone,
                current_zone=curr_zone,
                prev_point=state.stable_point,
                curr_point=curr_point,
                line=self.line,
            )

            # A stopped bus can jitter just past either side of the deadband.
            # For marginal crossings wait for a second observation, while a
            # decisive movement across the gate can be logged immediately.
            if (direction and abs(self.line.signed_distance(nx, ny)) < 1.5 * self.line.hysteresis_margin
                    and state.pending_zone != curr_zone):
                state.pending_zone = curr_zone
                continue
            state.pending_zone = None
            if curr_zone != "DEADBAND":
                state.stable_zone = curr_zone
                state.stable_point = curr_point

            if direction is not None:
                if self._is_duplicate_crossing(state, direction, curr_point, video_time_sec, visible_ids):
                    self.suppressed_duplicates_total += 1
                    continue

                if self.recording_start_utc is not None:
                    occurred_utc = self.recording_start_utc + timedelta(seconds=video_time_sec)
                else:
                    now = self.now_fn()
                    occurred_utc = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
                event_date = format_event_date(occurred_utc)
                event_time = format_event_time_12h(occurred_utc, seconds=True)

                snapshot_name: Optional[str] = None
                if frame_bgr is not None and snapshots_dir is not None:
                    snapshot_name = _save_crossing_snapshot(
                        frame_bgr=frame_bgr,
                        obj=obj,
                        direction=direction,
                        event_date=event_date,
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
                    source_type=self.source_type,
                    session_id=self.session_id,
                    is_demo=self.is_demo,
                )
                if db is not None:
                    db.add(ev)
                    db.commit()
                    db.refresh(ev)

                emitted_events.append(ev)
                self.last_event_text = format_last_crossing_banner(direction, event_time)
                state.last_emitted_direction = direction
                state.last_emitted_time_sec = video_time_sec
                state.last_emitted_point = curr_point

        return emitted_events

    def _recover_lost_track(
        self,
        new_id: int,
        point: Tuple[float, float],
        size: Tuple[float, float],
        time_sec: float,
        visible_ids: set[int],
    ) -> None:
        """Carry over the approach if the tracker changes ID right on the gate."""
        candidates = []
        for old_id, prior in self.tracks.items():
            if old_id in visible_ids or time_sec - prior.last_seen_sec > _ID_SWITCH_GAP_SEC:
                continue
            if prior.last_emitted_direction or prior.last_point is None or not prior.similar_size(size):
                continue
            x, y = prior.last_point
            if abs(self.line.signed_distance(x, y)) > 0.10:
                continue
            if abs(point[0] - x) <= 0.75 * size[0] and abs(point[1] - y) <= 0.75 * size[1]:
                candidates.append(old_id)
        if len(candidates) == 1:
            self.tracks[new_id] = self.tracks.pop(candidates[0])

    def _is_duplicate_crossing(
        self,
        state: TrackState,
        direction: DirectionType,
        curr_point: Tuple[float, float],
        video_time_sec: float,
        visible_ids: set[int],
    ) -> bool:
        # 1. Same track cannot repeat the same direction within cooldown
        if (
            state.last_emitted_direction == direction
            and (video_time_sec - state.last_emitted_time_sec) < self.cooldown_sec
        ):
            return True

        # 2. Reject a replay under a new ID only when the old track disappeared
        # just before a very short, similarly sized track repeated the crossing.
        if state.observations > 2:
            return False
        for old_id, prior in self.tracks.items():
            if old_id in visible_ids or prior.last_emitted_direction != direction:
                continue
            if not 0 < state.first_seen_sec - prior.last_seen_sec <= _ID_SWITCH_GAP_SEC:
                continue
            if video_time_sec - prior.last_emitted_time_sec > min(3.5, self.cooldown_sec):
                continue
            if prior.last_emitted_point is None or not prior.similar_size(state.box_size):
                continue
            x, y = prior.last_emitted_point
            w, h = state.box_size
            if abs(x - curr_point[0]) < 0.35 * w and abs(y - curr_point[1]) < 0.35 * h:
                return True

        return False


def _save_crossing_snapshot(
    frame_bgr: np.ndarray,
    obj: TrackedObject,
    direction: DirectionType,
    event_date: str,
    event_time: str,
    line: VirtualLineConfig,
    snapshots_dir: Path,
) -> Optional[str]:
    """Save an annotated crossing proof thumbnail and return its filename."""
    try:
        img = frame_bgr.copy()
        fh, fw = img.shape[:2]
        if fw > 960:
            scale = 960.0 / float(fw)
            img = cv2.resize(img, (960, max(1, int(round(fh * scale)))), interpolation=cv2.INTER_AREA)
            scale_x = img.shape[1] / float(max(fw, 1))
            scale_y = img.shape[0] / float(max(fh, 1))
        else:
            scale_x = 1.0
            scale_y = 1.0

        sh, sw = img.shape[:2]
        p1 = (int(line.x1 * sw), int(line.y1 * sh))
        p2 = (int(line.x2 * sw), int(line.y2 * sh))
        dark = (42, 23, 15)
        cv2.line(img, p1, p2, dark, 4, cv2.LINE_AA)
        cv2.line(img, p1, p2, (230, 215, 30), 2, cv2.LINE_AA)

        color = (143, 223, 46) if direction == "ENTRY" else (86, 89, 255)
        x1 = max(0, int(obj.x1 * scale_x))
        y1 = max(0, int(obj.y1 * scale_y))
        x2 = min(sw - 1, int(obj.x2 * scale_x))
        y2 = min(sh - 1, int(obj.y2 * scale_y))
        cv2.rectangle(img, (x1, y1), (x2, y2), dark, 4)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        anchor = (int(obj.bottom_center[0] * scale_x), y2)
        cv2.circle(img, anchor, 6, dark, -1, cv2.LINE_AA)
        cv2.circle(img, anchor, 4, color, -1, cv2.LINE_AA)

        # A separate footer keeps both the vehicle and the gate unobstructed.
        tag = f"{direction}    {event_date}    {event_time}"
        font = cv2.FONT_HERSHEY_SIMPLEX
        text_width = cv2.getTextSize(tag, font, 1.0, 1)[0][0]
        font_scale = max(0.2, min(0.65, (sw - 28) / text_width))
        img = cv2.copyMakeBorder(img, 0, 38, 0, 0, cv2.BORDER_CONSTANT, value=dark)
        cv2.rectangle(img, (0, sh), (5, sh + 37), color, -1)
        cv2.putText(img, tag, (14, sh + 25), font, font_scale, (255, 255, 255), 1, cv2.LINE_AA)

        snapshots_dir.mkdir(parents=True, exist_ok=True)
        filename = f"cross_{uuid.uuid4().hex[:12]}.jpg"
        ok_enc, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok_enc:
            return None
        (snapshots_dir / filename).write_bytes(buf.tobytes())
        return filename
    except (cv2.error, OSError):
        return None
