import json
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import cv2
import numpy as np
import pytest

from app.config import settings
from app.models import BusEvent, EventRevision


def _save_event(test_env, name, *, demo=False):
    with test_env["SessionLocal"]() as db:
        row = BusEvent(
            event_type="ENTRY", occurred_at=datetime(2026, 12, 14, 3, 31, 22, tzinfo=timezone.utc),
            event_date="14 Dec 2026", event_time="9:01:22 AM", session_id="session-1",
            source_type="RECORDED_VIDEO" if demo else "WEBCAM", is_demo=demo, snapshot_path=name,
        )
        db.add(row)
        db.commit()
        if name:
            pixels = np.full((20, 30, 3), row.id * 20, np.uint8)
            (settings.snapshots_path / name).write_bytes(cv2.imencode(".jpg", pixels)[1].tobytes())
        return row.id


def _post(client, headers, payload):
    upload = {"file": ("register.zip", payload, "application/zip")}
    return client.post("/api/events/restore", files=upload, headers=headers)


def _rewrite(payload, update):
    with ZipFile(BytesIO(payload)) as archive:
        members = {key: archive.read(key) for key in archive.namelist()}
    update(members)
    result = BytesIO()
    with ZipFile(result, "w", compression=ZIP_DEFLATED) as archive:
        for key, value in members.items():
            archive.writestr(key, value)
    return result.getvalue()


def test_backup_access_control(client, admin_headers, user_headers):
    assert client.get("/api/events/backup").status_code == 401
    assert client.get("/api/events/backup", headers=user_headers).status_code == 403
    assert _post(client, user_headers, b"garbage").status_code == 403
    assert _post(client, admin_headers, b"garbage").status_code == 400
    empty = client.get("/api/events/backup", headers=admin_headers)
    assert empty.headers["content-type"] == "application/zip"
    assert _post(client, admin_headers, empty.content).json() == {"restored": 0, "skipped": 0}


def test_backup_restores_history_and_bytes_without_overwriting_current_rows(client, test_env, admin_headers):
    first = _save_event(test_env, "first.jpg", demo=True)
    _save_event(test_env, "second.jpg", demo=True)  # same frame, a different bus
    live = _save_event(test_env, None)
    proof = (settings.snapshots_path / "first.jpg").read_bytes()
    correction = {"event_type": "EXIT", "ignored": True, "note": "Duplicate detection"}
    assert client.patch(f"/api/events/{first}", headers=admin_headers, json=correction).status_code == 200
    original = client.get(f"/api/events/{first}/history", headers=admin_headers).json()
    backup = client.get("/api/events/backup", headers=admin_headers)
    assert backup.status_code == 200
    with ZipFile(BytesIO(backup.content)) as archive:
        assert sorted(archive.namelist()) == ["events.json", "snapshots/1.jpg", "snapshots/2.jpg"]
        assert archive.read("snapshots/1.jpg") == proof
    assert client.delete("/api/events?source=demo", headers=admin_headers).json() == {"deleted": 2}
    correction = {"event_type": "EXIT", "ignored": False, "note": "Newer local correction"}
    assert client.patch(f"/api/events/{live}", headers=admin_headers, json=correction).status_code == 200
    assert _post(client, admin_headers, backup.content).json() == {"restored": 2, "skipped": 1}
    assert _post(client, admin_headers, backup.content).json() == {"restored": 0, "skipped": 3}
    def legacy_format(members):
        manifest = json.loads(members["events.json"])
        assert manifest["format"] == "gatescribe-register-v1"
        manifest["format"] = "astra-register-v1"
        members["events.json"] = json.dumps(manifest).encode()

    legacy = _rewrite(backup.content, legacy_format)
    assert _post(client, admin_headers, legacy).json() == {"restored": 0, "skipped": 3}
    with test_env["SessionLocal"]() as db:
        assert db.query(BusEvent).count() == 3 and db.query(EventRevision).count() == 2
        assert db.get(BusEvent, live).note == "Newer local correction"
        restored = db.query(BusEvent).filter_by(ignored=True).one()
        assert (restored.event_type, restored.is_demo) == ("EXIT", True)
        assert restored.snapshot_path != "first.jpg"
        assert (settings.snapshots_path / restored.snapshot_path).read_bytes() == proof
        assert client.get(f"/api/events/{restored.id}/history", headers=admin_headers).json() == original
    assert len(list(settings.snapshots_path.iterdir())) == 2


@pytest.mark.parametrize("problem", ["traversal", "missing", "payload", "oversize", "bad_record"])
def test_reject_unsafe_or_corrupt_archives_atomically(client, test_env, admin_headers, problem):
    _save_event(test_env, "first.jpg")
    _save_event(test_env, "second.jpg")
    backup = client.get("/api/events/backup", headers=admin_headers)
    assert client.delete("/api/events?source=live", headers=admin_headers).json() == {"deleted": 2}

    def corrupt(members):
        if problem == "traversal":
            members["../outside.jpg"] = members["snapshots/1.jpg"]
        elif problem == "missing":
            del members["snapshots/2.jpg"]
        elif problem == "payload":
            members["snapshots/2.jpg"] = b"not a JPEG"
        elif problem == "oversize":
            members["snapshots/2.jpg"] = b"x" * (5 * 1024 * 1024 + 1)
        else:
            manifest = json.loads(members["events.json"])
            manifest["events"][0]["event_type"] = "OTHER"
            members["events.json"] = json.dumps(manifest).encode()

    response = _post(client, admin_headers, _rewrite(backup.content, corrupt))
    assert response.status_code == (413 if problem == "oversize" else 400)
    assert not (settings.data_path / "outside.jpg").exists()
    assert not list(settings.snapshots_path.iterdir())
    with test_env["SessionLocal"]() as db:
        assert db.query(BusEvent).count() == db.query(EventRevision).count() == 0
