from datetime import datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from app.config import settings
from app.models import BusEvent
from app.services.time_utils import format_event_date, format_event_time_12h


_DAY = datetime(2026, 12, 14, 9, 0, 12, tzinfo=ZoneInfo("Asia/Kolkata"))


def _event(test_env, when=_DAY, direction="ENTRY", *, demo=False, snapshot=None):
    with test_env["SessionLocal"]() as db:
        row = BusEvent(
            event_type=direction,
            occurred_at=when.astimezone(timezone.utc),
            event_date=format_event_date(when),
            event_time=format_event_time_12h(when, seconds=True),
            snapshot_path=snapshot,
            source_type="RECORDED_VIDEO" if demo else "PHONE_CAMERA",
            session_id="demo-1" if demo else "live-1",
            is_demo=demo,
        )
        db.add(row)
        db.commit()
        return row.id


def test_demo_reset_preserves_live_rows_and_snapshots(client, test_env, admin_headers, user_headers):
    live = _event(test_env, snapshot="live.jpg")
    demo = _event(test_env, demo=True, snapshot="demo.jpg")
    for name in ("live.jpg", "demo.jpg"):
        (settings.snapshots_path / name).write_bytes(b"test")
    for source, expected in [("live", live), ("demo", demo)]:
        response = client.get(f"/api/events?source={source}", headers=user_headers)
        assert [row["id"] for row in response.json()] == [expected]
        assert response.headers["X-Total-Count"] == "1"
    assert client.get("/api/events?source=live&session_id=demo-1", headers=user_headers).json() == []
    assert client.delete("/api/events?source=demo", headers=user_headers).status_code == 403
    assert client.delete("/api/events?source=demo", headers=admin_headers).json() == {"deleted": 1}
    assert [row["id"] for row in client.get("/api/events", headers=user_headers).json()] == [live]
    assert (settings.snapshots_path / "live.jpg").exists()
    assert not (settings.snapshots_path / "demo.jpg").exists()


def test_correction_audit_permissions_and_exclusion(client, test_env, admin_headers, user_headers):
    event = _event(test_env, snapshot="proof.jpg")
    (settings.snapshots_path / "proof.jpg").write_bytes(b"test")
    url = f"/api/events/{event}"
    correction = {"event_type": "EXIT", "ignored": True, "note": "Duplicate crossing"}
    assert client.patch(url, json=correction, headers=user_headers).status_code == 403
    assert client.patch(url, json={**correction, "note": "  "}, headers=admin_headers).status_code == 422
    updated = client.patch(url, json=correction, headers=admin_headers).json()
    assert updated["ignored"] and updated["corrected_by"] == settings.ADMIN_USERNAME
    assert client.get("/api/events", headers=user_headers).json() == []
    assert client.get("/api/events?include_ignored=true", headers=user_headers).status_code == 403
    assert client.get(f"{url}/history", headers=user_headers).status_code == 403
    assert client.get(f"{url}/snapshot", headers=user_headers).status_code == 404
    assert client.get(f"{url}/snapshot", headers=admin_headers).status_code == 200
    restored = {"event_type": "EXIT", "ignored": False, "note": "Confirmed on camera"}
    assert client.patch(url, json=restored, headers=admin_headers).status_code == 200
    latest, first = client.get(f"{url}/history", headers=admin_headers).json()
    assert first["previous_type"] == "ENTRY" and first["event_type"] == "EXIT"
    assert first["changed_by"] == settings.ADMIN_USERNAME and first["note"] == correction["note"]
    assert latest["previous_ignored"] and not latest["ignored"]
    assert client.get("/api/events", headers=user_headers).json()[0]["event_type"] == "EXIT"


def test_inside_balance_carries_over_midnight_by_source(client, test_env, user_headers, monkeypatch):
    monkeypatch.setattr("app.routers.events.now_in_configured_tz", lambda: _DAY)
    _event(test_env, _DAY - timedelta(days=1))
    _event(test_env, _DAY - timedelta(hours=10))
    _event(test_env, _DAY, "EXIT")
    _event(test_env, _DAY, demo=True)
    summary = client.get("/api/events/summary?source=live", headers=user_headers).json()
    assert summary["inside_now"] == 1
    assert summary["entries_today"] == 0 and summary["exits_today"] == 1
    assert sum(bucket["exits"] for bucket in summary["activity"]) == 1


def test_custom_report_window_and_excel_export(client, test_env, user_headers):
    _event(test_env, _DAY.replace(hour=0, minute=0, second=0))
    _event(test_env, _DAY.replace(hour=8, minute=10))
    _event(test_env, _DAY.replace(hour=10))
    _event(test_env, _DAY.replace(day=15, hour=23, minute=59, second=59), "EXIT")
    _event(test_env, _DAY.replace(day=16))
    _event(test_env, _DAY, demo=True)
    params = {"period": "custom", "from_date": "2026-12-14", "to_date": "2026-12-15", "source": "live"}
    report = client.get("/api/events/report", params=params, headers=user_headers).json()
    assert report["total_entries"] == 3 and report["total_exits"] == 1
    assert report["early_count"] == 2 and report["late_count"] == 1
    assert report["flagged_days_count"] == 0  # 1 late among 3 is not a majority
    response = client.get("/api/events/report/export", params={**params, "format": "xlsx"}, headers=user_headers)
    assert ".xlsx" in response.headers["Content-Disposition"]
    book = load_workbook(BytesIO(response.content), read_only=True)
    cells = [cell for row in book.active.values for cell in row]
    book.close()
    assert cells.count("Entered") == 3 and cells.count("Exited") == 1
    assert "11:59:59 PM" in cells and "16 Dec 2026" not in cells
    for invalid in ({"period": "custom"}, {**params, "to_date": "2026-12-13"}):
        assert client.get("/api/events/report", params=invalid, headers=user_headers).status_code == 422


def test_preferences_apply_to_filter_and_report(client, test_env, admin_headers, user_headers):
    _event(test_env)
    window = {"entry_start": "09:15", "entry_end": "10:00", "retention_days": 0}
    assert client.get("/api/events?punctuality=ON_TIME", headers=user_headers).json()
    assert client.put("/api/settings", json=window, headers=user_headers).status_code == 403
    invalid = {**window, "entry_end": "08:00"}
    assert client.put("/api/settings", json=invalid, headers=admin_headers).status_code == 422
    assert client.put("/api/settings", json=window, headers=admin_headers).status_code == 200
    assert client.get("/api/settings", headers=user_headers).json()["entry_start"] == "09:15"
    assert client.get("/api/events?punctuality=ON_TIME", headers=user_headers).json() == []
    item, = client.get("/api/events?punctuality=EARLY", headers=user_headers).json()
    assert item["schedule_delta_minutes"] == 15
    report = client.get("/api/events/report?period=daily&date=2026-12-14", headers=user_headers).json()
    assert report["early_count"] == 1 and report["schedule_window"] == "9:15 AM – 10:00 AM"
