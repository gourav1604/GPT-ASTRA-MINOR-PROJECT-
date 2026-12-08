from __future__ import annotations

import json
import os
import socket
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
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


@dataclass
class CameraConfig:
    source_type: str = "RECORDED_VIDEO"  # RECORDED_VIDEO | RTSP
    source_uri: Optional[str] = None
    line_x1: float = 0.10
    line_y1: float = 0.55
    line_x2: float = 0.90
    line_y2: float = 0.55
    inside_ref_x: float = 0.50
    inside_ref_y: float = 0.85
    hysteresis_margin: float = 0.025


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
    if not cfg.source_uri:
        return None
    if cfg.source_type == "RTSP":
        return mask_rtsp_url(cfg.source_uri)
    return cfg.source_uri.replace("\\", "/").split("/")[-1]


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

    def start(self, session_factory: Optional[sessionmaker[Session]] = None) -> Dict[str, Any]:
        from app import database as db_module

        cfg = load_camera_config()
        if not cfg.source_uri:
            raise ValueError("No video file or RTSP stream configured. Set one in Camera Setup first.")

        sf = session_factory or db_module.SessionLocal

        with self._lock:
            if self._running:
                raise RuntimeError("Detection is already running.")
            self._cancel_ev.clear()
            self._running = True
            self._status = "STARTING"
            self._source_type = cfg.source_type
            self._source_label = masked_source_label(cfg)
            self._processed_frames = 0
            self._total_frames = 0
            self._progress_pct = 0.0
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
        db = session_factory()
        try:
            detector = YOLO11BusDetector(
                weights_path=settings.yolo_weights_path,
                conf_threshold=settings.DETECTION_CONF_THRESHOLD,
            )
            tracker = BusTracker(
                track_high_thresh=settings.DETECTION_CONF_THRESHOLD,
                new_track_thresh=settings.DETECTION_CONF_THRESHOLD,
                track_buffer=settings.TRACK_BUFFER_FRAMES,
            )
            line_cfg = VirtualLineConfig(
                x1=cfg.line_x1,
                y1=cfg.line_y1,
                x2=cfg.line_x2,
                y2=cfg.line_y2,
                inside_ref_x=cfg.inside_ref_x,
                inside_ref_y=cfg.inside_ref_y,
                hysteresis_margin=cfg.hysteresis_margin,
            )
            engine = CrossingEventEngine(
                line_config=line_cfg,
                cooldown_sec=settings.DUPLICATE_EVENT_COOLDOWN_SEC,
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
                frame_idx = 0
                last_render = 0.0

                while not self._cancel_ev.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        if frame_idx == 0:
                            raise ValueError("Video source yielded zero readable frames.")
                        break

                    if frame_idx % frame_stride == 0:
                        fh, fw = frame.shape[:2]
                        boxes = detector.detect(frame)
                        tracked = tracker.update(boxes, frame)
                        new_events = engine.process_frame_tracks(
                            frame_width=fw,
                            frame_height=fh,
                            tracked_objects=tracked,
                            video_time_sec=frame_idx / fps,
                            db=db,
                        )

                        now_wall = time.perf_counter()
                        if frame_idx == 0 or (now_wall - last_render) >= 0.25 or new_events:
                            annotated = _render_frame(frame, tracked, line_cfg)
                            ok_enc, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
                            tracks_payload = [
                                {
                                    "track_id": t.track_id,
                                    "x1": round(t.x1 / max(fw, 1), 4),
                                    "y1": round(t.y1 / max(fh, 1), 4),
                                    "x2": round(t.x2 / max(fw, 1), 4),
                                    "y2": round(t.y2 / max(fh, 1), 4),
                                    "conf": round(t.conf, 2),
                                }
                                for t in tracked
                            ]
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
                                self._active_tracks = tracks_payload
                                if engine.last_event_text:
                                    self._last_event_text = engine.last_event_text
                            last_render = now_wall

                    frame_idx += 1

                with self._lock:
                    self._running = False
                    self._active_tracks = []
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
            db.close()


def _render_frame(frame_bgr: np.ndarray, tracked, line_cfg: VirtualLineConfig) -> np.ndarray:
    img = frame_bgr.copy()
    fh, fw = img.shape[:2]
    p1 = (int(line_cfg.x1 * fw), int(line_cfg.y1 * fh))
    p2 = (int(line_cfg.x2 * fw), int(line_cfg.y2 * fh))
    cv2.line(img, p1, p2, (20, 184, 166), 3)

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
    return img


camera_runner = SingleCameraRunner()
