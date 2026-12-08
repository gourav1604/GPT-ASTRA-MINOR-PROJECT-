from __future__ import annotations

from fastapi.testclient import TestClient


def test_login_and_auth_enforcement(client: TestClient, admin_headers: dict, user_headers: dict):
    assert client.get("/api/events").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer bad.jwt"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

    r_admin = client.get("/api/auth/me", headers=admin_headers)
    assert r_admin.status_code == 200
    assert r_admin.json()["role"] == "admin"

    r_user = client.get("/api/auth/me", headers=user_headers)
    assert r_user.status_code == 200
    assert r_user.json()["role"] == "user"


def test_role_permissions_admin_vs_user(client: TestClient, admin_headers: dict, user_headers: dict):
    # Standard user can read events and monitor status
    assert client.get("/api/events", headers=user_headers).status_code == 200
    assert client.get("/api/monitor/status", headers=user_headers).status_code == 200

    # Standard user is denied camera config, start/stop detection, upload, and clearing logs
    assert client.get("/api/camera", headers=user_headers).status_code == 403
    assert client.put("/api/camera", headers=user_headers, json={"line_y1": 0.4}).status_code == 403
    assert client.post("/api/camera/start", headers=user_headers).status_code == 403
    assert client.post("/api/camera/stop", headers=user_headers).status_code == 403
    assert client.delete("/api/events", headers=user_headers).status_code == 403

    # Admin can configure camera (with RTSP password masked) and clear logs
    put_resp = client.put(
        "/api/camera",
        headers=admin_headers,
        json={
            "source_type": "RTSP",
            "source_uri": "rtsp://admin:SecretPass99@192.168.1.50:554/stream1",
            "line_x1": 0.15,
            "line_y1": 0.60,
            "line_x2": 0.85,
            "line_y2": 0.60,
            "inside_ref_x": 0.50,
            "inside_ref_y": 0.88,
        },
    )
    assert put_resp.status_code == 200
    cam_data = put_resp.json()
    assert "SecretPass99" not in str(cam_data)
    assert cam_data["masked_source_uri"] == "rtsp://admin:****@192.168.1.50:554/stream1"

    assert client.delete("/api/events", headers=admin_headers).status_code == 200
