from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import cv2
import numpy as np
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.security import mask_rtsp_url
from app.services.detector import ModelWeightsMissingError, YOLO11BusDetector
from app.services.event_engine import CrossingEventEngine
from app.services.geometry import VirtualLineConfig
from app.services.tracker import BusTracker


ERR_CAMERA_NOT_FOUND = "Laptop camera not found. Try another camera number."
ERR_CAMERA_BUSY = "Camera is being used by another app. Close it and try again."
ERR_CAMERA_BLOCKED = (
    "Camera access is blocked. Turn on Settings > Privacy > Camera > Let desktop apps access your camera."
)
ERR_CAMERA_TIMEOUT = "Camera stopped sending video."


class WebcamOpenError(RuntimeError):
    """Plain-language failure raised when opening or reading the laptop webcam."""


@dataclass
class CameraConfig:
    source_type: str = "RECORDED_VIDEO"  # RECORDED_VIDEO | RTSP | WEBCAM
    source_uri: Optional[str] = None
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


def load_camera_config() -> CameraConfig:
    path = settings.camera_config_path
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            defaults = asdict(CameraConfig())
            defaults.update({k: v for k, v in raw.items() if k in defaults})
            return CameraConfig(**defaults)
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return CameraConfig()


def save_camera_config(cfg: CameraConfig) -> CameraConfig:
    path = settings.camera_config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    return cfg


def masked_source_label(cfg: CameraConfig) -> Optional[str]:
    if cfg.source_type == "WEBCAM":
        return f"Laptop camera #{cfg.camera_index}"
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


def resize_max_width(frame: np.ndarray, max_width: int) -> np.ndarray:
    """Resize BGR frame preserving aspect ratio when width exceeds max_width."""
    if max_width <= 0 or frame.shape[1] <= max_width:
        return frame
    scale = max_width / float(frame.shape[1])
    new_h = max(1, int(round(frame.shape[0] * scale)))
    return cv2.resize(frame, (max_width, new_h), interpolation=cv2.INTER_AREA)


def _build_pipeline_components(
    line_cfg: VirtualLineConfig,
    conf_threshold: float,
    session_factory: sessionmaker[Session],
) -> tuple[YOLO11BusDetector, BusTracker, CrossingEventEngine, Session]:
    db = session_factory()
    try:
        detector = YOLO11BusDetector(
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
    return cv2.VideoCapture(source_path)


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
    cap = cv2.VideoCapture(source_uri)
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
        self._thread: Optional[threading.Thread] = None
        self._cancel_ev = threading.Event()

        self._running: bool = False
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
            self._processed_frames = 0
            self._total_frames = 0
            self._progress_pct = 0.0
            self._fps = 0.0
            self._suppressed_duplicates = 0
            self._last_event_type = None
            self._active_tracks = []
            self._last_event_text = None
            self._error_message = None
            if jpeg_bytes is not None:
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
                "source_label": self._source_label or masked_source_label(cfg),
                "has_frame": self._frame_jpeg is not None,
                "frame_seq": self._frame_seq,
                "processed_frames": self._processed_frames,
                "total_frames": self._total_frames,
                "progress_pct": round(self._progress_pct, 1),
                "fps": round(self._fps, 1),
                "suppressed_duplicates": self._suppressed_duplicates,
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

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self, session_factory: Optional[sessionmaker[Session]] = None) -> Dict[str, Any]:
        from app import database as db_module

        cfg = load_camera_config()
        if not cfg.source_uri:
            raise ValueError("No video file or RTSP stream configured. Set one in Camera Setup first.")

        sf = session_factory or db_module.SessionLocal

        with self._lock:
            if self._running or live_runner.is_running():
                raise RuntimeError("Another detection source is already running. Stop it first.")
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

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._running:
                self._cancel_ev.set()
                self._status = "STOPPING"
        return self.get_status()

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
                if fps <= 0.1 or fps > 120.0:
                    fps = 15.0
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if cfg.source_type == "RTSP" or total_frames <= 0:
                    total_frames = 0

                with self._lock:
                    self._status = "RUNNING"
                    self._total_frames = total_frames

                frame_stride = max(1, settings.FRAME_STRIDE)
                max_width = max(160, int(settings.LIVE_MAX_WIDTH))
                frame_idx = 0
                last_render = 0.0
                last_tick = time.perf_counter()
                ema_fps = 0.0
                flash_until = 0.0
                flash_dir: Optional[str] = None

                while not self._cancel_ev.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        if frame_idx == 0:
                            raise ValueError("Video source yielded zero readable frames.")
                        break

                    if frame_idx % frame_stride == 0:
                        work_frame, tracked, new_events = _process_frame_step(
                            frame=frame,
                            detector=detector,
                            tracker=tracker,
                            engine=engine,
                            video_time_sec=frame_idx / fps,
                            db=db,
                            max_width=max_width,
                        )
                        fh, fw = work_frame.shape[:2]

                        now_tick = time.perf_counter()
                        ema_fps = _update_ema_fps(ema_fps, now_tick - last_tick)
                        last_tick = now_tick

                        if new_events:
                            flash_dir = new_events[-1].event_type
                            flash_until = now_tick + 1.5

                        active_flash = flash_dir if now_tick <= flash_until else None

                        if frame_idx == 0 or (now_tick - last_render) >= 0.25 or new_events:
                            annotated = _render_frame(work_frame, tracked, line_cfg, flash_direction=active_flash)
                            ok_enc, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
                            tracks_payload = _tracks_to_payload(tracked, fw, fh)
                            pct = (
                                min(99.0, ((frame_idx + 1) / float(total_frames)) * 100.0)
                                if total_frames > 0
                                else 0.0
                            )
                            with self._lock:
                                if ok_enc:
                                    self._frame_jpeg = buf.tobytes()
                                    self._frame_seq += 1
                                self._processed_frames = frame_idx + 1
                                self._progress_pct = pct
                                self._fps = ema_fps
                                self._suppressed_duplicates = engine.suppressed_duplicates_total
                                self._active_tracks = tracks_payload
                                if new_events:
                                    self._event_seq += 1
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
        line_color = (20, 184, 166)
        line_thickness = 3

    cv2.line(img, p1, p2, line_color, line_thickness)

    rx, ry = int(line_cfg.inside_ref_x * fw), int(line_cfg.inside_ref_y * fh)
    cv2.circle(img, (rx, ry), 6, (16, 185, 129), -1)
    cv2.putText(img, "INSIDE CAMPUS", (max(8, rx - 58), max(22, ry - 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (16, 185, 129), 2)

    for t in tracked:
        x1, y1, x2, y2 = int(t.x1), int(t.y1), int(t.x2), int(t.y2)
        cv2.rectangle(img, (x1, y1), (x2, y2), (56, 189, 248), 2)
        bx, by = int((t.x1 + t.x2) / 2.0), int(t.y2)
        cv2.circle(img, (bx, by), 4, (20, 184, 166), -1)
        cv2.putText(
            img,
            f"Bus #{t.track_id} ({t.conf:.2f})",
            (max(4, x1), max(20, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.58,
            (56, 189, 248),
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
            if self.is_running() or camera_runner.is_running():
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

    def start(
        self,
        camera_index: Optional[int] = None,
        session_factory: Optional[sessionmaker[Session]] = None,
    ) -> Dict[str, Any]:
        from app import database as db_module

        if camera_runner.is_running():
            raise RuntimeError("Video/RTSP detection is already running. Stop it first.")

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
            cfg.source_type = "WEBCAM"
            cfg.camera_index = target_idx
            save_camera_config(cfg)

        with self._cap_lock:
            self._cap = cap

        with self._lock:
            self._stop_ev.clear()
            self._latest_raw = None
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
                        self._event_seq += 1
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
