from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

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

                ev = BusEvent(
                    event_type=direction,
                    occurred_at=occurred_utc,
                    event_date=event_date,
                    event_time=event_time,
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
