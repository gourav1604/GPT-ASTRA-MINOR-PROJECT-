from __future__ import annotations

import re
import time
from typing import List

import numpy as np
from fastapi.testclient import TestClient

from app.config import settings
from app.services import video_processor
from app.services.tracker import DetectionBox
from app.services.video_processor import (
    ERR_CAMERA_BLOCKED,
    ERR_CAMERA_BUSY,
    ERR_CAMERA_NOT_FOUND,
    ERR_CAMERA_TIMEOUT,
    LiveWebcamRunner,
    YOLO11BusDetector,
    live_runner,
)


_TIME_12H_RE = re.compile(r"^(1[0-2]|[1-9]):[0-5]\d:[0-5]\d (AM|PM)$")


class _MockWebcamCapture:
    """In-memory VideoCapture double returning synthetic numpy frames without any camera or video file."""

    def __init__(self, frames: List[np.ndarray] | None = None, opened: bool = True, read_ok: bool = True) -> None:
        self._frames = frames or []
        self._opened = opened
        self._read_ok = read_ok
        self._idx = 0
        self.released = False

    def isOpened(self) -> bool:
        return self._opened and not self.released

    def read(self):
        if self.released or not self._opened or not self._read_ok:
            return False, None
        time.sleep(0.025)
        if not self._frames:
            return False, None
        pos = min(self._idx, len(self._frames) - 1)
        self._idx += 1
        return True, self._frames[pos].copy()

    def release(self) -> None:
        self.released = True


def _make_bus_box(y_norm: float, width: int = 640, height: int = 360) -> DetectionBox:
    """Build a normalized bus detection box matching bottom_center y_norm."""
    y2 = y_norm * height
    y1 = max(2.0, y2 - 0.28 * height)
    return DetectionBox(
        x1=width * 0.35,
        y1=y1,
        x2=width * 0.65,
        y2=y2,
        conf=0.92,
        cls_id=5,
    )


def test_webcam_entry_exit_and_stop_releases_camera(
    client: TestClient,
    test_env,
    admin_headers: dict,
    user_headers: dict,
    monkeypatch,
):
    # Separate normalized webcam line config
    put_resp = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "WEBCAM",
            "camera_index": 0,
            "webcam_line_x1": 0.10,
            "webcam_line_y1": 0.55,
            "webcam_line_x2": 0.90,
            "webcam_line_y2": 0.55,
            "webcam_inside_ref_x": 0.50,
            "webcam_inside_ref_y": 0.85,
            "webcam_hysteresis_margin": 0.025,
        },
    )
    assert put_resp.status_code == 200

    # 1280x720 synthetic frames should be resized cleanly to LIVE_MAX_WIDTH=640 for inference
    frames = [np.zeros((720, 1280, 3), dtype=np.uint8) for _ in range(16)]
    mock_cap = _MockWebcamCapture(frames=frames, opened=True, read_ok=True)
    observed_widths: List[int] = []

    monkeypatch.setattr(video_processor, "open_webcam_capture", lambda _idx: mock_cap)
    monkeypatch.setattr(settings, "LIVE_MAX_WIDTH", 640)
    monkeypatch.setattr(settings, "LIVE_TARGET_FPS", 25)

    # Sequence drives one bus OUTSIDE -> INSIDE (ENTRY), then INSIDE -> OUTSIDE (EXIT)
    y_sequence = [
        0.22, 0.30, 0.38, 0.46, 0.54, 0.62, 0.72, 0.82,
        0.74, 0.66, 0.58, 0.48, 0.38, 0.28, 0.22,
    ]
    call_idx = {"n": 0}

    def _fake_init(self, weights_path, conf_threshold: float = 0.35):
        self.weights_path = weights_path
        self.conf_threshold = conf_threshold

    def _fake_detect(self, frame_bgr: np.ndarray):
        observed_widths.append(int(frame_bgr.shape[1]))
        pos = min(call_idx["n"], len(y_sequence) - 1)
        call_idx["n"] += 1
        return [_make_bus_box(y_sequence[pos], width=frame_bgr.shape[1], height=frame_bgr.shape[0])]

    monkeypatch.setattr(YOLO11BusDetector, "__init__", _fake_init)
    monkeypatch.setattr(YOLO11BusDetector, "detect", _fake_detect)

    try:
        start_resp = client.post(
            "/api/live/start",
            headers=admin_headers,
            json={"source": "webcam", "camera_index": 0},
        )
        assert start_resp.status_code == 200, start_resp.text
        assert start_resp.json()["running"] is True
        assert start_resp.json()["status"] == "RUNNING"

        deadline = time.monotonic() + 5.0
        rows = []
        while time.monotonic() < deadline:
            rows = client.get("/api/events", headers=user_headers).json()
            if len(rows) >= 2:
                break
            time.sleep(0.05)

        assert len(rows) == 2
        types = {r["event_type"] for r in rows}
        assert types == {"ENTRY", "EXIT"}
        for r in rows:
            assert _TIME_12H_RE.match(r["time"]), f"Expected 12-hour time string, got {r['time']}"
            assert r["has_snapshot"] is True
            assert r["snapshot_url"] == f"/api/events/{r['id']}/snapshot"
            snap_resp = client.get(r["snapshot_url"], headers=user_headers)
            assert snap_resp.status_code == 200
            assert snap_resp.headers.get("content-type") == "image/jpeg"
            assert snap_resp.content[:2] == b"\xff\xd8"

        assert observed_widths and all(w <= 640 for w in observed_widths)

        st_resp = client.get("/api/live/status", headers=user_headers)
        assert st_resp.status_code == 200
        st_data = st_resp.json()
        assert st_data["last_event_text"].startswith("Last: Bus ")
        assert st_data["event_seq"] >= 2
        assert st_data["last_event_type"] in ("ENTRY", "EXIT")
        assert st_data["fps"] > 0.0
        assert "suppressed_duplicates" in st_data

        mon_resp = client.get("/api/monitor/status", headers=user_headers)
        assert mon_resp.status_code == 200
        mon_data = mon_resp.json()
        assert "suppressed_duplicates" in mon_data
        assert "event_seq" in mon_data
        assert "fps" in mon_data

        stop_resp = client.post("/api/live/stop", headers=admin_headers)
        assert stop_resp.status_code == 200
        assert stop_resp.json()["running"] is False
        assert stop_resp.json()["status"] == "STOPPED"
        assert mock_cap.released is True
    finally:
        live_runner.stop()


def test_webcam_permissions_and_stream_access(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
):
    assert client.post("/api/live/start", json={"source": "webcam", "camera_index": 0}).status_code == 401
    assert client.post("/api/live/stop").status_code == 401
    assert client.get("/api/live/status").status_code == 401
    assert client.get("/api/live/stream").status_code == 401

    assert client.post("/api/live/start", headers=user_headers, json={"source": "webcam", "camera_index": 0}).status_code == 403
    assert client.post("/api/live/stop", headers=user_headers).status_code == 403

    user_token = user_headers["Authorization"].split(" ", 1)[1]
    assert client.get(f"/api/live/stream?preview=1&token={user_token}").status_code == 401
    assert client.get("/api/live/stream?preview=1", headers=user_headers).status_code == 403
    assert client.get("/api/live/status", headers=user_headers).status_code == 200


def test_webcam_open_failure_messages_and_timeout(
    client: TestClient,
    test_env,
    admin_headers: dict,
    monkeypatch,
):
    monkeypatch.setattr(YOLO11BusDetector, "__init__", lambda self, weights_path, conf_threshold=0.35: None)

    closed_cap = _MockWebcamCapture(opened=False)
    monkeypatch.setattr(video_processor, "open_webcam_capture", lambda _idx: closed_cap)
    monkeypatch.setattr(video_processor, "_is_windows_camera_privacy_blocked", lambda: False)
    monkeypatch.setattr(video_processor, "_count_windows_video_cameras", lambda: 0)

    r_missing = client.post("/api/live/start", headers=admin_headers, json={"source": "webcam", "camera_index": 0})
    assert r_missing.status_code == 400
    assert r_missing.json()["detail"] == ERR_CAMERA_NOT_FOUND
    assert closed_cap.released is True
    st_err = client.get("/api/live/status", headers=admin_headers).json()
    assert st_err["status"] == "ERROR"
    assert st_err["error_message"] == ERR_CAMERA_NOT_FOUND

    monkeypatch.setattr(video_processor, "_count_windows_video_cameras", lambda: 1)
    r_busy = client.post("/api/live/start", headers=admin_headers, json={"source": "webcam", "camera_index": 0})
    assert r_busy.status_code == 400
    assert r_busy.json()["detail"] == ERR_CAMERA_BUSY

    monkeypatch.setattr(video_processor, "_is_windows_camera_privacy_blocked", lambda: True)
    r_blocked = client.post("/api/live/start", headers=admin_headers, json={"source": "webcam", "camera_index": 0})
    assert r_blocked.status_code == 400
    assert r_blocked.json()["detail"] == ERR_CAMERA_BLOCKED

    # 5-second no-frame watchdog stops cleanly and releases camera (short timeout in unit test)
    stalled_cap = _MockWebcamCapture(opened=True, read_ok=False)
    monkeypatch.setattr(video_processor, "open_webcam_capture", lambda _idx: stalled_cap)
    timeout_runner = LiveWebcamRunner(no_frame_timeout_sec=0.15)
    try:
        timeout_runner.start(camera_index=0, session_factory=test_env["SessionLocal"])
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and timeout_runner.is_running():
            time.sleep(0.03)
        st = timeout_runner.get_status()
        assert st["running"] is False
        assert st["status"] == "ERROR"
        assert st["error_message"] == ERR_CAMERA_TIMEOUT
        assert stalled_cap.released is True
    finally:
        timeout_runner.stop()


def test_webcam_separate_gate_line_and_single_active_source(
    client: TestClient,
    test_env,
    admin_headers: dict,
    monkeypatch,
):
    # Save video/RTSP calibration first
    r1 = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "RTSP",
            "source_uri": "rtsp://admin:pass@192.168.1.50:554/stream1",
            "line_x1": 0.12,
            "line_y1": 0.33,
            "line_x2": 0.88,
            "line_y2": 0.34,
            "inside_ref_x": 0.50,
            "inside_ref_y": 0.20,
        },
    )
    assert r1.status_code == 200

    # Save WEBCAM with separate normalized line -> video/RTSP line must remain untouched
    r2 = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "WEBCAM",
            "camera_index": 2,
            "webcam_line_x1": 0.20,
            "webcam_line_y1": 0.70,
            "webcam_line_x2": 0.80,
            "webcam_line_y2": 0.70,
            "webcam_inside_ref_x": 0.50,
            "webcam_inside_ref_y": 0.90,
        },
    )
    assert r2.status_code == 200
    data = r2.json()
    assert data["source_type"] == "WEBCAM"
    assert data["camera_index"] == 2
    assert data["line_y1"] == 0.33
    assert data["webcam_line_y1"] == 0.70

    # Only one source can run at a time
    frames = [np.zeros((480, 640, 3), dtype=np.uint8)]
    mock_cap = _MockWebcamCapture(frames=frames, opened=True, read_ok=True)
    monkeypatch.setattr(video_processor, "open_webcam_capture", lambda _idx: mock_cap)
    monkeypatch.setattr(YOLO11BusDetector, "__init__", lambda self, weights_path, conf_threshold=0.35: None)
    monkeypatch.setattr(YOLO11BusDetector, "detect", lambda self, _f: [])

    try:
        assert client.post("/api/live/start", headers=admin_headers, json={"source": "webcam", "camera_index": 2}).status_code == 200
        conflict_resp = client.post("/api/camera/start", headers=admin_headers)
        assert conflict_resp.status_code == 409
    finally:
        client.post("/api/live/stop", headers=admin_headers)
        assert mock_cap.released is True
