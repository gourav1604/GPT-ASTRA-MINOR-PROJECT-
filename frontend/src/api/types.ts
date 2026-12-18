export type UserRole = "admin" | "user";

export interface User {
  username: string;
  role: UserRole;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export type PunctualityCode = "EARLY" | "ON_TIME" | "LATE";

export interface BusEventItem {
  id: number;
  event_type: "ENTRY" | "EXIT";
  label: "Entered" | "Exited";
  date: string;
  time: string;
  punctuality: PunctualityCode | null;
  punctuality_label: string;
  schedule_delta_minutes: number | null;
  schedule_detail: string;
  has_snapshot: boolean;
  snapshot_url: string | null;
  source_type: string;
  ignored: boolean;
  note: string | null;
  corrected_by: string | null;
}

export interface EventSummary {
  date: string;
  date_iso: string;
  activity: ActivityBucket[];
  entries_today: number;
  exits_today: number;
  total_today: number;
  inside_now: number;
  early_today: number;
  on_time_today: number;
  late_today: number;
  schedule_window: string;
}

export type ReportPeriod = "daily" | "weekly" | "monthly" | "custom";

export interface DailyScheduleRow {
  date_iso: string;
  date_label: string;
  day_name: string;
  entries: number;
  exits: number;
  early_count: number;
  on_time_count: number;
  late_count: number;
  flagged_late: boolean;
  flag_reason: string | null;
  late_times: string[];
}

export interface TimeSlotRow {
  slot_key: string;
  slot_label: string;
  category: PunctualityCode;
  arrivals: number;
  share_pct: number;
  flagged_late: boolean;
  flag_reason: string | null;
}

export interface ScheduleReport {
  period: ReportPeriod;
  period_label: string;
  start_date: string;
  end_date: string;
  schedule_window: string;
  total_entries: number;
  total_exits: number;
  early_count: number;
  on_time_count: number;
  late_count: number;
  on_time_rate_pct: number;
  flagged_days_count: number;
  flagged_slots_count: number;
  daily_breakdown: DailyScheduleRow[];
  time_slots: TimeSlotRow[];
}

export interface CameraConfig {
  demo_available: boolean;
  source_type: "RECORDED_VIDEO" | "RTSP" | "WEBCAM" | "PHONE_CAMERA";
  masked_source_uri: string | null;
  has_source_configured: boolean;
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
  hysteresis_margin: number;
  camera_index: number;
  webcam_line_x1: number;
  webcam_line_y1: number;
  webcam_line_x2: number;
  webcam_line_y2: number;
  webcam_inside_ref_x: number;
  webcam_inside_ref_y: number;
  webcam_hysteresis_margin: number;
  phone_mode: "BROWSER" | "STREAM_URL";
  masked_phone_stream_url: string | null;
  phone_key: string;
  phone_line_x1: number;
  phone_line_y1: number;
  phone_line_x2: number;
  phone_line_y2: number;
  phone_inside_ref_x: number;
  phone_inside_ref_y: number;
  phone_hysteresis_margin: number;
}

export interface RtspTestResponse {
  reachable: boolean;
  masked_url: string | null;
  message: string;
}

export interface TrackBox {
  track_id: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  conf: number;
}

export interface MonitorStatus {
  demo_available: boolean;
  running: boolean;
  status: string;
  source_type: string;
  source_label: string | null;
  has_frame: boolean;
  frame_seq: number;
  processed_frames: number;
  total_frames: number;
  progress_pct: number;
  fps: number;
  suppressed_duplicates: number;
  event_seq: number;
  last_event_type: "ENTRY" | "EXIT" | null;
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
  active_tracks: TrackBox[];
  last_event_text: string | null;
  error_message: string | null;
}

export interface PhoneStatus {
  running: boolean;
  status: string;
  phone_mode: "BROWSER" | "STREAM_URL";
  masked_stream_url: string | null;
  connected: boolean;
  https_ready: boolean;
  lan_urls: string[];
  usb_url: string;
  pairing_key: string;
  fps: number;
  processed_frames: number;
  frame_seq: number;
  suppressed_duplicates: number;
  event_seq: number;
  last_event_type: "ENTRY" | "EXIT" | null;
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
  active_tracks: TrackBox[];
  last_event_text: string | null;
  error_message: string | null;
}

export interface LiveStatus {
  running: boolean;
  status: string;
  source: "webcam";
  camera_index: number;
  fps: number;
  processed_frames: number;
  frame_seq: number;
  suppressed_duplicates: number;
  event_seq: number;
  last_event_type: "ENTRY" | "EXIT" | null;
  line_x1: number;
  line_y1: number;
  line_x2: number;
  line_y2: number;
  inside_ref_x: number;
  inside_ref_y: number;
  active_tracks: TrackBox[];
  last_event_text: string | null;
  error_message: string | null;
}

export type DataSource = "demo" | "live";
export type Theme = "light" | "dark" | "system";

export interface ActivityBucket {
  label: string;
  entries: number;
  exits: number;
}

export interface Settings {
  entry_start: string;
  entry_end: string;
  timezone: string;
  retention_days: number;
}

export interface Correction {
  changed_at: string;
  changed_by: string;
  note: string;
  event_type: "ENTRY" | "EXIT";
  ignored: boolean;
}
