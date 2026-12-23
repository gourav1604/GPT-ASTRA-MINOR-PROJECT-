from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from datetime import datetime
from functools import wraps
from uuid import uuid4
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import cv2
import numpy as np
from sqlalchemy.orm import Session, sessionmaker

from app.config import DEMO_PATH, settings
from app.security import mask_rtsp_url, validate_camera_stream_url
from app.services.detector import ModelWeightsMissingError, YOLO11BusDetector
from app.services.event_engine import CrossingEventEngine
from app.services.geometry import VirtualLineConfig
from app.services.phone_ssl import get_lan_ipv4_addresses, phone_https_server
from app.services.recorded import (
    PlaybackClock, RecordedAnalysis, media_times, open_recording, preview_tracks, read_frame, resize_max_width,
)
from app.services.tracker import BusTracker
from app.services.time_utils import now_in_configured_tz


_control_lock = threading.RLock()


def serialized_control(fn):
    """Only one source may start, stop, or change configuration at a time."""
    @wraps(fn)
    def locked(*args, **kwargs):
        with _control_lock:
            return fn(*args, **kwargs)
    return locked


ERR_CAMERA_NOT_FOUND = "Laptop camera not found. Try another camera number."
ERR_CAMERA_BUSY = "Camera is being used by another app. Close it and try again."
ERR_CAMERA_BLOCKED = (
    "Camera access is blocked. Turn on Settings > Privacy > Camera > Let desktop apps access your camera."
)
ERR_CAMERA_TIMEOUT = "Camera stopped sending video."

ERR_PHONE_TIMEOUT = "Phone camera stopped sending video."
ERR_PHONE_URL_MISSING = "No phone IP stream URL configured. Enter the stream URL in Camera Setup first."
ERR_PHONE_STREAM_UNREACHABLE = (
    "Unable to connect to phone IP stream. Check the URL, phone app, and Wi-Fi connection."
)


class WebcamOpenError(RuntimeError):
    """Plain-language failure raised when opening or reading the laptop webcam."""


class PhoneStreamError(RuntimeError):
    """Plain-language failure raised when opening or reading a phone IP stream."""


@dataclass
class CameraConfig:
    source_type: str = "RECORDED_VIDEO"  # RECORDED_VIDEO | RTSP | WEBCAM | PHONE_CAMERA
    source_uri: Optional[str] = None
    video_uri: Optional[str] = None
    rtsp_uri: Optional[str] = None
    recording_start: Optional[str] = None
    line_x1: float = 0.10
    line_y1: float = 0.55
    line_x2: float = 0.90
    line_y2: float = 0.55
    inside_ref_x: float = 0.50
    inside_ref_y: float = 0.85
    hysteresis_margin: float = 0.025
    camera_index: int = 0
    webcam_line_x1: float = 0.10
    webcam_line_y1: float = 0.55
    webcam_line_x2: float = 0.90
    webcam_line_y2: float = 0.55
    webcam_inside_ref_x: float = 0.50
    webcam_inside_ref_y: float = 0.85
    webcam_hysteresis_margin: float = 0.025
    phone_mode: str = "BROWSER"  # BROWSER | STREAM_URL
    phone_stream_url: Optional[str] = None
    phone_key: str = ""
    phone_line_x1: float = 0.10
    phone_line_y1: float = 0.55
    phone_line_x2: float = 0.90
    phone_line_y2: float = 0.55
    phone_inside_ref_x: float = 0.50
    phone_inside_ref_y: float = 0.25
    phone_hysteresis_margin: float = 0.025


def _generate_phone_key() -> str:
    return secrets.token_urlsafe(12)


_config_lock = threading.RLock()


def load_camera_config() -> CameraConfig:
    with _config_lock:
        return _read_config()


def _read_config() -> CameraConfig:
    path = settings.camera_config_path
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            defaults = asdict(CameraConfig())
            defaults.update({k: v for k, v in raw.items() if k in defaults})
            cfg = CameraConfig(**defaults)
            if cfg.source_uri and cfg.source_uri.lower().startswith(("rtsp://", "rtsps://")):
                cfg.rtsp_uri = cfg.source_uri
            elif cfg.source_uri:
                cfg.video_uri = cfg.source_uri
            if not cfg.phone_key:
                cfg.phone_key = _generate_phone_key()
                save_camera_config(cfg)
            return cfg
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    cfg = CameraConfig(phone_key=_generate_phone_key())
    save_camera_config(cfg)
    return cfg


def save_camera_config(cfg: CameraConfig) -> CameraConfig:
    if not cfg.phone_key:
        cfg.phone_key = _generate_phone_key()
    path = settings.camera_config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    if cfg.source_type == "RTSP":
        cfg.rtsp_uri = cfg.source_uri
    elif cfg.source_type == "RECORDED_VIDEO":
        cfg.video_uri = cfg.source_uri
    with _config_lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
        tmp.replace(path)
    return cfg


@serialized_control
def rotate_phone_key() -> CameraConfig:
    cfg = load_camera_config()
    cfg.phone_key = _generate_phone_key()
    return save_camera_config(cfg)


def masked_source_label(cfg: CameraConfig) -> Optional[str]:
    if cfg.source_type == "WEBCAM":
        return f"Laptop camera #{cfg.camera_index}"
    if cfg.source_type == "PHONE_CAMERA":
        if cfg.phone_mode == "STREAM_URL":
            return mask_rtsp_url(cfg.phone_stream_url) or "Phone IP Stream"
        return "Phone browser camera"
    if not cfg.source_uri:
        return None
    if cfg.source_type == "RTSP":
        return mask_rtsp_url(cfg.source_uri)
    return cfg.source_uri.replace("\\", "/").split("/")[-1]


def _is_windows_camera_privacy_blocked() -> bool:
    """Return True when Windows Camera privacy denies desktop app access."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
    except ImportError:
        return False

    checks = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam\NonPackaged"),
    ]
    for root, subkey in checks:
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "Value")
                if isinstance(val, str) and val.strip().lower() == "deny":
                    return True
        except OSError:
            continue
    return False


def _count_windows_video_cameras() -> Optional[int]:
    """Count physical/USB video capture devices registered on Windows, or None if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    path = r"SYSTEM\CurrentControlSet\Control\DeviceClasses\{e5323777-f976-4f5b-9b55-b94699c46e44}"
    count = 0
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, idx)
                    if sub.startswith("##?#"):
                        count += 1
                    idx += 1
                except OSError:
                    break
        return count
    except OSError:
        return None


def _classify_webcam_open_failure(camera_index: int) -> str:
    """Map an unopenable webcam handle to a plain-language diagnostic message."""
    if _is_windows_camera_privacy_blocked():
        return ERR_CAMERA_BLOCKED
    hw_count = _count_windows_video_cameras()
    if hw_count is not None:
        if hw_count == 0 or camera_index >= hw_count:
            return ERR_CAMERA_NOT_FOUND
        return ERR_CAMERA_BUSY
    return ERR_CAMERA_NOT_FOUND


def open_webcam_capture(camera_index: int):
    """Open local webcam via DirectShow on Windows."""
    if sys.platform == "win32":
        return cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    return cv2.VideoCapture(camera_index)


def open_verified_webcam(camera_index: int):
    """Open webcam and raise WebcamOpenError with a plain-language message on failure."""
    cap = None
    try:
        cap = open_webcam_capture(camera_index)
    except Exception as exc:
        if _is_windows_camera_privacy_blocked():
            raise WebcamOpenError(ERR_CAMERA_BLOCKED) from exc
        raise WebcamOpenError(_classify_webcam_open_failure(camera_index)) from exc

    if cap is None or not cap.isOpened():
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        raise WebcamOpenError(_classify_webcam_open_failure(camera_index))
    return cap


_model_lock = threading.Lock()
_recorded_model = None


def recorded_detector(conf_threshold: float | None = None) -> YOLO11BusDetector:
    """Only the single recording runner reuses the model. Tracking stays session-local."""
    global _recorded_model
    with _model_lock:
        path = settings.yolo_weights_path
        stamp = path.stat().st_mtime_ns if path.is_file() else None
        if conf_threshold is None:
            conf_threshold = settings.DETECTION_CONF_THRESHOLD
        key = (path, stamp, conf_threshold, YOLO11BusDetector)
        if _recorded_model is None or _recorded_model[0] != key:
            detector = YOLO11BusDetector(weights_path=path, conf_threshold=conf_threshold)
            detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))
            _recorded_model = key, detector
        return _recorded_model[1]


def preload_recorded_detector() -> None:
    def warm():
        try:
            recorded_detector()
            from ultralytics.trackers import byte_tracker  # noqa: F401 - preload dependencies only
        except Exception:
            logging.getLogger(__name__).warning("Recording warm-up failed, retrying on start.", exc_info=True)

    threading.Thread(target=warm, daemon=True, name="recorded-preload").start()


def _build_pipeline_components(
    line_cfg: VirtualLineConfig,
    conf_threshold: float,
    session_factory: sessionmaker[Session],
    source_type: str,
    session_id: str,
    recording_start: datetime | None = None,
) -> tuple[YOLO11BusDetector, BusTracker, CrossingEventEngine, Session]:
    db = session_factory()
    try:
        detector = recorded_detector(conf_threshold) if source_type == "RECORDED_VIDEO" else YOLO11BusDetector(
            weights_path=settings.yolo_weights_path,
            conf_threshold=conf_threshold,
        )
        tracker = BusTracker(
            track_high_thresh=conf_threshold,
            new_track_thresh=conf_threshold,
            track_buffer=settings.TRACK_BUFFER_FRAMES,
        )
        engine = CrossingEventEngine(
            line_config=line_cfg,
            cooldown_sec=settings.DUPLICATE_EVENT_COOLDOWN_SEC,
            source_type=source_type,
            is_demo=source_type == "RECORDED_VIDEO",
            session_id=session_id,
            recording_start=recording_start,
        )
        return detector, tracker, engine, db
    except Exception:
        db.close()
        raise


def _process_frame_step(
    frame: np.ndarray,
    detector: YOLO11BusDetector,
    tracker: BusTracker,
    engine: CrossingEventEngine,
    video_time_sec: float,
    db: Session,
    max_width: int = 0,
) -> tuple[np.ndarray, list, list]:
    """Run resize (optional) + bus detection + ByteTrack + crossing evaluation on one frame."""
    work_frame = resize_max_width(frame, max_width)
    fh, fw = work_frame.shape[:2]
    boxes = detector.detect(work_frame)
    tracked = tracker.update(boxes, work_frame)
    new_events = engine.process_frame_tracks(
        frame_width=fw,
        frame_height=fh,
        tracked_objects=tracked,
        video_time_sec=video_time_sec,
        db=db,
        frame_bgr=work_frame,
        snapshots_dir=settings.snapshots_path,
    )
    return work_frame, tracked, new_events


def _update_ema_fps(prev_fps: float, dt: float) -> float:
    inst_fps = 1.0 / max(1e-3, dt)
    return inst_fps if prev_fps <= 0.0 else (0.7 * prev_fps + 0.3 * inst_fps)


def _tracks_to_payload(tracked: list, fw: int, fh: int) -> List[Dict[str, Any]]:
    w_denom = max(fw, 1)
    h_denom = max(fh, 1)
    return [
        {
            "track_id": t.track_id,
            "x1": round(t.x1 / w_denom, 4),
            "y1": round(t.y1 / h_denom, 4),
            "x2": round(t.x2 / w_denom, 4),
            "y2": round(t.y2 / h_denom, 4),
            "conf": round(t.conf, 2),
        }
        for t in tracked
    ]


def _verify_rtsp_tcp_reachable(rtsp_url: str, timeout_sec: float = 2.5) -> None:
    parsed = urlparse(rtsp_url)
    host = parsed.hostname
    port = parsed.port or (322 if parsed.scheme.lower() == "rtsps" else 554)
    if not host:
        raise ConnectionError("Invalid RTSP URL: missing camera host.")
    try:
        with socket.create_connection((host, port), timeout=timeout_sec):
            return
    except OSError as exc:
        raise ConnectionError(
            f"Unable to connect to RTSP stream '{mask_rtsp_url(rtsp_url)}': host {host}:{port} is unreachable."
        ) from exc


def _open_video_capture(source_path: str, is_rtsp: bool = False) -> cv2.VideoCapture:
    if is_rtsp:
        try:
            return cv2.VideoCapture(
                source_path,
                cv2.CAP_FFMPEG,
                [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                    4000,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                    4000,
                ],
            )
        except Exception:
            return cv2.VideoCapture(source_path)
    return open_recording(source_path)


def test_rtsp_connection(rtsp_url: str) -> tuple[bool, str]:
    """Test whether an RTSP camera stream responds with at least one decodable frame."""
    try:
        _verify_rtsp_tcp_reachable(rtsp_url)
    except ConnectionError as exc:
        return False, str(exc)

    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;4000000")
    cap = _open_video_capture(rtsp_url, is_rtsp=True)
    if not cap.isOpened():
        return False, "Stream unreachable or failed RTSP handshake."
    try:
        ok, frame = cap.read()
        if not ok or frame is None:
            return False, "Connected to RTSP socket, but no video frames were decoded."
        h, w = frame.shape[:2]
        return True, f"Stream online ({w}x{h} frame decoded successfully)."
    finally:
        cap.release()


def capture_preview_jpeg(source_uri: str) -> Optional[bytes]:
    """Capture first frame from a video or RTSP source and encode as JPEG bytes."""
    cap = _open_video_capture(source_uri, source_uri.lower().startswith(("rtsp:", "rtsps:")))
    if not cap.isOpened():
        return None
    try:
        ok, frame = cap.read()
        if not ok or frame is None:
            return None
        ok_enc, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 84])
        return buf.tobytes() if ok_enc else None
    finally:
        cap.release()


class SingleCameraRunner:
    """Manages background YOLO11 + ByteTrack detection on the single configured gate camera."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame_ready = threading.Condition(self._lock)
        self._thread: Optional[threading.Thread] = None
        self._cancel_ev = threading.Event()
        self._pause_ev = threading.Event()
        self._source_fps = 0.0
        self._recording_start: datetime | None = None

        self._running: bool = False
        self._session_id: str | None = None
        self._status: str = "IDLE"
        self._source_type: str = "RECORDED_VIDEO"
        self._source_label: Optional[str] = None
        self._frame_jpeg: Optional[bytes] = None
        self._frame_seq: int = 0
        self._processed_frames: int = 0
        self._total_frames: int = 0
        self._progress_pct: float = 0.0
        self._fps: float = 0.0
        self._suppressed_duplicates: int = 0
        self._event_seq: int = 0
        self._last_event_type: Optional[str] = None
        self._active_tracks: List[Dict[str, Any]] = []
        self._last_event_text: Optional[str] = None
        self._error_message: Optional[str] = None

    def set_preview_frame(self, jpeg_bytes: Optional[bytes]) -> None:
        if jpeg_bytes is None:
            return
        with self._lock:
            self._frame_jpeg = jpeg_bytes
            self._frame_seq += 1

    def reset_preview(
        self,
        jpeg_bytes: Optional[bytes],
        source_type: str = "RECORDED_VIDEO",
        source_label: Optional[str] = None,
    ) -> None:
        """Stop active detection (if any) and clear previous run state after a source change."""
        with self._lock:
            if self._running:
                self._cancel_ev.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

        with self._lock:
            self._running = False
            self._status = "IDLE"
            self._source_type = source_type
            self._source_label = source_label
            self._session_id = None
            self._source_fps = 0.0
            self._recording_start = None
            self._processed_frames = 0
            self._total_frames = 0
            self._progress_pct = 0.0
            self._fps = 0.0
            self._suppressed_duplicates = 0
            self._last_event_type = None
            self._active_tracks = []
            self._last_event_text = None
            self._error_message = None
            self._frame_jpeg = jpeg_bytes
            self._frame_seq += 1

    def get_frame_jpeg(self) -> Optional[bytes]:
        with self._lock:
            if self._frame_jpeg is not None:
                return self._frame_jpeg

        # Lazy preview capture for an already-configured recorded video
        cfg = load_camera_config()
        if cfg.source_type == "RECORDED_VIDEO" and cfg.source_uri and Path(cfg.source_uri).exists():
            jpg = capture_preview_jpeg(cfg.source_uri)
            if jpg is not None:
                self.set_preview_frame(jpg)
                return jpg
        return None

    def get_status(self) -> Dict[str, Any]:
        cfg = load_camera_config()
        with self._lock:
            return {
                "running": self._running,
                "status": self._status,
                "source_type": cfg.source_type,
                "source_label": masked_source_label(cfg),
                "source_fps": self._source_fps,
                "duration_sec": self._total_frames / self._source_fps if self._source_fps else 0,
                "recording_start": self._recording_start.isoformat() if self._recording_start else cfg.recording_start,
                "is_demo": cfg.source_type == "RECORDED_VIDEO",
                "demo_available": DEMO_PATH.is_file(),
                "has_frame": self._frame_jpeg is not None,
                "frame_seq": self._frame_seq,
                "processed_frames": self._processed_frames,
                "total_frames": self._total_frames,
                "progress_pct": round(self._progress_pct, 1),
                "fps": round(self._fps, 1),
                "suppressed_duplicates": self._suppressed_duplicates,
                "session_id": self._session_id,
                "event_seq": self._event_seq,
                "last_event_type": self._last_event_type,
                "line_x1": cfg.line_x1,
                "line_y1": cfg.line_y1,
                "line_x2": cfg.line_x2,
                "line_y2": cfg.line_y2,
                "inside_ref_x": cfg.inside_ref_x,
                "inside_ref_y": cfg.inside_ref_y,
                "active_tracks": list(self._active_tracks),
                "last_event_text": self._last_event_text,
                "error_message": self._error_message,
            }

    def wait_for_recorded_frame(
        self, session_id: str, previous_seq: int, timeout: float = 0.25,
    ) -> tuple[bool, int, Optional[bytes]]:
        with self._frame_ready:
            if self._running and self._session_id == session_id and self._frame_seq == previous_seq:
                self._frame_ready.wait(timeout)
            if self._session_id != session_id or self._source_type != "RECORDED_VIDEO":
                return False, previous_seq, None
            return self._running, self._frame_seq, self._frame_jpeg

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @serialized_control
    def start(self, session_factory: Optional[sessionmaker[Session]] = None) -> Dict[str, Any]:
        from app import database as db_module

        cfg = load_camera_config()
        sf = session_factory or db_module.SessionLocal

        with self._lock:
            if self._running or (self._thread and self._thread.is_alive()) or live_runner.is_running() or phone_runner.is_running():
                raise RuntimeError("Another detection source is already running. Stop it first.")
            if cfg.source_type not in ("RTSP", "RECORDED_VIDEO") or not cfg.source_uri:
                raise ValueError("No video file or RTSP stream configured. Set one in Camera Setup first.")
            self._session_id = uuid4().hex
            self._frame_jpeg = None
            self._recording_start = None
            if cfg.source_type == "RECORDED_VIDEO":
                self._recording_start = datetime.fromisoformat(cfg.recording_start) if cfg.recording_start else now_in_configured_tz()
            self._pause_ev.clear()
            self._cancel_ev.clear()
            self._running = True
            self._status = "STARTING"
            self._source_type = cfg.source_type
            self._source_label = masked_source_label(cfg)
            self._processed_frames = 0
            self._total_frames = 0
            self._progress_pct = 0.0
            self._fps = 0.0
            self._suppressed_duplicates = 0
            self._last_event_type = None
            self._active_tracks = []
            self._last_event_text = None
            self._error_message = None

            self._thread = threading.Thread(
                target=self._run_loop,
                args=(cfg, sf),
                daemon=True,
                name="bus-logger-cv",
            )
            self._thread.start()

        return self.get_status()

    @serialized_control
    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._running:
                self._cancel_ev.set()
                self._status = "STOPPING"
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=6.0)
        return self.get_status()

    def pause(self, paused: bool) -> Dict[str, Any]:
        with self._lock:
            if self._status == "FINALIZING":
                raise ValueError("Video ended. Finishing detection.")
            if not self._running or self._source_type != "RECORDED_VIDEO" or self._cancel_ev.is_set():
                raise ValueError("Start a recorded video first.")
            if paused:
                self._pause_ev.set()
            else:
                self._pause_ev.clear()
            self._status = "PAUSED" if paused else "RUNNING"
        return self.get_status()

    def _play_recording(self, cap, analysis: RecordedAnalysis, engine: CrossingEventEngine,
                        db: Session, line_cfg: VirtualLineConfig) -> int:
        flash_until = 0.0
        flash_dir = None
        count = 0
        last_sample_pts = None

        def apply_samples(index: int):
            nonlocal flash_dir, flash_until, last_sample_pts
            for sample in analysis.due(index):
                if self._cancel_ev.is_set():
                    return
                fh, fw = sample.frame.shape[:2]
                events = engine.process_frame_tracks(
                    frame_width=fw, frame_height=fh, tracked_objects=sample.tracks,
                    video_time_sec=sample.pts, db=db, frame_bgr=sample.frame,
                    snapshots_dir=settings.snapshots_path,
                )
                with self._lock:
                    if last_sample_pts is not None:
                        self._fps = _update_ema_fps(self._fps, sample.pts - last_sample_pts)
                    last_sample_pts = sample.pts
                    self._suppressed_duplicates = engine.suppressed_duplicates_total
                    if events:
                        flash_dir = events[-1].event_type
                        flash_until = time.perf_counter() + 1.5
                        self._event_seq += len(events)
                        self._last_event_type = flash_dir
                        self._last_event_text = engine.last_event_text

        with analysis:
            analysis.prime(self._cancel_ev)
            next_preview = 0.0
            last_preview = 0.0
            for index, pts in enumerate(media_times(cap, analysis.fps)):
                if self._cancel_ev.is_set():
                    break
                count = index + 1
                # Limit only the JPEG stream for high frame rate uploads.
                if pts + 1e-6 < next_preview and count != self._total_frames:
                    continue
                # If rendering falls behind, skip obsolete JPEGs only. The analysis
                # decoder still delivers every scheduled sample with its own pixels.
                if (index and count != self._total_frames and not self._pause_ev.is_set()
                        and clock.behind(pts, analysis.fps) and time.perf_counter() - last_preview < .12):
                    continue
                frame = read_frame(cap, analysis.width)
                if index == 0:
                    clock = PlaybackClock(self._cancel_ev, self._pause_ev)
                if not clock.wait(pts):
                    break
                apply_samples(index)
                tracks = preview_tracks(analysis.before, analysis.after, pts)
                flash = flash_dir if time.perf_counter() < flash_until else None
                annotated = _render_frame(frame, tracks, line_cfg, flash_direction=flash)
                ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
                if not ok:
                    raise ValueError("Cannot encode recording preview.")
                fh, fw = frame.shape[:2]
                with self._frame_ready:
                    self._frame_jpeg = buf.tobytes()
                    self._frame_seq += 1
                    self._processed_frames = count
                    if self._total_frames:
                        self._progress_pct = min(99.0, 100 * count / self._total_frames)
                    self._active_tracks = _tracks_to_payload(tracks, fw, fh)
                    self._frame_ready.notify_all()
                next_preview = (int((pts + 1e-6) * 30) + 1) / 30
                last_preview = time.perf_counter()

            if not self._cancel_ev.is_set():
                if not count:
                    raise ValueError("Video source yielded zero readable frames.")
                with self._lock:
                    self._status = "FINALIZING"
                # Let slow CPUs finish every sample, including a last-frame crossing.
                while analysis.pending() and not self._cancel_ev.is_set():
                    apply_samples(count - 1)
                    if analysis.after is not None:
                        raise ValueError("Recording decoders returned different frame counts.")
                    if analysis.pending():
                        self._cancel_ev.wait(.01)
                if not self._cancel_ev.is_set() and analysis.job.result() != count:
                    raise ValueError("Recording decoders returned different frame counts.")
        return count

    def _run_loop(self, cfg: CameraConfig, session_factory: sessionmaker[Session]) -> None:
        line_cfg = VirtualLineConfig(
            x1=cfg.line_x1,
            y1=cfg.line_y1,
            x2=cfg.line_x2,
            y2=cfg.line_y2,
            inside_ref_x=cfg.inside_ref_x,
            inside_ref_y=cfg.inside_ref_y,
            hysteresis_margin=cfg.hysteresis_margin,
        )
        db: Optional[Session] = None
        try:
            detector, tracker, engine, db = _build_pipeline_components(
                line_cfg=line_cfg,
                conf_threshold=settings.DETECTION_CONF_THRESHOLD,
                session_factory=session_factory,
                session_id=self._session_id,
                source_type=cfg.source_type,
                recording_start=self._recording_start,
            )

            source_path = cfg.source_uri or ""
            if cfg.source_type == "RTSP":
                _verify_rtsp_tcp_reachable(source_path)
                os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;4000000")
            elif not Path(source_path).exists():
                raise FileNotFoundError(f"Video file '{masked_source_label(cfg)}' does not exist on disk.")

            cap = _open_video_capture(source_path, is_rtsp=(cfg.source_type == "RTSP"))
            if not cap.isOpened():
                if cfg.source_type == "RTSP":
                    raise ConnectionError(f"Unable to connect to RTSP stream '{mask_rtsp_url(source_path)}'.")
                raise ValueError(f"Video '{masked_source_label(cfg)}' could not be opened by OpenCV.")

            try:
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                if not np.isfinite(fps) or fps <= 0.1 or fps > 120.0:
                    fps = 15.0
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if cfg.source_type == "RTSP" or total_frames <= 0:
                    total_frames = 0

                with self._lock:
                    self._status = "PAUSED" if self._pause_ev.is_set() else "RUNNING"
                    self._source_fps = fps
                    self._total_frames = total_frames

                frame_stride = max(1, settings.FRAME_STRIDE)
                max_width = max(160, int(settings.LIVE_MAX_WIDTH))
                frame_idx = 0
                last_render = 0.0
                last_tick = time.perf_counter()
                ema_fps = 0.0
                flash_until = 0.0
                flash_dir: Optional[str] = None

                if cfg.source_type == "RECORDED_VIDEO":
                    analysis = RecordedAnalysis(source_path, fps, max_width, frame_stride, detector, tracker)
                    frame_idx = self._play_recording(cap, analysis, engine, db, line_cfg)
                    ema_fps = self._fps

                retries = 0
                tracked = []
                while cfg.source_type == "RTSP" and not self._cancel_ev.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        if retries >= 5:
                            raise ConnectionError("RTSP disconnected after five retries. Check camera and restart.")
                        retries += 1
                        with self._lock:
                            self._status = "RECONNECTING"
                            self._error_message = f"RTSP disconnected. Retrying ({retries}/5)."
                            self._active_tracks = []
                        cap.release()
                        if self._cancel_ev.wait(min(4, retries)):
                            break
                        cap = _open_video_capture(source_path, is_rtsp=True)
                        continue
                    if retries:
                        retries = 0
                        tracker = BusTracker(track_buffer=settings.TRACK_BUFFER_FRAMES)
                        engine.tracks.clear()
                        with self._lock:
                            self._status = "RUNNING"
                            self._error_message = None

                    media_time = frame_idx / fps
                    sampled = frame_idx % frame_stride == 0
                    new_events = []
                    if sampled:
                        work_frame, tracked, new_events = _process_frame_step(
                            frame=frame,
                            detector=detector,
                            tracker=tracker,
                            engine=engine,
                            video_time_sec=media_time,
                            db=db,
                            max_width=max_width,
                        )
                        now_tick = time.perf_counter()
                        ema_fps = _update_ema_fps(ema_fps, now_tick - last_tick)
                        last_tick = now_tick

                        if new_events:
                            flash_dir = new_events[-1].event_type
                            flash_until = now_tick + 1.5

                    now_tick = time.perf_counter()
                    if frame_idx == 0 or (sampled and now_tick - last_render >= .08) or new_events:
                        fh, fw = work_frame.shape[:2]
                        active_flash = flash_dir if now_tick <= flash_until else None
                        annotated = _render_frame(work_frame, tracked, line_cfg, flash_direction=active_flash)
                        ok_enc, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
                        tracks_payload = _tracks_to_payload(tracked, fw, fh)
                        with self._frame_ready:
                            if ok_enc:
                                self._frame_jpeg = buf.tobytes()
                                self._frame_seq += 1
                                self._frame_ready.notify_all()
                            self._processed_frames = frame_idx + 1
                            if total_frames:
                                self._progress_pct = min(99.0, 100 * (frame_idx + 1) / total_frames)
                            if sampled:
                                self._fps = ema_fps
                                self._suppressed_duplicates = engine.suppressed_duplicates_total
                                self._active_tracks = tracks_payload
                                if new_events:
                                    self._event_seq += len(new_events)
                                    self._last_event_type = new_events[-1].event_type
                                if engine.last_event_text:
                                    self._last_event_text = engine.last_event_text
                        last_render = now_tick

                    frame_idx += 1

                with self._lock:
                    self._running = False
                    self._active_tracks = []
                    self._suppressed_duplicates = engine.suppressed_duplicates_total
                    self._fps = ema_fps
                    if self._cancel_ev.is_set():
                        self._status = "STOPPED"
                    else:
                        self._status = "COMPLETED"
                        self._processed_frames = frame_idx
                        if total_frames > 0:
                            self._progress_pct = 100.0
            finally:
                cap.release()

        except ModelWeightsMissingError as exc:
            with self._lock:
                self._running = False
                self._status = "FAILED"
                self._active_tracks = []
                self._error_message = str(exc)
        except Exception as exc:
            safe_msg = str(exc)
            if cfg.source_type == "RTSP" and cfg.source_uri:
                safe_msg = safe_msg.replace(cfg.source_uri, mask_rtsp_url(cfg.source_uri) or "rtsp://***")
            with self._lock:
                self._running = False
                self._status = "FAILED"
                self._active_tracks = []
                self._error_message = safe_msg
        finally:
            with self._frame_ready:
                self._frame_ready.notify_all()
            if db is not None:
                db.close()


def _render_frame(
    frame_bgr: np.ndarray,
    tracked,
    line_cfg: VirtualLineConfig,
    flash_direction: Optional[str] = None,
) -> np.ndarray:
    img = frame_bgr.copy()
    fh, fw = img.shape[:2]
    p1 = (int(line_cfg.x1 * fw), int(line_cfg.y1 * fh))
    p2 = (int(line_cfg.x2 * fw), int(line_cfg.y2 * fh))

    if flash_direction == "ENTRY":
        line_color = (129, 185, 16)
        line_thickness = 5
    elif flash_direction == "EXIT":
        line_color = (68, 68, 239)
        line_thickness = 5
    else:
        line_color = (255, 240, 80)
        line_thickness = 3

    for i in range(0, 50, 2):
        def point(n):
            return tuple(round(a + (b - a) * n / 50) for a, b in zip(p1, p2))
        cv2.line(img, point(i), point(i + 1), line_color, line_thickness, cv2.LINE_AA)
    for p in (p1, p2):
        cv2.circle(img, p, 4, line_color, -1)

    rx, ry = int(line_cfg.inside_ref_x * fw), int(line_cfg.inside_ref_y * fh)
    cv2.circle(img, (rx, ry), 6, (16, 185, 129), -1)
    cv2.putText(img, "INSIDE CAMPUS", (max(8, rx - 58), max(22, ry - 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (16, 185, 129), 2)

    for t in tracked:
        x1, y1, x2, y2 = int(t.x1), int(t.y1), int(t.x2), int(t.y2)
        box_color = (115, 108, 255) if flash_direction == "EXIT" else (148, 251, 62)
        cv2.rectangle(img, (x1, y1), (x2, y2), box_color, 2)
        bx, by = int((t.x1 + t.x2) / 2.0), int(t.y2)
        cv2.circle(img, (bx, by), 4, (20, 184, 166), -1)
        cv2.putText(
            img,
            f"BUS {t.conf:.0%}",
            (max(4, x1), max(20, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.58,
            box_color,
            2,
            cv2.LINE_AA,
        )

    if flash_direction in ("ENTRY", "EXIT"):
        cv2.rectangle(img, (0, 0), (fw - 1, fh - 1), line_color, 4)
        pill_text = "BUS ENTERED!" if flash_direction == "ENTRY" else "BUS EXITED!"
        cv2.rectangle(img, (max(8, fw - 175), 8), (fw - 8, 36), line_color, -1)
        cv2.putText(img, pill_text, (max(14, fw - 165), 27), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (255, 255, 255), 2, cv2.LINE_AA)

    return img


class LiveWebcamRunner:
    """Real-time laptop webcam capture (latest-frame drop buffer) + YOLO11/ByteTrack runner."""

    def __init__(self, no_frame_timeout_sec: float = 5.0) -> None:
        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._cap_lock = threading.Lock()

        self._no_frame_timeout_sec = no_frame_timeout_sec
        self._stop_ev = threading.Event()
        self._capture_thread: Optional[threading.Thread] = None
        self._infer_thread: Optional[threading.Thread] = None
        self._cap = None

        self._latest_raw: Optional[Tuple[np.ndarray, float]] = None
        self._running: bool = False
        self._session_id: str | None = None
        self._status: str = "IDLE"
        self._camera_index: int = 0
        self._fps: float = 0.0
        self._processed_frames: int = 0
        self._frame_seq: int = 0
        self._suppressed_duplicates: int = 0
        self._event_seq: int = 0
        self._last_event_type: Optional[str] = None
        self._frame_jpeg: Optional[bytes] = None
        self._active_tracks: List[Dict[str, Any]] = []
        self._last_event_text: Optional[str] = None
        self._error_message: Optional[str] = None

        self._preview_lock = threading.Lock()
        self._preview_stop_ev = threading.Event()
        self._preview_done_ev = threading.Event()
        self._preview_done_ev.set()

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def _release_capture(self) -> None:
        with self._cap_lock:
            cap = self._cap
            self._cap = None
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass

    def stop_preview(self, timeout: float = 2.5) -> None:
        self._preview_stop_ev.set()
        self._preview_done_ev.wait(timeout=timeout)

    def acquire_preview_capture(self, camera_index: int):
        """Claim webcam exclusively for idle Camera Setup preview."""
        with self._preview_lock:
            if self.is_running() or camera_runner.is_running() or phone_runner.is_running():
                raise RuntimeError("Another detection source is currently running.")
            self.stop_preview()
            cap = open_verified_webcam(camera_index)
            self._preview_stop_ev.clear()
            self._preview_done_ev.clear()
            return cap

    def release_preview_capture(self, cap) -> None:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass
        finally:
            self._preview_done_ev.set()

    def set_error(self, message: str) -> None:
        with self._lock:
            self._running = False
            self._status = "ERROR"
            self._active_tracks = []
            self._error_message = message
            self._frame_cond.notify_all()

    def get_status(self) -> Dict[str, Any]:
        cfg = load_camera_config()
        with self._lock:
            return {
                "running": self._running,
                "status": self._status,
                "source": "webcam",
                "camera_index": self._camera_index if self._running else cfg.camera_index,
                "fps": round(self._fps, 1),
                "processed_frames": self._processed_frames,
                "frame_seq": self._frame_seq,
                "suppressed_duplicates": self._suppressed_duplicates,
                "session_id": self._session_id,
                "event_seq": self._event_seq,
                "last_event_type": self._last_event_type,
                "line_x1": cfg.webcam_line_x1,
                "line_y1": cfg.webcam_line_y1,
                "line_x2": cfg.webcam_line_x2,
                "line_y2": cfg.webcam_line_y2,
                "inside_ref_x": cfg.webcam_inside_ref_x,
                "inside_ref_y": cfg.webcam_inside_ref_y,
                "active_tracks": list(self._active_tracks),
                "last_event_text": self._last_event_text,
                "error_message": self._error_message,
            }

    def wait_for_frame(self, last_seq: int, timeout: float = 0.5) -> tuple[bool, int, Optional[bytes]]:
        with self._frame_cond:
            if self._running and self._frame_seq <= last_seq:
                self._frame_cond.wait(timeout=timeout)
            return self._running, self._frame_seq, self._frame_jpeg

    @serialized_control
    def start(
        self,
        camera_index: Optional[int] = None,
        session_factory: Optional[sessionmaker[Session]] = None,
    ) -> Dict[str, Any]:
        from app import database as db_module

        if camera_runner.is_running() or phone_runner.is_running():
            raise RuntimeError("Another detection source is already running. Stop it first.")

        with self._lock:
            if self._running:
                raise RuntimeError("Laptop camera detection is already running.")

        self.stop_preview()

        cfg = load_camera_config()
        target_idx = cfg.camera_index if camera_index is None else int(camera_index)
        line_cfg = VirtualLineConfig(
            x1=cfg.webcam_line_x1,
            y1=cfg.webcam_line_y1,
            x2=cfg.webcam_line_x2,
            y2=cfg.webcam_line_y2,
            inside_ref_x=cfg.webcam_inside_ref_x,
            inside_ref_y=cfg.webcam_inside_ref_y,
            hysteresis_margin=cfg.webcam_hysteresis_margin,
        )
        sf = session_factory or db_module.SessionLocal

        try:
            detector, tracker, engine, db = _build_pipeline_components(
                line_cfg=line_cfg,
                conf_threshold=settings.LIVE_CONF_THRESHOLD,
                session_factory=sf,
                source_type="WEBCAM",
                session_id=uuid4().hex,
            )
        except Exception as exc:
            self.set_error(str(exc))
            raise

        try:
            cap = open_verified_webcam(target_idx)
        except WebcamOpenError as exc:
            db.close()
            self.set_error(str(exc))
            raise

        if cfg.camera_index != target_idx or cfg.source_type != "WEBCAM":
            cfg.source_uri = None
            cfg.source_type = "WEBCAM"
            cfg.camera_index = target_idx
            save_camera_config(cfg)

        with self._cap_lock:
            self._cap = cap

        with self._lock:
            self._stop_ev.clear()
            self._latest_raw = None
            self._session_id = engine.session_id
            self._frame_jpeg = None
            self._running = True
            self._status = "RUNNING"
            self._camera_index = target_idx
            self._fps = 0.0
            self._processed_frames = 0
            self._suppressed_duplicates = 0
            self._last_event_type = None
            self._active_tracks = []
            self._last_event_text = None
            self._error_message = None

            self._capture_thread = threading.Thread(
                target=self._capture_loop,
                args=(cap,),
                daemon=True,
                name="webcam-capture",
            )
            self._infer_thread = threading.Thread(
                target=self._inference_loop,
                args=(line_cfg, detector, tracker, engine, db),
                daemon=True,
                name="webcam-infer",
            )
            self._capture_thread.start()
            self._infer_thread.start()

        return self.get_status()

    @serialized_control
    def stop(self) -> Dict[str, Any]:
        with self._lock:
            was_running = self._running
            if was_running:
                self._stop_ev.set()
                self._frame_cond.notify_all()
            cap_t = self._capture_thread
            inf_t = self._infer_thread

        if cap_t is not None and cap_t.is_alive() and cap_t is not threading.current_thread():
            cap_t.join(timeout=3.0)
        if inf_t is not None and inf_t.is_alive() and inf_t is not threading.current_thread():
            inf_t.join(timeout=3.0)

        self._release_capture()

        with self._lock:
            self._running = False
            if was_running or self._status != "ERROR":
                self._status = "STOPPED"
                self._error_message = None
            self._active_tracks = []
            self._frame_jpeg = None
            self._latest_raw = None
            self._capture_thread = None
            self._infer_thread = None
            self._frame_cond.notify_all()

        return self.get_status()

    def _capture_loop(self, cap) -> None:
        last_good = time.monotonic()
        try:
            while not self._stop_ev.is_set():
                ok, frame = cap.read()
                now = time.monotonic()
                if ok and frame is not None:
                    with self._lock:
                        # Keep only the latest raw frame so live view never lags
                        self._latest_raw = (frame, now)
                    last_good = now
                else:
                    if (now - last_good) >= self._no_frame_timeout_sec:
                        self._stop_ev.set()
                        with self._lock:
                            self._running = False
                            self._status = "ERROR"
                            self._error_message = ERR_CAMERA_TIMEOUT
                            self._active_tracks = []
                            self._frame_cond.notify_all()
                        break
                    time.sleep(0.02)
        except Exception as exc:
            self._stop_ev.set()
            with self._lock:
                self._running = False
                self._status = "ERROR"
                self._error_message = str(exc) or ERR_CAMERA_TIMEOUT
                self._active_tracks = []
                self._frame_cond.notify_all()
        finally:
            self._release_capture()

    def _inference_loop(
        self,
        line_cfg: VirtualLineConfig,
        detector: YOLO11BusDetector,
        tracker: BusTracker,
        engine: CrossingEventEngine,
        db: Session,
    ) -> None:
        target_fps = max(1, min(30, int(settings.LIVE_TARGET_FPS)))
        interval = 1.0 / float(target_fps)
        max_width = max(160, int(settings.LIVE_MAX_WIDTH))
        started_wall = time.monotonic()
        last_consumed_ts = -1.0
        ema_fps = 0.0
        last_tick = started_wall
        flash_until = 0.0
        flash_dir: Optional[str] = None

        try:
            while not self._stop_ev.is_set():
                loop_start = time.monotonic()
                raw_entry: Optional[Tuple[np.ndarray, float]] = None
                with self._lock:
                    if self._latest_raw is not None and self._latest_raw[1] > last_consumed_ts:
                        raw_entry = self._latest_raw

                if raw_entry is None:
                    time.sleep(0.01)
                    continue

                frame, captured_at = raw_entry
                last_consumed_ts = captured_at
                work_frame, tracked, new_events = _process_frame_step(
                    frame=frame,
                    detector=detector,
                    tracker=tracker,
                    engine=engine,
                    video_time_sec=max(0.0, captured_at - started_wall),
                    db=db,
                    max_width=max_width,
                )
                fh, fw = work_frame.shape[:2]

                now_done = time.monotonic()
                if new_events:
                    flash_dir = new_events[-1].event_type
                    flash_until = now_done + 1.5
                active_flash = flash_dir if now_done <= flash_until else None

                annotated = _render_frame(work_frame, tracked, line_cfg, flash_direction=active_flash)
                ok_enc, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
                tracks_payload = _tracks_to_payload(tracked, fw, fh)

                ema_fps = _update_ema_fps(ema_fps, now_done - last_tick)
                last_tick = now_done

                with self._lock:
                    if ok_enc:
                        self._frame_jpeg = buf.tobytes()
                        self._frame_seq += 1
                    self._processed_frames += 1
                    self._fps = ema_fps
                    self._suppressed_duplicates = engine.suppressed_duplicates_total
                    self._active_tracks = tracks_payload
                    if new_events:
                        self._event_seq += len(new_events)
                        self._last_event_type = new_events[-1].event_type
                    if engine.last_event_text:
                        self._last_event_text = engine.last_event_text
                    self._frame_cond.notify_all()

                elapsed = time.monotonic() - loop_start
                remaining = interval - elapsed
                if remaining > 0:
                    time.sleep(remaining)
        except Exception as exc:
            self._stop_ev.set()
            self._release_capture()
            with self._lock:
                self._running = False
                self._status = "ERROR"
                self._error_message = str(exc)
                self._active_tracks = []
                self._frame_cond.notify_all()
        finally:
            db.close()


def _open_phone_stream_capture(stream_url: str) -> cv2.VideoCapture:
    """Open an HTTP/HTTPS MJPEG or RTSP/RTSPS phone camera stream without credentials in errors."""
    parsed = urlparse(stream_url)
    scheme = (parsed.scheme or "").lower()
    is_rtsp = scheme in {"rtsp", "rtsps"}
    if is_rtsp:
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;4000000")
    try:
        cap = cv2.VideoCapture(
            stream_url,
            cv2.CAP_FFMPEG,
            [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                4000,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                4000,
            ],
        )
    except Exception:
        cap = cv2.VideoCapture(stream_url)
    if cap is None or not cap.isOpened():
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        raise PhoneStreamError(ERR_PHONE_STREAM_UNREACHABLE)
    return cap


def test_phone_stream_url(raw_url: str) -> tuple[bool, str, str]:
    """Validate and probe a phone IP stream URL for at least one decodable video frame."""
    validated = validate_camera_stream_url(raw_url)
    masked = mask_rtsp_url(validated) or validated
    parsed = urlparse(validated)
    host = parsed.hostname
    scheme = (parsed.scheme or "").lower()
    default_port = 443 if scheme == "https" else 80 if scheme == "http" else 322 if scheme == "rtsps" else 554
    port = parsed.port or default_port
    if not host:
        return False, masked, "Invalid stream URL: missing host."
    try:
        with socket.create_connection((host, port), timeout=2.5):
            pass
    except OSError:
        return (
            False,
            masked,
            f"Unable to reach phone stream '{masked}' at {host}:{port}. Verify Wi-Fi and app status.",
        )

    try:
        cap = _open_phone_stream_capture(validated)
    except PhoneStreamError as exc:
        return False, masked, str(exc)

    try:
        ok, frame = cap.read()
        if not ok or frame is None:
            return False, masked, "Connected to phone stream, but no video frames were decoded."
        h, w = frame.shape[:2]
        return True, masked, f"Phone stream online ({w}x{h} frame decoded successfully)."
    finally:
        cap.release()


class PhoneCameraRunner:
    """Manages phone camera ingestion (browser JPEG push or IP camera URL) using the shared pipeline."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cap_lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._stop_ev = threading.Event()
        self._capture_thread: Optional[threading.Thread] = None
        self._infer_thread: Optional[threading.Thread] = None
        self._cap = None

        self._latest_raw: Optional[Tuple[np.ndarray, float]] = None
        self._last_browser_frame_at: float = 0.0
        self._last_stream_frame_at: float = 0.0
        self._started_monotonic: float = 0.0
        self._seen_frame_in_session: bool = False
        self._running: bool = False
        self._session_id: str | None = None
        self._status: str = "IDLE"
        self._phone_mode: str = "BROWSER"
        self._masked_stream_url: Optional[str] = None
        self._fps: float = 0.0
        self._processed_frames: int = 0
        self._frame_seq: int = 0
        self._preview_seq: int = 0
        self._suppressed_duplicates: int = 0
        self._event_seq: int = 0
        self._last_event_type: Optional[str] = None
        self._frame_jpeg: Optional[bytes] = None
        self._preview_jpeg: Optional[bytes] = None
        self._active_tracks: List[Dict[str, Any]] = []
        self._last_event_text: Optional[str] = None
        self._error_message: Optional[str] = None
        self._no_frame_timeout_sec: float = float(settings.PHONE_NO_FRAME_TIMEOUT_SEC)

        self._preview_lock = threading.Lock()
        self._preview_stop_ev = threading.Event()
        self._preview_done_ev = threading.Event()
        self._preview_done_ev.set()

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def _release_capture(self) -> None:
        with self._cap_lock:
            cap = self._cap
            self._cap = None
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass

    def stop_preview(self, timeout: float = 2.5) -> None:
        self._preview_stop_ev.set()
        self._preview_done_ev.wait(timeout=timeout)

    def acquire_stream_preview_capture(self, stream_url: str):
        """Claim IP stream capture for idle Camera Setup preview."""
        if self.is_running() or camera_runner.is_running() or live_runner.is_running():
            raise RuntimeError("Another detection source is currently running.")
        validated = validate_camera_stream_url(stream_url)
        with self._preview_lock:
            if self.is_running() or camera_runner.is_running() or live_runner.is_running():
                raise RuntimeError("Another detection source is currently running.")
            self.stop_preview()
            cap = _open_phone_stream_capture(validated)
            self._preview_stop_ev.clear()
            self._preview_done_ev.clear()
            return cap

    def release_stream_preview_capture(self, cap) -> None:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass
        finally:
            self._preview_done_ev.set()

    def set_error(self, message: str) -> None:
        with self._lock:
            self._running = False
            self._status = "ERROR"
            self._active_tracks = []
            self._error_message = message
            self._frame_cond.notify_all()

    def ingest_browser_frame(self, jpeg_bytes: bytes) -> Dict[str, Any]:
        """Accept a JPEG frame uploaded from the phone browser and wake waiting preview/inference."""
        if not jpeg_bytes:
            raise ValueError("Empty camera frame payload.")
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None or frame.size == 0:
            raise ValueError("Unable to decode camera frame as JPEG.")

        max_width = max(160, int(settings.LIVE_MAX_WIDTH))
        small = resize_max_width(frame, max_width)
        now = time.monotonic()

        with self._lock:
            is_running = self._running
            if is_running and self._phone_mode != "BROWSER":
                raise ValueError("Phone browser is inactive while an IP stream is running.")
            last_event = self._last_event_text
            status_val = self._status
            self._latest_raw = (small, now)
            self._last_browser_frame_at = now
            if is_running:
                self._seen_frame_in_session = True

        if not is_running:
            ok_enc, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok_enc:
                with self._lock:
                    self._preview_jpeg = buf.tobytes()
                    self._preview_seq += 1
                    self._frame_cond.notify_all()
        else:
            with self._lock:
                self._frame_cond.notify_all()

        return {
            "ok": True,
            "running": is_running,
            "status": status_val,
            "last_event_text": last_event,
        }

    def wait_for_frame(self, last_seq: int, timeout: float = 0.5) -> tuple[bool, int, Optional[bytes]]:
        with self._frame_cond:
            if self._running and self._frame_seq <= last_seq:
                self._frame_cond.wait(timeout=timeout)
            return self._running, self._frame_seq, self._frame_jpeg

    def wait_for_preview_frame(self, last_seq: int, timeout: float = 0.5) -> tuple[int, Optional[bytes]]:
        with self._frame_cond:
            if not self._running and self._preview_seq <= last_seq:
                self._frame_cond.wait(timeout=timeout)
            return self._preview_seq, self._preview_jpeg

    def get_status(self) -> Dict[str, Any]:
        cfg = load_camera_config()
        now = time.monotonic()
        https_ready = phone_https_server.is_running()
        lan_ips = get_lan_ipv4_addresses()
        lan_urls = (
            [f"https://{ip}:{settings.PHONE_HTTPS_PORT}/phone#key={cfg.phone_key}" for ip in lan_ips]
            if https_ready
            else []
        )
        usb_url = f"http://localhost:{settings.DASHBOARD_PORT}/phone#key={cfg.phone_key}"

        with self._lock:
            mode = self._phone_mode if self._running else cfg.phone_mode
            masked_url = (
                self._masked_stream_url
                if self._running
                else (mask_rtsp_url(cfg.phone_stream_url) if cfg.phone_stream_url else None)
            )
            if mode == "STREAM_URL":
                connected = bool(self._running and self._last_stream_frame_at > 0 and (now - self._last_stream_frame_at) <= 3.0)
            else:
                connected = bool(self._last_browser_frame_at > 0 and (now - self._last_browser_frame_at) <= 3.0)

            return {
                "running": self._running,
                "status": self._status,
                "phone_mode": mode,
                "masked_stream_url": masked_url,
                "connected": connected,
                "https_ready": https_ready,
                "lan_urls": lan_urls,
                "usb_url": usb_url,
                "pairing_key": cfg.phone_key,
                "fps": round(self._fps, 1),
                "processed_frames": self._processed_frames,
                "frame_seq": self._frame_seq,
                "suppressed_duplicates": self._suppressed_duplicates,
                "session_id": self._session_id,
                "event_seq": self._event_seq,
                "last_event_type": self._last_event_type,
                "line_x1": cfg.phone_line_x1,
                "line_y1": cfg.phone_line_y1,
                "line_x2": cfg.phone_line_x2,
                "line_y2": cfg.phone_line_y2,
                "inside_ref_x": cfg.phone_inside_ref_x,
                "inside_ref_y": cfg.phone_inside_ref_y,
                "active_tracks": list(self._active_tracks),
                "last_event_text": self._last_event_text,
                "error_message": self._error_message,
            }

    @serialized_control
    def start(
        self,
        phone_mode: Optional[str] = None,
        stream_url: Optional[str] = None,
        session_factory: Optional[sessionmaker[Session]] = None,
    ) -> Dict[str, Any]:
        from app import database as db_module

        if camera_runner.is_running() or live_runner.is_running():
            raise RuntimeError("Another detection source is already running. Stop it first.")

        with self._lock:
            if self._running:
                raise RuntimeError("Phone camera detection is already running.")

        self.stop_preview()

        cfg = load_camera_config()
        target_mode = phone_mode or cfg.phone_mode or "BROWSER"
        if target_mode not in {"BROWSER", "STREAM_URL"}:
            raise ValueError("Invalid phone camera mode.")

        validated_url: Optional[str] = None
        masked_url: Optional[str] = None
        if target_mode == "STREAM_URL":
            raw_url = (stream_url or cfg.phone_stream_url or "").strip()
            if not raw_url:
                raise ValueError(ERR_PHONE_URL_MISSING)
            validated_url = validate_camera_stream_url(raw_url)
            masked_url = mask_rtsp_url(validated_url) or validated_url

        line_cfg = VirtualLineConfig(
            x1=cfg.phone_line_x1,
            y1=cfg.phone_line_y1,
            x2=cfg.phone_line_x2,
            y2=cfg.phone_line_y2,
            inside_ref_x=cfg.phone_inside_ref_x,
            inside_ref_y=cfg.phone_inside_ref_y,
            hysteresis_margin=cfg.phone_hysteresis_margin,
        )
        sf = session_factory or db_module.SessionLocal

        cap = None
        if target_mode == "STREAM_URL":
            try:
                cap = _open_phone_stream_capture(validated_url or "")
            except PhoneStreamError as exc:
                self.set_error(str(exc))
                raise

        try:
            detector, tracker, engine, db = _build_pipeline_components(
                line_cfg=line_cfg,
                conf_threshold=settings.LIVE_CONF_THRESHOLD,
                session_factory=sf,
                source_type="PHONE_CAMERA",
                session_id=uuid4().hex,
            )
        except Exception as exc:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            self.set_error(str(exc))
            raise

        config_changed = cfg.source_type != "PHONE_CAMERA" or cfg.phone_mode != target_mode
        if target_mode == "STREAM_URL" and validated_url and cfg.phone_stream_url != validated_url:
            cfg.phone_stream_url = validated_url
            config_changed = True
        if config_changed:
            cfg.source_type = "PHONE_CAMERA"
            cfg.source_uri = None
            cfg.phone_mode = target_mode
            save_camera_config(cfg)

        if cap is not None:
            with self._cap_lock:
                self._cap = cap

        now_start = time.monotonic()
        with self._lock:
            self._stop_ev.clear()
            if target_mode == "STREAM_URL":
                self._latest_raw = None
            elif self._last_browser_frame_at <= 0 or (now_start - self._last_browser_frame_at) > 2.0:
                self._latest_raw = None
            self._started_monotonic = now_start
            self._last_stream_frame_at = 0.0
            self._seen_frame_in_session = (
                target_mode == "BROWSER"
                and self._last_browser_frame_at > 0
                and (now_start - self._last_browser_frame_at) <= 2.0
            )
            self._session_id = engine.session_id
            self._frame_jpeg = None
            self._running = True
            self._status = "RUNNING"
            self._phone_mode = target_mode
            self._masked_stream_url = masked_url
            self._fps = 0.0
            self._processed_frames = 0
            self._suppressed_duplicates = 0
            self._last_event_type = None
            self._active_tracks = []
            self._last_event_text = None
            self._error_message = None

            if cap is not None:
                self._capture_thread = threading.Thread(
                    target=self._capture_loop,
                    args=(cap,),
                    daemon=True,
                    name="phone-stream-capture",
                )
                self._capture_thread.start()
            else:
                self._capture_thread = None

            self._infer_thread = threading.Thread(
                target=self._inference_loop,
                args=(target_mode, line_cfg, detector, tracker, engine, db),
                daemon=True,
                name="phone-infer",
            )
            self._infer_thread.start()

        return self.get_status()

    @serialized_control
    def stop(self) -> Dict[str, Any]:
        with self._lock:
            was_running = self._running
            if was_running:
                self._stop_ev.set()
                self._frame_cond.notify_all()
            cap_t = self._capture_thread
            inf_t = self._infer_thread

        if cap_t is not None and cap_t.is_alive() and cap_t is not threading.current_thread():
            cap_t.join(timeout=3.0)
        if inf_t is not None and inf_t.is_alive() and inf_t is not threading.current_thread():
            inf_t.join(timeout=3.0)

        self._release_capture()

        with self._lock:
            self._running = False
            if was_running or self._status != "ERROR":
                self._status = "STOPPED"
                self._error_message = None
            self._active_tracks = []
            self._frame_jpeg = None
            self._preview_jpeg = None
            self._latest_raw = None
            self._last_browser_frame_at = 0.0
            self._last_stream_frame_at = 0.0
            self._capture_thread = None
            self._infer_thread = None
            self._seen_frame_in_session = False
            self._frame_cond.notify_all()

        return self.get_status()

    def _capture_loop(self, cap) -> None:
        last_good = time.monotonic()
        try:
            while not self._stop_ev.is_set():
                ok, frame = cap.read()
                now = time.monotonic()
                if ok and frame is not None:
                    with self._lock:
                        self._latest_raw = (frame, now)
                        self._last_stream_frame_at = now
                    last_good = now
                else:
                    if (now - last_good) >= self._no_frame_timeout_sec:
                        self._stop_ev.set()
                        with self._lock:
                            self._running = False
                            self._status = "ERROR"
                            self._error_message = ERR_PHONE_TIMEOUT
                            self._active_tracks = []
                            self._frame_cond.notify_all()
                        break
                    time.sleep(0.02)
        except Exception as exc:
            self._stop_ev.set()
            with self._lock:
                self._running = False
                self._status = "ERROR"
                self._error_message = str(exc) or ERR_PHONE_TIMEOUT
                self._active_tracks = []
                self._frame_cond.notify_all()
        finally:
            self._release_capture()

    def _inference_loop(
        self,
        mode: str,
        line_cfg: VirtualLineConfig,
        detector: YOLO11BusDetector,
        tracker: BusTracker,
        engine: CrossingEventEngine,
        db: Session,
    ) -> None:
        target_fps = max(1, min(30, int(settings.LIVE_TARGET_FPS)))
        interval = 1.0 / float(target_fps)
        max_width = max(160, int(settings.LIVE_MAX_WIDTH))
        started_wall = time.monotonic()
        last_consumed_ts = -1.0
        ema_fps = 0.0
        last_tick = started_wall
        flash_until = 0.0
        flash_dir: Optional[str] = None
        last_browser_seen = started_wall

        try:
            while not self._stop_ev.is_set():
                loop_start = time.monotonic()
                raw_entry: Optional[Tuple[np.ndarray, float]] = None
                seen_browser = False
                with self._lock:
                    if self._latest_raw is not None and self._latest_raw[1] > last_consumed_ts:
                        raw_entry = self._latest_raw
                    seen_browser = self._seen_frame_in_session

                if raw_entry is None:
                    if mode == "BROWSER" and seen_browser:
                        if (loop_start - last_browser_seen) >= self._no_frame_timeout_sec:
                            with self._lock:
                                self._status = "RECONNECTING"
                                self._error_message = ERR_PHONE_TIMEOUT
                                self._active_tracks = []
                                self._frame_jpeg = None
                                self._frame_cond.notify_all()
                    self._stop_ev.wait(0.04 if self._status == "RECONNECTING" else 0.01)
                    continue

                frame, captured_at = raw_entry
                last_consumed_ts = captured_at
                if self._status == "RECONNECTING":
                    # A moving bus may have left the frame while the phone was offline.
                    tracker = BusTracker(track_buffer=settings.TRACK_BUFFER_FRAMES)
                    engine.tracks.clear()
                    with self._lock:
                        self._status = "RUNNING"
                        self._error_message = None
                last_browser_seen = time.monotonic()

                work_frame, tracked, new_events = _process_frame_step(
                    frame=frame,
                    detector=detector,
                    tracker=tracker,
                    engine=engine,
                    video_time_sec=max(0.0, captured_at - started_wall),
                    db=db,
                    max_width=max_width,
                )
                fh, fw = work_frame.shape[:2]

                now_done = time.monotonic()
                if new_events:
                    flash_dir = new_events[-1].event_type
                    flash_until = now_done + 1.5
                active_flash = flash_dir if now_done <= flash_until else None

                annotated = _render_frame(work_frame, tracked, line_cfg, flash_direction=active_flash)
                ok_enc, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
                tracks_payload = _tracks_to_payload(tracked, fw, fh)

                ema_fps = _update_ema_fps(ema_fps, now_done - last_tick)
                last_tick = now_done

                with self._lock:
                    if ok_enc:
                        self._frame_jpeg = buf.tobytes()
                        self._frame_seq += 1
                    self._processed_frames += 1
                    self._fps = ema_fps
                    self._suppressed_duplicates = engine.suppressed_duplicates_total
                    self._active_tracks = tracks_payload
                    if new_events:
                        self._event_seq += len(new_events)
                        self._last_event_type = new_events[-1].event_type
                    if engine.last_event_text:
                        self._last_event_text = engine.last_event_text
                    self._frame_cond.notify_all()

                elapsed = time.monotonic() - loop_start
                remaining = interval - elapsed
                if remaining > 0:
                    time.sleep(remaining)
        except Exception as exc:
            self._stop_ev.set()
            self._release_capture()
            with self._lock:
                self._running = False
                self._status = "ERROR"
                self._error_message = str(exc)
                self._active_tracks = []
                self._frame_cond.notify_all()
        finally:
            db.close()


camera_runner = SingleCameraRunner()
live_runner = LiveWebcamRunner()
phone_runner = PhoneCameraRunner()
