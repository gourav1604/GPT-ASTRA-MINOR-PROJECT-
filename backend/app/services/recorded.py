"""Recorded video has two clocks. Only presentation follows wall time."""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from queue import Empty, Full, Queue
from threading import Event
from typing import Iterator

import cv2
import numpy as np

from app.services.detector import YOLO11BusDetector
from app.services.tracker import BusTracker, TrackedObject


def open_recording(path: str) -> cv2.VideoCapture:
    # Two independent readers should leave CPU capacity for inference and the UI.
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
        if cap.isOpened():
            return cap
        cap.release()
    return cv2.VideoCapture(path)


def resize_max_width(frame: np.ndarray, max_width: int) -> np.ndarray:
    """Resize BGR frame preserving aspect ratio when width exceeds max_width."""
    if max_width <= 0 or frame.shape[1] <= max_width:
        return frame
    scale = max_width / float(frame.shape[1])
    new_h = max(1, int(round(frame.shape[0] * scale)))
    return cv2.resize(frame, (max_width, new_h), interpolation=cv2.INTER_AREA)


def media_times(cap: cv2.VideoCapture, fps: float) -> Iterator[float]:
    """Grab every frame and preserve variable frame timing on both decoders."""
    last = -1.0
    origin = 0.0
    while cap.grab():
        pts = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        if last < 0:
            origin = pts if math.isfinite(pts) else 0.0
        pts -= origin
        if not math.isfinite(pts) or pts <= last:
            pts = 0.0 if last < 0 else last + 1 / fps
        yield pts
        last = pts


def read_frame(cap: cv2.VideoCapture, width: int) -> np.ndarray:
    ok, frame = cap.retrieve()
    if not ok or frame is None:
        raise ValueError("Cannot decode recording frame.")
    return resize_max_width(frame, width)


@dataclass
class Sample:
    index: int
    pts: float
    frame: np.ndarray
    tracks: list[TrackedObject]


def preview_tracks(before: Sample | None, after: Sample | None, pts: float) -> list[TrackedObject]:
    """Never pass these interpolated coordinates to crossing detection."""
    if before is None or pts - before.pts > .25:
        return []
    if after is None or not before.pts < pts < after.pts:
        return before.tracks
    weight = (pts - before.pts) / (after.pts - before.pts)
    following = {t.track_id: t for t in after.tracks}
    result = []
    for t in before.tracks:
        n = following.get(t.track_id)
        if n is None:
            result.append(t)
        else:
            result.append(replace(t, x1=t.x1 + (n.x1 - t.x1) * weight,
                                  y1=t.y1 + (n.y1 - t.y1) * weight,
                                  x2=t.x2 + (n.x2 - t.x2) * weight,
                                  y2=t.y2 + (n.y2 - t.y2) * weight))
    return result


class RecordedAnalysis:
    """Bounded lookahead. Slow inference never blocks playback or skips samples."""

    def __init__(self, path: str, fps: float, width: int, stride: int,
                 detector: YOLO11BusDetector, tracker: BusTracker):
        self.path, self.fps, self.width = path, fps, width
        # Keep at least the original sample rate, using more frames on low-FPS clips.
        self.stride = max(1, min(stride, int(fps / 12)))
        self.detector, self.tracker = detector, tracker
        self.queue: Queue[Sample] = Queue(maxsize=16)
        self.stop = Event()
        self.before: Sample | None = None
        self.after: Sample | None = None

    def __enter__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recorded-analysis")
        self.job = self.pool.submit(self._analyze)
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.pool.shutdown(wait=True)

    def _analyze(self) -> int:
        if isinstance(self.detector, YOLO11BusDetector):
            import torch
            threads = torch.get_num_threads()
            try:
                torch.set_num_threads(min(4, threads))
                return self._analyze_frames()
            finally:
                torch.set_num_threads(threads)
        return self._analyze_frames()

    def _analyze_frames(self) -> int:
        cap = open_recording(self.path)
        count = 0

        def frames():
            nonlocal count
            for idx, pts in enumerate(media_times(cap, self.fps)):
                if self.stop.is_set():
                    return
                count += 1
                if idx % self.stride == 0:
                    yield idx, pts, read_frame(cap, self.width)

        previous = None
        boxes = []
        predict = getattr(self.detector, "detect_recorded", self.detector.detect)
        try:
            if not cap.isOpened():
                raise ValueError("Unable to open recording for detection.")
            # Prepare just one more sample while inference uses the current frame.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="recorded-decode") as reader:
                stream = frames()
                pending = reader.submit(next, stream, None)
                while not self.stop.is_set():
                    item = pending.result()
                    if item is None:
                        break
                    pending = reader.submit(next, stream, None)
                    idx, pts, frame = item
                    # Repeated frames still advance the tracker and crossing clock.
                    if previous is None or not np.array_equal(previous, frame):
                        boxes = predict(frame)
                    previous = frame
                    sample = Sample(idx, pts, frame, self.tracker.update(boxes, frame))
                    while not self.stop.is_set():
                        try:
                            self.queue.put(sample, timeout=.05)
                            break
                        except Full:
                            continue
        finally:
            cap.release()
        return count

    def prime(self, cancel: Event) -> None:
        # A small head start provides the next keyframe for interpolation.
        until = time.perf_counter() + 1.2
        while self.queue.qsize() < 12 and not self.job.done() and time.perf_counter() < until:
            if cancel.wait(.005):
                return

    def due(self, index: int) -> Iterator[Sample]:
        if self.job.done():
            self.job.result()  # surface worker failures during playback
        while True:
            if self.after is None:
                try:
                    self.after = self.queue.get_nowait()
                except Empty:
                    return
            if self.after.index > index:
                return
            self.before, self.after = self.after, None
            yield self.before

    def pending(self) -> bool:
        return not self.job.done() or self.after is not None or not self.queue.empty()


class PlaybackClock:
    def __init__(self, cancel: Event, pause: Event):
        self.cancel, self.pause = cancel, pause
        self.start = time.perf_counter()

    def wait(self, pts: float) -> bool:
        while not self.cancel.is_set():
            if self.pause.is_set():
                paused_at = time.perf_counter()
                while self.pause.is_set() and not self.cancel.wait(.01):
                    pass
                self.start += time.perf_counter() - paused_at
                continue
            remaining = self.start + pts - time.perf_counter()
            if remaining <= 0:
                return True
            self.cancel.wait(min(remaining, .02))
        return False

    def behind(self, pts: float, fps: float) -> bool:
        return time.perf_counter() - self.start - pts > 1 / min(fps, 30)
