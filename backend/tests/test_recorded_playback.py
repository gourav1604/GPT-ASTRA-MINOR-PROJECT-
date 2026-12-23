from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import recorded
from app.services.detector import YOLO11BusDetector
from app.services.geometry import VirtualLineConfig
from app.services.tracker import TrackedObject
from app.services.video_processor import SingleCameraRunner


class Clip:
    def __init__(self, values):
        self.values = values
        self.index = -1
        self.closed = False

    def isOpened(self):
        return True

    def grab(self):
        self.index += 1
        return self.index < len(self.values)

    def get(self, prop):
        return self.index * 40

    def retrieve(self):
        return True, np.full((48, 80, 3), self.values[self.index], dtype=np.uint8)

    def release(self):
        self.closed = True


def test_replay_cache_matches_exact_frame_and_model(monkeypatch):
    import sys

    calls = []
    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=lambda path: None))
    monkeypatch.setattr(YOLO11BusDetector, "detect", lambda self, frame: calls.append(1) or [])
    detector = YOLO11BusDetector(__file__)
    frame = np.zeros((10, 20, 3), dtype=np.uint8)
    detector.detect_recorded(frame)
    detector.detect_recorded(frame.copy())
    frame[0, 0, 1] = 1
    detector.detect_recorded(frame)
    YOLO11BusDetector(__file__).detect_recorded(frame)
    assert len(calls) == 3


def test_interpolation_is_preview_only():
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    a = recorded.Sample(0, 0, frame, [TrackedObject(1, 0, 0, 10, 10, .9)])
    b = recorded.Sample(2, .08, frame, [TrackedObject(2, 0, 0, 1, 1, .5),
                                        TrackedObject(1, 6, 4, 16, 14, .8)])
    mid = recorded.preview_tracks(a, b, .04)
    assert len(mid) == 1 and mid[0].bottom_center == (8, 12)
    assert a.tracks[0].bottom_center == (5, 10)
    assert recorded.preview_tracks(a, None, .5) == []


def test_slow_detector_does_not_block_preview_or_lose_late_events(monkeypatch):
    values = [0, 1, 2, 3, 2, 5, 6, 7, 8]
    worker_clip = Clip(values)
    monkeypatch.setattr(recorded, "open_recording", lambda path: worker_clip)
    release = Event()
    calls, samples = [], []

    def detect(frame):
        calls.append(frame[0, 0, 0])
        if len(calls) == 3:
            assert release.wait(5)
        return []

    def evaluate(**kwargs):
        samples.append((kwargs["video_time_sec"], kwargs["frame_bgr"][0, 0, 0]))
        return [SimpleNamespace(event_type="EXIT")] if len(samples) == 5 else []

    engine = SimpleNamespace(process_frame_tracks=evaluate, suppressed_duplicates_total=0,
                             last_event_text="Exit")
    analysis = recorded.RecordedAnalysis("test", 25, 80, 2, SimpleNamespace(detect=detect),
                                         SimpleNamespace(update=lambda boxes, frame: []))
    runner = SingleCameraRunner()
    runner._total_frames = len(values)
    line = VirtualLineConfig(.1, .5, .9, .5, .4, .75)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(runner._play_recording, Clip(values), analysis, engine, None, line)
        try:
            with runner._frame_ready:
                assert runner._frame_ready.wait_for(lambda: runner._frame_seq == len(values), 3)
            assert not job.done() and len(samples) == 3
        finally:
            release.set()
        assert job.result(timeout=3) == len(values)
    assert calls == [0, 2, 6, 8]
    assert samples == [(0, 0), (.08, 2), (.16, 2), (.24, 6), (.32, 8)]
    assert runner._last_event_type == "EXIT" and worker_clip.closed


def test_cancel_with_full_lookahead_releases_decoder(monkeypatch):
    worker_clip = Clip(range(60))
    monkeypatch.setattr(recorded, "open_recording", lambda path: worker_clip)
    filled = Event()

    def detect(frame):
        if frame[0, 0, 0] == 16:
            filled.set()
        return []

    with recorded.RecordedAnalysis("test", 10, 80, 2, SimpleNamespace(detect=detect),
                                   SimpleNamespace(update=lambda boxes, frame: [])) as worker:
        assert worker.stride == 1
        assert filled.wait(2)
        assert worker.queue.full()
        assert [s.index for s in worker.due(0)] == [0]
    assert worker_clip.closed and worker.job.done()


def test_analysis_failure_is_visible(monkeypatch):
    clip = Clip([0])
    monkeypatch.setattr(recorded, "open_recording", lambda path: clip)

    def fail(frame):
        raise RuntimeError("failed detection")

    with recorded.RecordedAnalysis("test", 25, 80, 2, SimpleNamespace(detect=fail), None) as worker:
        worker.prime(Event())
        with pytest.raises(RuntimeError, match="failed detection"):
            list(worker.due(0))
    assert clip.closed
