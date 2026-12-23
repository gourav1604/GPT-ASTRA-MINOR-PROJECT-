"""Guard-room session, QR pairing and legacy database smoke tests."""
import cv2
import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import build_engine, ensure_bus_events_schema
from app.main import handset
from app.models import BusEvent
from app.services import video_processor as cameras


def test_guard_cookie_and_sign_out(client):
    response = client.post("/api/auth/login", json={
        "username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD
    })
    assert response.status_code == 200
    assert "httponly" in response.headers["set-cookie"].lower()
    assert client.get("/api/auth/me").json()["role"] == "admin"
    assert client.post("/api/auth/logout").is_success
    assert client.get("/api/events").status_code == 401


def test_phone_qr_admin_only(client, monkeypatch, admin_headers, user_headers):
    monkeypatch.setattr(cameras.phone_https_server, "is_running", lambda: True)
    monkeypatch.setattr(cameras, "get_lan_ipv4_addresses", lambda: ["192.168.10.8"])
    public = client.get("/api/phone/status", headers=user_headers).json()
    assert not public["pairing_key"] and not public["lan_urls"]
    assert client.get("/api/phone/qr", headers=user_headers).status_code == 403
    private = client.get("/api/phone/status", headers=admin_headers).json()
    link = private["lan_urls"][0]
    assert link.endswith("/phone#key=" + private["pairing_key"])
    response = client.get("/api/phone/qr", headers=admin_headers)
    image = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_GRAYSCALE)
    assert cv2.QRCodeDetector().detectAndDecode(image)[0] == link
    assert client.get("/api/phone/qr?index=1", headers=admin_headers).status_code == 404


def test_lan_service_does_not_serve_register_or_admin(test_env):
    with TestClient(handset) as phone:
        assert phone.get("/phone").is_success
        assert phone.post("/api/phone/frame", content=b"x").status_code == 403
        for path in ("/", "/api/events", "/api/camera", "/api/phone/status", "/docs"):
            assert phone.get(path).status_code == 404


def test_recorded_preview_stream_requires_auth_and_stays_in_its_session(client, user_headers, monkeypatch):
    frames = iter([(True, 2, b"first-jpeg"), (True, 2, b"first-jpeg"), (False, 3, b"last-jpeg")])
    requests = []

    def wait_for_frame(session_id, previous_seq):
        requests.append((session_id, previous_seq))
        return next(frames)

    monkeypatch.setattr(cameras.camera_runner, "wait_for_recorded_frame", wait_for_frame)
    url = "/api/monitor/recorded-stream?session_id=demo-test"
    assert client.get(url).status_code == 401
    result = client.get(url, headers=user_headers)
    assert result.headers["content-type"].startswith("multipart/x-mixed-replace")
    assert result.content.count(b"first-jpeg") == 1
    assert result.content.count(b"last-jpeg") == 1
    assert requests == [("demo-test", -1), ("demo-test", 2), ("demo-test", 2)]


def test_legacy_events_migrate_in_place(tmp_path):
    engine = build_engine(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    try:
        with engine.begin() as conn:
            conn.execute(text("""CREATE TABLE bus_events (
                id INTEGER PRIMARY KEY, event_type TEXT, occurred_at DATETIME,
                event_date TEXT, event_time TEXT, snapshot_path TEXT)"""))
            conn.execute(text("""INSERT INTO bus_events VALUES
                (3,'ENTRY','2026-12-10 03:30:00','10 Dec 2026','9:00 AM','cross_abc.jpg')"""))
        for _ in range(2):
            ensure_bus_events_schema(engine)
        with Session(engine) as db:
            row = db.query(BusEvent).one()
            assert row.id == 3 and row.snapshot_path == "cross_abc.jpg"
            assert not row.is_demo and not row.ignored and row.source_type == "LIVE"
    finally:
        engine.dispose()
