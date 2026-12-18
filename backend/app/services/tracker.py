from __future__ import annotations

import os
from dataclasses import dataclass
from types import SimpleNamespace
from typing import List

import numpy as np

from app.config import settings


# Shared with the detector. Scores below the configured high threshold can
# maintain an existing track during occlusion, but cannot start a new one.
TRACK_LOW_THRESHOLD = 0.10


@dataclass
class DetectionBox:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float
    cls_id: int = 5  # COCO class 5 = bus


@dataclass
class TrackedObject:
    track_id: int
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float
    cls_id: int = 5

    @property
    def bottom_center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, self.y2)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


class _ResultsAdapter:
    """Minimal Ultralytics Results.boxes-compatible wrapper consumed by BYTETracker.update()."""

    def __init__(self, xywh: np.ndarray, conf: np.ndarray, cls: np.ndarray) -> None:
        self.xywh = xywh.astype(np.float32)
        self.conf = conf.astype(np.float32)
        self.cls = cls.astype(np.float32)

    def __len__(self) -> int:
        return int(len(self.conf))

    def __getitem__(self, mask) -> "_ResultsAdapter":
        return _ResultsAdapter(self.xywh[mask], self.conf[mask], self.cls[mask])


class BusTracker:
    """ByteTrack wrapper assigning persistent temporary track IDs across frames."""

    def __init__(
        self,
        track_high_thresh: float = 0.35,
        track_low_thresh: float = TRACK_LOW_THRESHOLD,
        new_track_thresh: float = 0.35,
        track_buffer: int = 30,
        match_thresh: float = 0.80,
    ) -> None:
        cfg_dir = settings.data_path / ".ultralytics"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        os.environ["YOLO_CONFIG_DIR"] = str(cfg_dir)
        from ultralytics.trackers.byte_tracker import BYTETracker

        args = SimpleNamespace(
            track_high_thresh=track_high_thresh,
            track_low_thresh=track_low_thresh,
            new_track_thresh=new_track_thresh,
            track_buffer=track_buffer,
            match_thresh=match_thresh,
            fuse_score=True,
        )
        self._tracker = BYTETracker(args)
        self._tracker.reset()

    def update(self, detections: List[DetectionBox], frame: np.ndarray | None = None) -> List[TrackedObject]:
        if detections:
            xywh = np.array(
                [
                    [(d.x1 + d.x2) / 2.0, (d.y1 + d.y2) / 2.0, max(1.0, d.x2 - d.x1), max(1.0, d.y2 - d.y1)]
                    for d in detections
                ],
                dtype=np.float32,
            )
            conf = np.array([d.conf for d in detections], dtype=np.float32)
            cls = np.array([d.cls_id for d in detections], dtype=np.float32)
        else:
            xywh = np.zeros((0, 4), dtype=np.float32)
            conf = np.zeros((0,), dtype=np.float32)
            cls = np.zeros((0,), dtype=np.float32)

        adapter = _ResultsAdapter(xywh=xywh, conf=conf, cls=cls)
        tracks_arr = self._tracker.update(adapter, img=frame)
        tracked: List[TrackedObject] = []
        if tracks_arr is not None and len(tracks_arr) > 0:
            for row in tracks_arr:
                # BYTETracker output row format: [x1, y1, x2, y2, track_id, score, cls, idx]
                x1, y1, x2, y2, track_id, score, cls_id = row[:7]
                tracked.append(
                    TrackedObject(
                        track_id=int(track_id),
                        x1=float(x1),
                        y1=float(y1),
                        x2=float(x2),
                        y2=float(y2),
                        conf=float(score),
                        cls_id=int(cls_id),
                    )
                )
        return tracked
