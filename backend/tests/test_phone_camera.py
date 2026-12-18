from __future__ import annotations

import re
import time
from typing import List

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.config import settings
from app.services import phone_ssl, video_processor
from app.services.tracker import DetectionBox
from app.services.video_processor import (
    ERR_PHONE_TIMEOUT,
    LiveWebcamRunner,
    PhoneStreamError,
    YOLO11BusDetector,
    live_runner,
    phone_runner,
)


_TIME_12H_RE = re.compile(r"^(1[0-2]|[1-9]):[0-5]\d:[0-5]\d (AM|PM)$")


class _MockPhoneCapture:
    """In-memory VideoCapture double simulating an IP/DroidCam phone stream."""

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
        time.sleep(0.02)
        if not self._frames:
            return False, None
        pos = min(self._idx, len(self._frames) - 1)
        self._idx += 1
        return True, self._frames[pos].copy()

    def release(self) -> None:
        self.released = True


def _make_bus_box(y_norm: float, width: int = 640, height: int = 360) -> DetectionBox:
    y2 = y_norm * height
    y1 = max(2.0, y2 - 0.28 * height)
    return DetectionBox(
        x1=width * 0.35,
        y1=y1,
        x2=width * 0.65,
        y2=y2,
        conf=0.90,
        cls_id=5,
    )


def _encode_dummy_jpeg(width: int = 1280, height: int = 720) -> bytes:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
    assert ok
    return buf.tobytes()


def test_phone_browser_entry_exit_and_stop(
    client: TestClient,
    test_env,
    admin_headers: dict,
    user_headers: dict,
    monkeypatch,
):
    cfg_resp = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "PHONE_CAMERA",
            "phone_mode": "BROWSER",
            "phone_line_x1": 0.10,
            "phone_line_y1": 0.55,
            "phone_line_x2": 0.90,
            "phone_line_y2": 0.55,
            "phone_inside_ref_x": 0.50,
            "phone_inside_ref_y": 0.85,
            "phone_hysteresis_margin": 0.025,
        },
    )
    assert cfg_resp.status_code == 200, cfg_resp.text
    pairing_key = cfg_resp.json()["phone_key"]
    assert pairing_key

    # Standalone mobile streamer page is accessible without JWT auth
    page_resp = client.get(f"/phone?key={pairing_key}")
    assert page_resp.status_code == 200
    assert "getUserMedia" in page_resp.text
    assert "/api/phone/frame" in page_resp.text

    monkeypatch.setattr(settings, "LIVE_MAX_WIDTH", 640)
    monkeypatch.setattr(settings, "LIVE_TARGET_FPS", 30)

    observed_widths: List[int] = []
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

    jpeg_payload = _encode_dummy_jpeg(1280, 720)

    try:
        start_resp = client.post(
            "/api/phone/start",
            headers=admin_headers,
            json={"phone_mode": "BROWSER"},
        )
        assert start_resp.status_code == 200, start_resp.text
        assert start_resp.json()["running"] is True
        assert start_resp.json()["phone_mode"] == "BROWSER"

        for _ in range(len(y_sequence)):
            up_resp = client.post(
                f"/api/phone/frame?key={pairing_key}",
                content=jpeg_payload,
                headers={"Content-Type": "image/jpeg"},
            )
            assert up_resp.status_code == 200, up_resp.text
            assert up_resp.json()["ok"] is True
            time.sleep(0.045)

        deadline = time.monotonic() + 5.0
        rows = []
        while time.monotonic() < deadline:
            rows = client.get("/api/events", headers=user_headers).json()
            if len(rows) >= 2:
                break
            time.sleep(0.05)

        assert len(rows) == 2
        assert {r["event_type"] for r in rows} == {"ENTRY", "EXIT"}
        for r in rows:
            assert _TIME_12H_RE.match(r["time"]), f"Invalid 12-hour time: {r['time']}"
            assert r["has_snapshot"] is True
            snap = client.get(r["snapshot_url"], headers=user_headers)
            assert snap.status_code == 200
            assert snap.headers.get("content-type") == "image/jpeg"

        assert observed_widths and all(w <= 640 for w in observed_widths)

        st_admin = client.get("/api/phone/status", headers=admin_headers).json()
        assert st_admin["connected"] is True
        assert st_admin["pairing_key"] == pairing_key
        assert st_admin["last_event_text"].startswith("Last: Bus ")
    finally:
        stop_resp = client.post("/api/phone/stop", headers=admin_headers)
        assert stop_resp.status_code == 200
        assert stop_resp.json()["running"] is False


def test_phone_pairing_key_validation_and_rotation(
    client: TestClient,
    admin_headers: dict,
):
    cfg = client.get("/api/camera", headers=admin_headers).json()
    old_key = cfg["phone_key"]
    jpeg_payload = _encode_dummy_jpeg(320, 240)

    bad_resp = client.post(
        "/api/phone/frame?key=wrong-key",
        content=jpeg_payload,
        headers={"Content-Type": "image/jpeg"},
    )
    assert bad_resp.status_code == 403

    missing_resp = client.post(
        "/api/phone/frame",
        content=jpeg_payload,
        headers={"Content-Type": "image/jpeg"},
    )
    assert missing_resp.status_code == 403

    ok_resp = client.post(
        f"/api/phone/frame?key={old_key}",
        content=jpeg_payload,
        headers={"Content-Type": "image/jpeg"},
    )
    assert ok_resp.status_code == 200

    rot_resp = client.post("/api/phone/rotate-key", headers=admin_headers)
    assert rot_resp.status_code == 200
    new_key = rot_resp.json()["pairing_key"]
    assert new_key and new_key != old_key

    stale_resp = client.post(
        f"/api/phone/frame?key={old_key}",
        content=jpeg_payload,
        headers={"Content-Type": "image/jpeg"},
    )
    assert stale_resp.status_code == 403


def test_phone_browser_no_frames_timeout(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
    monkeypatch,
):
    cfg = client.get("/api/camera", headers=admin_headers).json()
    pairing_key = cfg["phone_key"]

    def _fake_init(self, weights_path, conf_threshold: float = 0.35):
        self.weights_path = weights_path
        self.conf_threshold = conf_threshold

    monkeypatch.setattr(YOLO11BusDetector, "__init__", _fake_init)
    monkeypatch.setattr(YOLO11BusDetector, "detect", lambda self, _f: [])
    monkeypatch.setattr(phone_runner, "_no_frame_timeout_sec", 0.35)

    try:
        start_resp = client.post(
            "/api/phone/start",
            headers=admin_headers,
            json={"phone_mode": "BROWSER"},
        )
        assert start_resp.status_code == 200

        # Send one initial frame, then go silent so timeout trips cleanly
        up_resp = client.post(
            f"/api/phone/frame?key={pairing_key}",
            content=_encode_dummy_jpeg(320, 240),
            headers={"Content-Type": "image/jpeg"},
        )
        assert up_resp.status_code == 200

        deadline = time.monotonic() + 3.0
        status_data = {}
        while time.monotonic() < deadline:
            status_data = client.get("/api/phone/status", headers=user_headers).json()
            if status_data.get("status") == "RECONNECTING":
                break
            time.sleep(0.05)
        assert status_data["running"] is True
        assert status_data["status"] == "RECONNECTING"
        assert status_data["error_message"] == ERR_PHONE_TIMEOUT
        assert client.post("/api/phone/frame", content=_encode_dummy_jpeg(), headers={"X-Phone-Key":pairing_key}).is_success
        for _ in range(30):
            status_data = client.get("/api/phone/status", headers=user_headers).json()
            if status_data["status"] == "RUNNING":
                break
            time.sleep(.02)
        assert status_data["status"] == "RUNNING"
        assert status_data["error_message"] is None
    finally:
        client.post("/api/phone/stop", headers=admin_headers)


def test_phone_stream_url_masking_open_error_and_release(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
    monkeypatch,
):
    # Invalid scheme rejected
    bad_scheme = client.put(
        "/api/camera",
        headers=admin_headers,
        json={"source_type": "PHONE_CAMERA", "phone_mode": "STREAM_URL", "phone_stream_url": "ftp://192.168.1.25/cam"},
    )
    assert bad_scheme.status_code == 422

    # Valid IP Webcam / RTSP URL saves masked (no secret leaked)
    save_ok = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "PHONE_CAMERA",
            "phone_mode": "STREAM_URL",
            "phone_stream_url": "http://camuser:SuperSecret99@192.168.1.45:8080/video",
        },
    )
    assert save_ok.status_code == 200
    assert save_ok.json()["masked_phone_stream_url"] == "http://camuser:****@192.168.1.45:8080/video"
    assert "SuperSecret99" not in save_ok.text

    # Unreachable open failure returns clean 400 error message
    monkeypatch.setattr(
        video_processor,
        "_open_phone_stream_capture",
        lambda _url: (_ for _ in ()).throw(PhoneStreamError(video_processor.ERR_PHONE_STREAM_UNREACHABLE)),
    )
    fail_resp = client.post(
        "/api/phone/start",
        headers=admin_headers,
        json={"phone_mode": "STREAM_URL"},
    )
    assert fail_resp.status_code == 400
    assert "SuperSecret99" not in fail_resp.text
    assert video_processor.ERR_PHONE_STREAM_UNREACHABLE in fail_resp.json()["detail"]

    # Mocked VideoCapture returns no frames -> triggers 5s timeout (mocked 0.3s) and releases capture
    mock_cap = _MockPhoneCapture(frames=[], opened=True, read_ok=False)
    monkeypatch.setattr(video_processor, "_open_phone_stream_capture", lambda _url: mock_cap)
    monkeypatch.setattr(YOLO11BusDetector, "__init__", lambda self, weights_path=None, conf_threshold=0.35: None)
    monkeypatch.setattr(YOLO11BusDetector, "detect", lambda self, _f: [])
    monkeypatch.setattr(phone_runner, "_no_frame_timeout_sec", 0.3)

    try:
        ok_start = client.post(
            "/api/phone/start",
            headers=admin_headers,
            json={"phone_mode": "STREAM_URL"},
        )
        assert ok_start.status_code == 200

        deadline = time.monotonic() + 3.0
        st = {}
        while time.monotonic() < deadline:
            st = client.get("/api/phone/status", headers=user_headers).json()
            if st.get("status") == "ERROR":
                break
            time.sleep(0.05)

        assert st["running"] is False
        assert st["status"] == "ERROR"
        assert st["error_message"] == ERR_PHONE_TIMEOUT
        assert mock_cap.released is True
    finally:
        client.post("/api/phone/stop", headers=admin_headers)


def test_phone_separate_line_rbac_and_single_active_source(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
    monkeypatch,
):
    # Separate phone_line_* does not alter video/RTSP or webcam line coordinates
    client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "RECORDED_VIDEO",
            "line_x1": 0.12,
            "line_y1": 0.42,
            "line_x2": 0.88,
            "line_y2": 0.42,
            "webcam_line_x1": 0.20,
            "webcam_line_y1": 0.60,
            "webcam_line_x2": 0.80,
            "webcam_line_y2": 0.60,
        },
    )
    updated = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "PHONE_CAMERA",
            "phone_line_x1": 0.15,
            "phone_line_y1": 0.72,
            "phone_line_x2": 0.85,
            "phone_line_y2": 0.72,
        },
    ).json()
    assert updated["line_y1"] == 0.42
    assert updated["webcam_line_y1"] == 0.60
    assert updated["phone_line_y1"] == 0.72

    # RBAC: normal user blocked from admin phone endpoints and setup preview, allowed /status
    assert client.post("/api/phone/start", headers=user_headers).status_code == 403
    assert client.post("/api/phone/stop", headers=user_headers).status_code == 403
    assert client.post("/api/phone/rotate-key", headers=user_headers).status_code == 403
    assert client.post("/api/phone/test-url", headers=user_headers, json={"stream_url": "http://10.0.0.5:8080/video"}).status_code == 403
    assert client.get("/api/phone/stream?preview=true", headers=user_headers).status_code == 403

    user_status = client.get("/api/phone/status", headers=user_headers)
    assert user_status.status_code == 200
    assert user_status.json()["pairing_key"] == ""
    assert user_status.json()["lan_urls"] == []

    # 3-way conflict check: while phone_runner is running, live webcam cannot start (409)
    monkeypatch.setattr(YOLO11BusDetector, "__init__", lambda self, weights_path=None, conf_threshold=0.35: None)
    monkeypatch.setattr(YOLO11BusDetector, "detect", lambda self, _f: [])

    try:
        assert client.post("/api/phone/start", headers=admin_headers, json={"phone_mode": "BROWSER"}).status_code == 200
        assert client.post("/api/live/start", headers=admin_headers, json={"source": "webcam"}).status_code == 409
    finally:
        client.post("/api/phone/stop", headers=admin_headers)

    # Reverse conflict check: while live_runner is running, phone cannot start (409)
    monkeypatch.setattr(LiveWebcamRunner, "is_running", lambda self: True)
    assert client.post("/api/phone/start", headers=admin_headers, json={"phone_mode": "BROWSER"}).status_code == 409


def test_phone_ssl_certificate_generation(tmp_path, monkeypatch):
    certs_dir = tmp_path / "certs"
    result = phone_ssl.ensure_local_https_cert(certs_dir, lan_ips=["192.168.1.50"])
    if phone_ssl._find_openssl_bin():
        assert result is not None
        cert_path, key_path = result
        assert cert_path.is_file()
        assert key_path.is_file()
        assert "IP:192.168.1.50" in (certs_dir / "phone_san.txt").read_text(encoding="utf-8")

    # Graceful None return if openssl missing and no existing cert
    monkeypatch.setattr(phone_ssl, "_find_openssl_bin", lambda: None)
    assert phone_ssl.ensure_local_https_cert(tmp_path / "no_ssl", lan_ips=[]) is None
