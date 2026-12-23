from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2
import numpy as np
import pytest

from app.models import BusEvent
from app.services.detector import YOLO11BusDetector
from app.services.event_engine import CrossingEventEngine
from app.services.geometry import VirtualLineConfig
from app.services.tracker import BusTracker, DetectionBox, TrackedObject


def _fixed_now():
    return datetime(2026, 12, 8, 22, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def test_virtual_line_crossing_both_directions_and_angled_zone(test_env):
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        line = VirtualLineConfig(0.10, 0.55, 0.90, 0.55, 0.50, 0.85, 0.025)

        # OUTSIDE -> INSIDE = ENTRY
        eng_entry = CrossingEventEngine(line, now_fn=_fixed_now)
        ev_entry = []
        for idx, yn in enumerate([0.25, 0.35, 0.45, 0.55, 0.65, 0.78]):
            y2 = yn * 500
            obj = TrackedObject(track_id=1, x1=300, y1=y2 - 120, x2=500, y2=y2, conf=0.9)
            ev_entry.extend(eng_entry.process_frame_tracks(800, 500, [obj], idx * 0.2, db=db))
        assert len(ev_entry) == 1
        assert ev_entry[0].event_type == "ENTRY"
        assert ev_entry[0].event_date == "08 Dec 2026"
        assert ev_entry[0].event_time == "10:09:00 PM"
        assert eng_entry.last_event_text == "Last: Bus Entered at 10:09:00 PM"

        # INSIDE -> OUTSIDE = EXIT
        eng_exit = CrossingEventEngine(line, now_fn=_fixed_now)
        ev_exit = []
        for idx, yn in enumerate([0.80, 0.70, 0.56, 0.44, 0.32]):
            y2 = yn * 500
            obj = TrackedObject(track_id=2, x1=300, y1=y2 - 120, x2=500, y2=y2, conf=0.9)
            ev_exit.extend(eng_exit.process_frame_tracks(800, 500, [obj], 50.0 + idx * 0.2, db=db))
        assert len(ev_exit) == 1
        assert ev_exit[0].event_type == "EXIT"
        assert eng_exit.last_event_text == "Last: Bus Exited at 10:09:00 PM"

        # Angled diagonal virtual line with flipped inside reference
        diag_line = VirtualLineConfig(0.20, 0.80, 0.80, 0.20, 0.15, 0.15, 0.025)
        assert diag_line.classify_zone(0.15, 0.15) == "INSIDE"
        assert diag_line.classify_zone(0.85, 0.85) == "OUTSIDE"
    finally:
        db.close()


def test_no_crossing_and_jitter_suppression(test_env):
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        line = VirtualLineConfig(0.10, 0.55, 0.90, 0.55, 0.50, 0.85, 0.03)
        eng = CrossingEventEngine(line, now_fn=_fixed_now)

        # Bus approaches OUTSIDE zone, pauses before line, reverses back OUTSIDE -> 0 events
        for idx, yn in enumerate([0.22, 0.30, 0.42, 0.49, 0.43, 0.31]):
            obj = TrackedObject(track_id=10, x1=300, y1=yn * 500 - 100, x2=500, y2=yn * 500, conf=0.9)
            assert eng.process_frame_tracks(800, 500, [obj], idx * 0.2, db=db) == []

        # Bus oscillates inside deadband (+/- 0.03 around 0.55) -> 0 events
        for idx, yn in enumerate([0.53, 0.57, 0.54, 0.56, 0.535, 0.565]):
            obj = TrackedObject(track_id=11, x1=300, y1=yn * 500 - 100, x2=500, y2=yn * 500, conf=0.9)
            assert eng.process_frame_tracks(800, 500, [obj], 5.0 + idx * 0.2, db=db) == []
    finally:
        db.close()


def test_duplicate_suppression_and_tracking_interruption_recovery(test_env):
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        frame = np.zeros((500, 800, 3), dtype=np.uint8)
        line = VirtualLineConfig(0.10, 0.55, 0.90, 0.55, 0.50, 0.85, 0.025)

        # Brief tracking interruption mid-crossing recovers via ByteTrack -> 1 event total
        tracker = BusTracker(track_high_thresh=0.35, new_track_thresh=0.35, track_buffer=30)
        eng = CrossingEventEngine(line, cooldown_sec=30, now_fn=_fixed_now)

        emitted = []
        y_positions = [0.25, 0.32, 0.40, 0.46, None, None, None, None, None, 0.62, 0.72, 0.82]
        for idx, yn in enumerate(y_positions):
            dets = (
                [DetectionBox(x1=290, y1=yn * 500 - 120, x2=510, y2=yn * 500, conf=0.92)]
                if yn is not None
                else []
            )
            tracks = tracker.update(dets, frame)
            emitted.extend(eng.process_frame_tracks(800, 500, tracks, idx * 0.2, db=db))

        assert len(emitted) == 1
        assert emitted[0].event_type == "ENTRY"

        # New track ID crossing same location within 3.5s -> suppressed as duplicate
        suppressed = []
        for idx, yn in enumerate([0.40, 0.65]):
            obj = TrackedObject(track_id=999, x1=295, y1=yn * 500 - 120, x2=505, y2=yn * 500, conf=0.91)
            suppressed.extend(eng.process_frame_tracks(800, 500, [obj], 2.5 + idx * 0.2, db=db))

        assert suppressed == []
        assert eng.suppressed_duplicates_total >= 1
    finally:
        db.close()


def _bus(track_id: int, y: int, x: int = 500) -> TrackedObject:
    """Bottom-center in a 1000 x 1000 frame with the gate at y=550."""
    return TrackedObject(track_id, x - 100, y - 130, x + 100, y, 0.93)


_GATE = VirtualLineConfig(0.10, 0.55, 0.90, 0.55, 0.50, 0.85)


@pytest.mark.parametrize("together", [True, False])
def test_two_buses_close_together_get_independent_events(together):
    engine = CrossingEventEngine(_GATE)
    engine.process_frame_tracks(1000, 1000, [_bus(1, 500), _bus(2, 490, 550)], 0.0)
    # These track IDs are simultaneously visible, even if the leading bus
    # disappears before the second crosses the same area a moment later.
    rows = engine.process_frame_tracks(
        1000, 1000, [_bus(1, 610), _bus(2, 610 if together else 510, 550)], 0.1
    )
    rows += engine.process_frame_tracks(1000, 1000, [_bus(2, 610, 550)], 0.2)
    assert [row.event_type for row in rows] == ["ENTRY", "ENTRY"]
    assert engine.suppressed_duplicates_total == 0


def test_stopped_bus_jitter_then_return_trip():
    engine = CrossingEventEngine(_GATE)
    # Single-frame excursions just beyond the margin do not count.
    sequence = [490, 520, 580, 520, 580, 520, 580, 581, 630, 630, 630, 520, 580, 490]
    rows = []
    for idx, y in enumerate(sequence):
        rows += engine.process_frame_tracks(1000, 1000, [_bus(7, y)], idx / 10)
        if idx < 7:
            assert not rows
    assert [row.event_type for row in rows] == ["ENTRY", "EXIT"]


@pytest.mark.parametrize(("start", "end", "expected"), [(510, 600, "ENTRY"), (600, 510, "EXIT")])
def test_unambiguous_track_id_switch_mid_crossing(start, end, expected):
    engine = CrossingEventEngine(_GATE)
    engine.process_frame_tracks(1000, 1000, [_bus(8, start)], 0.0)
    engine.process_frame_tracks(1000, 1000, [_bus(8, 550)], 0.1)
    engine.process_frame_tracks(1000, 1000, [], 0.2)
    rows = engine.process_frame_tracks(1000, 1000, [_bus(11, end)], 0.3)
    assert [row.event_type for row in rows] == [expected]
    assert not engine.process_frame_tracks(1000, 1000, [_bus(11, end)], 0.4)
    engine.process_frame_tracks(1000, 1000, [], 60)
    assert not engine.tracks


def test_do_not_infer_crossing_from_ambiguous_or_expired_approach():
    engine = CrossingEventEngine(_GATE)
    engine.process_frame_tracks(1000, 1000, [_bus(1, 510), _bus(2, 510, 560)], 0)
    assert not engine.process_frame_tracks(1000, 1000, [_bus(3, 600)], 0.2)
    assert not engine.process_frame_tracks(1000, 1000, [_bus(1, 600)], 30)


def test_low_confidence_can_bridge_existing_track_but_cannot_start_one(test_env):
    tracker = BusTracker(track_high_thresh=0.35, new_track_thresh=0.35)
    weak = DetectionBox(100, 100, 300, 300, 0.20)
    assert not tracker.update([weak])
    strong = DetectionBox(100, 100, 300, 300, 0.90)
    tracker.update([strong])
    track, = tracker.update([strong])
    bridged, = tracker.update([weak, DetectionBox(500, 100, 700, 300, 0.20)])
    assert bridged.track_id == track.track_id
    assert bridged.conf == pytest.approx(0.20)


def test_mp4_session_uses_capture_time_and_saves_unobstructed_proof(test_env):
    # Local 23:59:58 plus 3.25 seconds falls on the following day. Wall-clock
    # time is unrelated to the video's real capture time.
    engine = CrossingEventEngine(
        _GATE,
        now_fn=_fixed_now,
        source_type="RECORDED_VIDEO",
        session_id="recording-123",
        recording_start=datetime(2026, 12, 14, 23, 59, 58),
        is_demo=True,
    )
    snapshots = test_env["data_dir"] / "snapshots"
    frame = np.zeros((1000, 1000, 3), dtype=np.uint8)
    with test_env["SessionLocal"]() as db:
        engine.process_frame_tracks(1000, 1000, [_bus(1, 500)], 3, db=db)
        engine.process_frame_tracks(
            1000, 1000, [_bus(1, 620)], 3.25, db=db, frame_bgr=frame, snapshots_dir=snapshots
        )
        row = db.query(BusEvent).one()
        assert (row.source_type, row.session_id, row.is_demo) == ("RECORDED_VIDEO", "recording-123", True)
        assert (row.event_date, row.event_time) == ("15 Dec 2026", "12:00:01 AM")
        assert row.occurred_at.replace(tzinfo=timezone.utc) == datetime(
            2026, 12, 14, 18, 30, 1, 250000, tzinfo=timezone.utc
        )
        assert row.snapshot_path and not frame.any()
        image = cv2.imdecode(np.frombuffer((snapshots / row.snapshot_path).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        assert image.shape[0] > image.shape[1]  # timestamp footer is outside the original square image
        assert image[:image.shape[1]].any()


@pytest.mark.skipif(os.getenv("GATESCRIBE_TEST_DEMO", os.getenv("ASTRA_TEST_DEMO")) != "1", reason="Requires demo MP4 and local YOLO11n weights")
def test_sistec_clip_tracks_three_entries_and_one_return(test_env):
    backend = Path(__file__).resolve().parents[1]
    detector = YOLO11BusDetector(backend / "models" / "yolo11n.pt")
    tracker = BusTracker()
    engine = CrossingEventEngine(
        VirtualLineConfig(.20, .40, .60, .40, .40, .75, .025),
        source_type="RECORDED_VIDEO",
        session_id="demo",
        recording_start=datetime(2026, 12, 18, 9),
        is_demo=True,
    )
    cap = cv2.VideoCapture(str(backend / "demo" / "sistec-campus.mp4"))
    snapshots = test_env["data_dir"] / "snapshots"
    rows = []
    try:
        assert cap.isOpened()
        fps = cap.get(cv2.CAP_PROP_FPS)
        index = 0
        while cap.grab():
            if index % 2 == 0:
                ok, frame = cap.retrieve()
                assert ok
                frame = cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA)
                tracks = tracker.update(detector.detect(frame), frame)
                rows += engine.process_frame_tracks(
                    640, 360, tracks, index / fps, frame_bgr=frame, snapshots_dir=snapshots
                )
            index += 1
    finally:
        cap.release()
    assert [row.event_type for row in rows] == ["ENTRY", "ENTRY", "EXIT", "ENTRY"]
    assert all((snapshots / row.snapshot_path).is_file() for row in rows)
