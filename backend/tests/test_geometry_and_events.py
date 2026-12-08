from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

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
        assert ev_entry[0].event_time == "10:09 PM"
        assert eng_entry.last_event_text == "Last: Bus Entered at 10:09 PM"

        # INSIDE -> OUTSIDE = EXIT
        eng_exit = CrossingEventEngine(line, now_fn=_fixed_now)
        ev_exit = []
        for idx, yn in enumerate([0.80, 0.70, 0.56, 0.44, 0.32]):
            y2 = yn * 500
            obj = TrackedObject(track_id=2, x1=300, y1=y2 - 120, x2=500, y2=y2, conf=0.9)
            ev_exit.extend(eng_exit.process_frame_tracks(800, 500, [obj], 50.0 + idx * 0.2, db=db))
        assert len(ev_exit) == 1
        assert ev_exit[0].event_type == "EXIT"
        assert eng_exit.last_event_text == "Last: Bus Exited at 10:09 PM"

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
