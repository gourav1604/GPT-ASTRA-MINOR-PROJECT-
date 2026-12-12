from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.models import BusEvent
from app.services.time_utils import format_event_date, format_event_time_12h, now_in_configured_tz


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (0, 0, "12:00 AM"),
        (1, 8, "1:08 AM"),
        (11, 59, "11:59 AM"),
        (12, 0, "12:00 PM"),
        (12, 30, "12:30 PM"),
        (22, 9, "10:09 PM"),
    ],
)
def test_12_hour_time_formatting_helper(hour: int, minute: int, expected: str):
    dt = datetime(2026, 12, 8, hour, minute, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert format_event_time_12h(dt) == expected
    assert format_event_date(dt) == "08 Dec 2026"


def test_events_api_listing_date_filter_and_admin_clear(
    client: TestClient, test_env, admin_headers: dict, user_headers: dict
):
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        tz = ZoneInfo("Asia/Kolkata")
        dt1 = datetime(2026, 12, 7, 8, 5, tzinfo=tz)
        dt2 = datetime(2026, 12, 8, 22, 9, tzinfo=tz)
        db.add_all(
            [
                BusEvent(
                    event_type="ENTRY",
                    occurred_at=dt1,
                    event_date=format_event_date(dt1),
                    event_time=format_event_time_12h(dt1),
                ),
                BusEvent(
                    event_type="EXIT",
                    occurred_at=dt2,
                    event_date=format_event_date(dt2),
                    event_time=format_event_time_12h(dt2),
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    # Newest first for both user and admin (no HTTP caching so Refresh always sees live rows)
    res_all = client.get("/api/events", headers=user_headers)
    assert res_all.status_code == 200
    assert res_all.headers.get("cache-control") == "no-store"
    rows = res_all.json()
    assert len(rows) == 2
    assert rows[0]["event_type"] == "EXIT"
    assert rows[0]["label"] == "Exited"
    assert rows[0]["date"] == "08 Dec 2026"
    assert rows[0]["time"] == "10:09 PM"
    assert rows[1]["label"] == "Entered"
    assert rows[1]["time"] == "8:05 AM"

    # Filter by YYYY-MM-DD
    res_filtered = client.get("/api/events?date=2026-12-08", headers=user_headers)
    assert res_filtered.status_code == 200
    assert len(res_filtered.json()) == 1
    assert res_filtered.json()[0]["date"] == "08 Dec 2026"

    # CSV Export (filtered & full) uses 12-hour times and downloads cleanly
    csv_resp = client.get("/api/events/export?date=2026-12-08", headers=user_headers)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers.get("content-type", "")
    assert 'filename="bus_events_2026-12-08.csv"' in csv_resp.headers.get("content-disposition", "")
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "No.,Event,Date,Time,Snapshot" in csv_text
    assert "1,Exited,08 Dec 2026,10:09 PM,None" in csv_text

    # Snapshot missing returns 404 cleanly
    assert client.get(f"/api/events/{rows[0]['id']}/snapshot", headers=user_headers).status_code == 404

    # Summary reflects today's counts accurately
    today_now = now_in_configured_tz()
    db_today = SessionLocal()
    try:
        db_today.add(
            BusEvent(
                event_type="ENTRY",
                occurred_at=today_now,
                event_date=format_event_date(today_now),
                event_time=format_event_time_12h(today_now),
            )
        )
        db_today.commit()
    finally:
        db_today.close()

    sum_resp = client.get("/api/events/summary", headers=user_headers)
    assert sum_resp.status_code == 200
    sdata = sum_resp.json()
    assert sdata["entries_today"] == 1
    assert sdata["exits_today"] == 0
    assert sdata["total_today"] == 1
    assert sdata["inside_now"] == 1

    # User cannot clear logs; admin can
    assert client.delete("/api/events", headers=user_headers).status_code == 403
    del_resp = client.delete("/api/events", headers=admin_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == 3
    assert client.get("/api/events", headers=user_headers).json() == []
