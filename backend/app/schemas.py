from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserOut(BaseModel):
    username: str
    role: Literal["admin", "user"]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class BusEventOut(BaseModel):
    source_type: str = "LIVE"
    session_id: Optional[str] = None
    is_demo: bool = False
    ignored: bool = False
    corrected_by: Optional[str] = None
    note: Optional[str] = None
    id: int
    event_type: Literal["ENTRY", "EXIT"]
    label: Literal["Entered", "Exited"]
    date: str
    time: str
    punctuality: Optional[Literal["EARLY", "ON_TIME", "LATE"]] = None
    punctuality_label: str = "Exit Log"
    schedule_delta_minutes: Optional[int] = None
    schedule_detail: str = "—"
    has_snapshot: bool = False
    snapshot_url: Optional[str] = None


class EventSummaryOut(BaseModel):
    date_iso: str = ""
    activity: list[dict] = Field(default_factory=list)
    date: str
    entries_today: int
    exits_today: int
    total_today: int
    inside_now: int
    early_today: int = 0
    on_time_today: int = 0
    late_today: int = 0
    schedule_window: str = "8:45 AM – 9:35 AM"


class DailyScheduleRow(BaseModel):
    date_iso: str
    date_label: str
    day_name: str
    entries: int
    exits: int
    early_count: int
    on_time_count: int
    late_count: int
    flagged_late: bool = False
    flag_reason: Optional[str] = None
    late_times: List[str] = []


class TimeSlotRow(BaseModel):
    slot_key: str
    slot_label: str
    category: Literal["EARLY", "ON_TIME", "LATE"]
    arrivals: int
    share_pct: float
    flagged_late: bool = False
    flag_reason: Optional[str] = None


class ScheduleReportOut(BaseModel):
    period: Literal["daily", "weekly", "monthly", "custom"]
    period_label: str
    start_date: str
    end_date: str
    schedule_window: str
    total_entries: int
    total_exits: int
    early_count: int
    on_time_count: int
    late_count: int
    on_time_rate_pct: float
    flagged_days_count: int
    flagged_slots_count: int
    daily_breakdown: List[DailyScheduleRow] = []
    time_slots: List[TimeSlotRow] = []


class CameraConfigOut(BaseModel):
    demo_available: bool = False
    masked_video_uri: Optional[str] = None
    masked_rtsp_uri: Optional[str] = None
    recording_start: Optional[str] = None
    source_type: Literal["RECORDED_VIDEO", "RTSP", "WEBCAM", "PHONE_CAMERA"]
    masked_source_uri: Optional[str] = None
    has_source_configured: bool = False
    line_x1: float
    line_y1: float
    line_x2: float
    line_y2: float
    inside_ref_x: float
    inside_ref_y: float
    hysteresis_margin: float
    camera_index: int = 0
    webcam_line_x1: float = 0.10
    webcam_line_y1: float = 0.55
    webcam_line_x2: float = 0.90
    webcam_line_y2: float = 0.55
    webcam_inside_ref_x: float = 0.50
    webcam_inside_ref_y: float = 0.85
    webcam_hysteresis_margin: float = 0.025
    phone_mode: Literal["BROWSER", "STREAM_URL"] = "BROWSER"
    masked_phone_stream_url: Optional[str] = None
    phone_key: str = ""
    phone_line_x1: float = 0.10
    phone_line_y1: float = 0.55
    phone_line_x2: float = 0.90
    phone_line_y2: float = 0.55
    phone_inside_ref_x: float = 0.50
    phone_inside_ref_y: float = 0.85
    phone_hysteresis_margin: float = 0.025


class CameraConfigUpdate(BaseModel):
    recording_start: Optional[str] = None
    source_type: Optional[Literal["RECORDED_VIDEO", "RTSP", "WEBCAM", "PHONE_CAMERA"]] = None
    source_uri: Optional[str] = None
    line_x1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    line_y1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    line_x2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    line_y2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    inside_ref_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    inside_ref_y: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    hysteresis_margin: Optional[float] = Field(default=None, ge=0.002, le=0.25)
    camera_index: Optional[int] = Field(default=None, ge=0, le=3)
    webcam_line_x1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_line_y1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_line_x2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_line_y2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_inside_ref_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_inside_ref_y: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    webcam_hysteresis_margin: Optional[float] = Field(default=None, ge=0.002, le=0.25)
    phone_mode: Optional[Literal["BROWSER", "STREAM_URL"]] = None
    phone_stream_url: Optional[str] = None
    phone_line_x1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_line_y1: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_line_x2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_line_y2: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_inside_ref_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_inside_ref_y: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    phone_hysteresis_margin: Optional[float] = Field(default=None, ge=0.002, le=0.25)


class RtspTestRequest(BaseModel):
    rtsp_url: Optional[str] = None


class RtspTestResponse(BaseModel):
    reachable: bool
    masked_url: Optional[str] = None
    message: str


class TrackBoxOut(BaseModel):
    track_id: int
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float


class MonitorStatusOut(BaseModel):
    demo_available: bool = False
    session_id: Optional[str] = None
    source_fps: float = 0.0
    duration_sec: float = 0.0
    is_demo: bool = False
    recording_start: Optional[str] = None
    running: bool
    status: str
    source_type: str
    source_label: Optional[str] = None
    has_frame: bool = False
    frame_seq: int = 0
    processed_frames: int = 0
    total_frames: int = 0
    progress_pct: float = 0.0
    fps: float = 0.0
    suppressed_duplicates: int = 0
    event_seq: int = 0
    last_event_type: Optional[Literal["ENTRY", "EXIT"]] = None
    line_x1: float
    line_y1: float
    line_x2: float
    line_y2: float
    inside_ref_x: float
    inside_ref_y: float
    active_tracks: List[TrackBoxOut] = []
    last_event_text: Optional[str] = None
    error_message: Optional[str] = None


class LiveStartRequest(BaseModel):
    source: Literal["webcam"] = "webcam"
    camera_index: Optional[int] = Field(default=None, ge=0, le=3)


class LiveStatusOut(BaseModel):
    session_id: Optional[str] = None
    running: bool
    status: str
    source: Literal["webcam"] = "webcam"
    camera_index: int = 0
    fps: float = 0.0
    processed_frames: int = 0
    frame_seq: int = 0
    suppressed_duplicates: int = 0
    event_seq: int = 0
    last_event_type: Optional[Literal["ENTRY", "EXIT"]] = None
    line_x1: float
    line_y1: float
    line_x2: float
    line_y2: float
    inside_ref_x: float
    inside_ref_y: float
    active_tracks: List[TrackBoxOut] = []
    last_event_text: Optional[str] = None
    error_message: Optional[str] = None


class PhoneStartRequest(BaseModel):
    phone_mode: Optional[Literal["BROWSER", "STREAM_URL"]] = None
    stream_url: Optional[str] = None


class PhoneTestUrlRequest(BaseModel):
    stream_url: Optional[str] = None


class PhoneStatusOut(BaseModel):
    session_id: Optional[str] = None
    running: bool
    status: str
    phone_mode: Literal["BROWSER", "STREAM_URL"] = "BROWSER"
    masked_stream_url: Optional[str] = None
    connected: bool = False
    https_ready: bool = False
    lan_urls: List[str] = []
    usb_url: str = ""
    pairing_key: str = ""
    fps: float = 0.0
    processed_frames: int = 0
    frame_seq: int = 0
    suppressed_duplicates: int = 0
    event_seq: int = 0
    last_event_type: Optional[Literal["ENTRY", "EXIT"]] = None
    line_x1: float
    line_y1: float
    line_x2: float
    line_y2: float
    inside_ref_x: float
    inside_ref_y: float
    active_tracks: List[TrackBoxOut] = []
    last_event_text: Optional[str] = None
    error_message: Optional[str] = None
