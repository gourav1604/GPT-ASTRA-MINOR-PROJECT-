from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.models import BusEvent
from app.services.time_utils import (
    classify_arrival_punctuality,
    format_event_date,
    format_event_time_12h,
)


@pytest.mark.parametrize(
    ("event_type", "hour", "minute", "exp_code", "exp_label", "exp_detail"),
    [
        ("ENTRY", 8, 0, "EARLY", "Early", "45m early"),
        ("ENTRY", 8, 44, "EARLY", "Early", "1m early"),
        ("ENTRY", 8, 45, "ON_TIME", "On Time", "On time"),
        ("ENTRY", 9, 10, "ON_TIME", "On Time", "On time"),
        ("ENTRY", 9, 35, "ON_TIME", "On Time", "On time"),
        ("ENTRY", 9, 36, "LATE", "Late", "+1m late"),
        ("ENTRY", 10, 40, "LATE", "Late", "+1h 5m late"),
        ("EXIT", 9, 50, None, "Exit Log", "—"),
        ("EXIT", 16, 30, None, "Exit Log", "—"),
    ],
)
def test_arrival_punctuality_window_845_to_935(
    event_type: str,
    hour: int,
    minute: int,
    exp_code,
    exp_label: str,
    exp_detail: str,
):
    dt = datetime(2026, 12, 14, hour, minute, tzinfo=ZoneInfo("Asia/Kolkata"))
    code, label, _delta, detail = classify_arrival_punctuality(event_type, dt)
    assert code == exp_code
    assert label == exp_label
    assert detail == exp_detail


def _insert_event(db, tz: ZoneInfo, event_type: str, year: int, month: int, day: int, hour: int, minute: int):
    dt = datetime(year, month, day, hour, minute, tzinfo=tz)
    row = BusEvent(
        event_type=event_type,
        occurred_at=dt,
        event_date=format_event_date(dt),
        event_time=format_event_time_12h(dt),
    )
    db.add(row)
    return row


def test_event_log_punctuality_filters_and_csv_export(
    client: TestClient, test_env, user_headers: dict
):
    tz = ZoneInfo("Asia/Kolkata")
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 8, 20)   # 25m early
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 9, 0)    # on time
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 9, 48)   # +13m late
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 10, 15)  # +40m late
        _insert_event(db, tz, "EXIT", 2026, 12, 14, 16, 10)   # exit log
        db.commit()
    finally:
        db.close()

    # Early filter
    early_rows = client.get("/api/events?punctuality=EARLY", headers=user_headers).json()
    assert len(early_rows) == 1
    assert early_rows[0]["time"] == "8:20 AM"
    assert early_rows[0]["punctuality"] == "EARLY"
    assert early_rows[0]["schedule_detail"] == "25m early"

    # On-time filter
    ontime_rows = client.get("/api/events?punctuality=ON_TIME", headers=user_headers).json()
    assert len(ontime_rows) == 1
    assert ontime_rows[0]["time"] == "9:00 AM"
    assert ontime_rows[0]["punctuality"] == "ON_TIME"

    # Late filter
    late_rows = client.get("/api/events?punctuality=LATE", headers=user_headers).json()
    assert len(late_rows) == 2
    assert {r["time"] for r in late_rows} == {"9:48 AM", "10:15 AM"}
    assert all(r["punctuality"] == "LATE" for r in late_rows)

    # Exit direction filter never marks afternoon exit as Late
    exit_rows = client.get("/api/events?event_type=EXIT", headers=user_headers).json()
    assert len(exit_rows) == 1
    assert exit_rows[0]["punctuality"] is None
    assert exit_rows[0]["punctuality_label"] == "Exit Log"

    # Filtered CSV export respects ?punctuality=LATE
    csv_resp = client.get("/api/events/export?punctuality=LATE", headers=user_headers)
    assert csv_resp.status_code == 200
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "9:48 AM" in csv_text
    assert "10:15 AM" in csv_text
    assert "8:20 AM" not in csv_text
    assert "4:10 PM" not in csv_text


def test_daily_weekly_monthly_schedule_reports_and_repeated_late_flags(
    client: TestClient, test_env, user_headers: dict
):
    tz = ZoneInfo("Asia/Kolkata")
    SessionLocal = test_env["SessionLocal"]
    db = SessionLocal()
    try:
        # Target week: Mon 2026-12-14 .. Sun 2026-12-20
        # Mon 14 Dec: 2 late (9:45 AM, 10:05 AM), 1 on-time (9:00 AM) -> Flagged (repeated late)
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 9, 0)
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 9, 45)
        _insert_event(db, tz, "ENTRY", 2026, 12, 14, 10, 5)

        # Tue 15 Dec: 1 early, 2 on-time, 0 late -> Not flagged
        _insert_event(db, tz, "ENTRY", 2026, 12, 15, 8, 30)
        _insert_event(db, tz, "ENTRY", 2026, 12, 15, 8, 55)
        _insert_event(db, tz, "ENTRY", 2026, 12, 15, 9, 20)

        # Wed 16 Dec: 1 late (9:50 AM), 0 on-time -> Flagged (majority late)
        _insert_event(db, tz, "ENTRY", 2026, 12, 16, 9, 50)

        # Earlier in December (outside Mon 14 - Sun 20 week): Thu 03 Dec
        _insert_event(db, tz, "ENTRY", 2026, 12, 3, 10, 20)
        _insert_event(db, tz, "EXIT", 2026, 12, 3, 16, 0)
        db.commit()
    finally:
        db.close()

    # Daily report for Mon 2026-12-14
    daily = client.get("/api/events/report?period=daily&date=2026-12-14", headers=user_headers)
    assert daily.status_code == 200
    d_json = daily.json()
    assert d_json["total_entries"] == 3
    assert d_json["on_time_count"] == 1
    assert d_json["late_count"] == 2
    assert d_json["flagged_days_count"] == 1
    assert d_json["daily_breakdown"][0]["flagged_late"] is True
    assert len(d_json["daily_breakdown"][0]["late_times"]) == 2

    # Weekly report anchored on Wed 2026-12-16
    weekly = client.get("/api/events/report?period=weekly&date=2026-12-16", headers=user_headers)
    assert weekly.status_code == 200
    w_json = weekly.json()
    assert w_json["period"] == "weekly"
    assert w_json["start_date"] == "2026-12-14"
    assert w_json["end_date"] == "2026-12-20"
    assert w_json["total_entries"] == 7
    assert w_json["early_count"] == 1
    assert w_json["on_time_count"] == 3
    assert w_json["late_count"] == 3
    assert w_json["flagged_days_count"] == 2
    assert w_json["flagged_slots_count"] == 1  # 9:36-10:00 AM slot has 2 arrivals (9:45, 9:50)
    slot_936 = next(s for s in w_json["time_slots"] if s["slot_key"] == "936_1000")
    assert slot_936["arrivals"] == 2
    assert slot_936["flagged_late"] is True

    # Monthly report for Dec 2026 includes 03 Dec entry & exit too
    monthly = client.get("/api/events/report?period=monthly&date=2026-12-16", headers=user_headers)
    assert monthly.status_code == 200
    m_json = monthly.json()
    assert m_json["total_entries"] == 8
    assert m_json["total_exits"] == 1
    assert m_json["late_count"] == 4
    assert m_json["flagged_slots_count"] == 2  # both late slots >= 2 arrivals across month

    # Report CSV download works cleanly
    csv_rep = client.get("/api/events/report/export?period=weekly&date=2026-12-16", headers=user_headers)
    assert csv_rep.status_code == 200
    assert "text/csv" in csv_rep.headers.get("content-type", "")
    rep_text = csv_rep.content.decode("utf-8-sig")
    assert "Bus Entry/Exit Schedule Report" in rep_text
    assert "Daily Schedule Breakdown" in rep_text
    assert "Time Slot Summary" in rep_text
    assert "Repeated late (2 late entries)" in rep_text

    # Unauthenticated blocked
    assert client.get("/api/events/report?period=weekly").status_code == 401
