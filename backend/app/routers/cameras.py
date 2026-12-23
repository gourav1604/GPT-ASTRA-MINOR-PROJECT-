from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from pathlib import Path

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from app.config import DEMO_PATH, settings
from app.schemas import (
    CameraConfigOut,
    CameraConfigUpdate,
    MonitorStatusOut,
    RtspTestRequest,
    RtspTestResponse,
    UserOut,
)
from app.security import (
    mask_rtsp_url,
    require_admin,
    require_user_or_admin,
    validate_camera_stream_url,
    validate_rtsp_url,
)
from app.services.geometry import VirtualLineConfig
from app.services.video_processor import (
    CameraConfig,
    camera_runner,
    phone_runner,
    live_runner,
    serialized_control,
    capture_preview_jpeg,
    load_camera_config,
    masked_source_label,
    save_camera_config,
    test_rtsp_connection,
)


router = APIRouter(tags=["Camera & Live Monitor"])

_ALLOWED_VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv"}


def _idle():
    if camera_runner.is_running() or phone_runner.is_running() or live_runner.is_running():
        raise HTTPException(409, "Stop detection before changing the camera or line.")


def _recording_start(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise HTTPException(422, "Invalid recording start date/time.") from exc


def _config_to_out(cfg: CameraConfig) -> CameraConfigOut:
    if cfg.source_type == "WEBCAM":
        has_source = True
    elif cfg.source_type == "PHONE_CAMERA":
        has_source = cfg.phone_mode == "BROWSER" or bool(cfg.phone_stream_url)
    else:
        has_source = bool(cfg.source_uri)

    return CameraConfigOut(
        demo_available=DEMO_PATH.is_file(),
        source_type=cfg.source_type,  # type: ignore[arg-type]
        masked_source_uri=masked_source_label(cfg),
        masked_video_uri=Path(cfg.video_uri).name if cfg.video_uri else None,
        masked_rtsp_uri=mask_rtsp_url(cfg.rtsp_uri),
        recording_start=cfg.recording_start,
        has_source_configured=has_source,
        line_x1=cfg.line_x1,
        line_y1=cfg.line_y1,
        line_x2=cfg.line_x2,
        line_y2=cfg.line_y2,
        inside_ref_x=cfg.inside_ref_x,
        inside_ref_y=cfg.inside_ref_y,
        hysteresis_margin=cfg.hysteresis_margin,
        camera_index=cfg.camera_index,
        webcam_line_x1=cfg.webcam_line_x1,
        webcam_line_y1=cfg.webcam_line_y1,
        webcam_line_x2=cfg.webcam_line_x2,
        webcam_line_y2=cfg.webcam_line_y2,
        webcam_inside_ref_x=cfg.webcam_inside_ref_x,
        webcam_inside_ref_y=cfg.webcam_inside_ref_y,
        webcam_hysteresis_margin=cfg.webcam_hysteresis_margin,
        phone_mode=cfg.phone_mode,  # type: ignore[arg-type]
        masked_phone_stream_url=mask_rtsp_url(cfg.phone_stream_url) if cfg.phone_stream_url else None,
        phone_key=cfg.phone_key,
        phone_line_x1=cfg.phone_line_x1,
        phone_line_y1=cfg.phone_line_y1,
        phone_line_x2=cfg.phone_line_x2,
        phone_line_y2=cfg.phone_line_y2,
        phone_inside_ref_x=cfg.phone_inside_ref_x,
        phone_inside_ref_y=cfg.phone_inside_ref_y,
        phone_hysteresis_margin=cfg.phone_hysteresis_margin,
    )


def _validate_line(cfg: CameraConfig) -> None:
    try:
        VirtualLineConfig(
            x1=cfg.line_x1,
            y1=cfg.line_y1,
            x2=cfg.line_x2,
            y2=cfg.line_y2,
            inside_ref_x=cfg.inside_ref_x,
            inside_ref_y=cfg.inside_ref_y,
            hysteresis_margin=cfg.hysteresis_margin,
        )
        VirtualLineConfig(
            x1=cfg.webcam_line_x1,
            y1=cfg.webcam_line_y1,
            x2=cfg.webcam_line_x2,
            y2=cfg.webcam_line_y2,
            inside_ref_x=cfg.webcam_inside_ref_x,
            inside_ref_y=cfg.webcam_inside_ref_y,
            hysteresis_margin=cfg.webcam_hysteresis_margin,
        )
        VirtualLineConfig(
            x1=cfg.phone_line_x1,
            y1=cfg.phone_line_y1,
            x2=cfg.phone_line_x2,
            y2=cfg.phone_line_y2,
            inside_ref_x=cfg.phone_inside_ref_x,
            inside_ref_y=cfg.phone_inside_ref_y,
            hysteresis_margin=cfg.phone_hysteresis_margin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/api/camera", response_model=CameraConfigOut)
def get_camera(
    _admin: UserOut = Depends(require_admin),
) -> CameraConfigOut:
    return _config_to_out(load_camera_config())


@router.put("/api/camera", response_model=CameraConfigOut)
def update_camera(
    payload: CameraConfigUpdate,
    _admin: UserOut = Depends(require_admin),
) -> CameraConfigOut:
    return _apply_camera_config(payload)


@serialized_control
def _apply_camera_config(payload: CameraConfigUpdate) -> CameraConfigOut:
    _idle()
    cfg = load_camera_config()
    previous = (cfg.source_type, cfg.source_uri)
    if payload.source_type is not None:
        cfg.source_type = payload.source_type
        cfg.source_uri = {"RTSP": cfg.rtsp_uri, "RECORDED_VIDEO": cfg.video_uri}.get(cfg.source_type)
    if "recording_start" in payload.model_fields_set:
        cfg.recording_start = _recording_start(payload.recording_start)
    if payload.source_uri:
        if cfg.source_type == "RTSP":
            try:
                cfg.source_uri = validate_rtsp_url(payload.source_uri)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        elif payload.source_uri != cfg.source_uri:
            raise HTTPException(422, "Use the upload or built-in demo action to select a recording.")

    if payload.line_x1 is not None:
        cfg.line_x1 = payload.line_x1
    if payload.line_y1 is not None:
        cfg.line_y1 = payload.line_y1
    if payload.line_x2 is not None:
        cfg.line_x2 = payload.line_x2
    if payload.line_y2 is not None:
        cfg.line_y2 = payload.line_y2
    if payload.inside_ref_x is not None:
        cfg.inside_ref_x = payload.inside_ref_x
    if payload.inside_ref_y is not None:
        cfg.inside_ref_y = payload.inside_ref_y
    if payload.hysteresis_margin is not None:
        cfg.hysteresis_margin = payload.hysteresis_margin

    if payload.camera_index is not None:
        cfg.camera_index = payload.camera_index
    if payload.webcam_line_x1 is not None:
        cfg.webcam_line_x1 = payload.webcam_line_x1
    if payload.webcam_line_y1 is not None:
        cfg.webcam_line_y1 = payload.webcam_line_y1
    if payload.webcam_line_x2 is not None:
        cfg.webcam_line_x2 = payload.webcam_line_x2
    if payload.webcam_line_y2 is not None:
        cfg.webcam_line_y2 = payload.webcam_line_y2
    if payload.webcam_inside_ref_x is not None:
        cfg.webcam_inside_ref_x = payload.webcam_inside_ref_x
    if payload.webcam_inside_ref_y is not None:
        cfg.webcam_inside_ref_y = payload.webcam_inside_ref_y
    if payload.webcam_hysteresis_margin is not None:
        cfg.webcam_hysteresis_margin = payload.webcam_hysteresis_margin

    if payload.phone_mode is not None:
        cfg.phone_mode = payload.phone_mode
    if payload.phone_stream_url is not None:
        stripped_url = payload.phone_stream_url.strip()
        if not stripped_url:
            cfg.phone_stream_url = None
        else:
            try:
                cfg.phone_stream_url = validate_camera_stream_url(stripped_url)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if payload.phone_line_x1 is not None:
        cfg.phone_line_x1 = payload.phone_line_x1
    if payload.phone_line_y1 is not None:
        cfg.phone_line_y1 = payload.phone_line_y1
    if payload.phone_line_x2 is not None:
        cfg.phone_line_x2 = payload.phone_line_x2
    if payload.phone_line_y2 is not None:
        cfg.phone_line_y2 = payload.phone_line_y2
    if payload.phone_inside_ref_x is not None:
        cfg.phone_inside_ref_x = payload.phone_inside_ref_x
    if payload.phone_inside_ref_y is not None:
        cfg.phone_inside_ref_y = payload.phone_inside_ref_y
    if payload.phone_hysteresis_margin is not None:
        cfg.phone_hysteresis_margin = payload.phone_hysteresis_margin

    _validate_line(cfg)
    save_camera_config(cfg)
    if previous != (cfg.source_type, cfg.source_uri) or payload.model_fields_set.intersection({
        "line_x1", "line_y1", "line_x2", "line_y2", "inside_ref_x", "inside_ref_y",
        "hysteresis_margin", "recording_start",
    }):
        camera_runner.reset_preview(None, cfg.source_type, masked_source_label(cfg))
    return _config_to_out(cfg)


@router.post("/api/camera/upload-video", response_model=CameraConfigOut)
async def upload_video(
    file: UploadFile = File(...),
    recording_start: str | None = Form(None),
    _admin: UserOut = Depends(require_admin),
) -> CameraConfigOut:
    _idle()
    recording_start = _recording_start(recording_start)
    filename = Path(file.filename or "gate_video.mp4").name
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_VIDEO_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported video format '{ext}'. Allowed: {', '.join(sorted(_ALLOWED_VIDEO_EXTS))}.",
        )

    settings.uploads_path.mkdir(parents=True, exist_ok=True)
    safe_name = f"gate_{uuid.uuid4().hex[:10]}{ext}"
    dest_path = settings.uploads_path / safe_name

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    total_written = 0
    try:
        with dest_path.open("wb") as out_f:
            while chunk := await file.read(1024 * 1024):
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Uploaded video exceeds {settings.MAX_UPLOAD_MB} MB limit.",
                    )
                out_f.write(chunk)
    except HTTPException:
        dest_path.unlink(missing_ok=True)
        raise

    if total_written == 0:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded video file is empty.")

    cap = cv2.VideoCapture(str(dest_path))
    ok_open = cap.isOpened()
    ok_frame, _ = cap.read() if ok_open else (False, None)
    cap.release()
    if not ok_open or not ok_frame:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file could not be decoded as a valid video.",
        )

    try:
        return _select_video(dest_path, recording_start)
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise


@serialized_control
def _select_video(path: Path, recording_start: str | None) -> CameraConfigOut:
    _idle()
    preview = capture_preview_jpeg(str(path))
    if not preview:
        raise HTTPException(400, "The recording could not be opened.")
    cfg = load_camera_config()
    cfg.source_type = "RECORDED_VIDEO"
    cfg.source_uri = str(path)
    cfg.recording_start = recording_start
    if path == DEMO_PATH:
        # Inside the campus looking out. Use the road segment crossed by the buses.
        cfg.line_x1, cfg.line_x2 = .20, .60
        cfg.line_y1 = cfg.line_y2 = .40
        cfg.inside_ref_x, cfg.inside_ref_y = .40, .75
        cfg.hysteresis_margin = .025
    save_camera_config(cfg)
    camera_runner.reset_preview(preview, cfg.source_type, masked_source_label(cfg))
    return _config_to_out(cfg)


@router.post("/api/camera/demo", response_model=CameraConfigOut)
def select_builtin_demo(_admin: UserOut = Depends(require_admin)):
    if not DEMO_PATH.is_file():
        raise HTTPException(404, "Built-in recording is missing. Upload a video in Camera Setup.")
    return _select_video(DEMO_PATH, None)


@router.post("/api/camera/test-rtsp", response_model=RtspTestResponse)
def test_rtsp(
    payload: RtspTestRequest,
    _admin: UserOut = Depends(require_admin),
) -> RtspTestResponse:
    cfg = load_camera_config()
    raw_url = payload.rtsp_url or (cfg.source_uri if cfg.source_type == "RTSP" else None)
    if not raw_url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No RTSP stream URL provided or configured.",
        )
    try:
        validated = validate_rtsp_url(raw_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    reachable, msg = test_rtsp_connection(validated)
    return RtspTestResponse(reachable=reachable, masked_url=mask_rtsp_url(validated), message=msg)


@router.post("/api/camera/start", response_model=MonitorStatusOut)
def start_detection(
    _admin: UserOut = Depends(require_admin),
) -> MonitorStatusOut:
    try:
        data = camera_runner.start()
        return MonitorStatusOut(**data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/api/camera/stop", response_model=MonitorStatusOut)
def stop_detection(
    _admin: UserOut = Depends(require_admin),
) -> MonitorStatusOut:
    return MonitorStatusOut(**camera_runner.stop())


@router.post("/api/camera/pause", response_model=MonitorStatusOut)
def pause_video(_admin: UserOut = Depends(require_admin)):
    return _playback(True)


@router.post("/api/camera/resume", response_model=MonitorStatusOut)
def resume_video(_admin: UserOut = Depends(require_admin)):
    return _playback(False)


def _playback(paused: bool):
    try:
        return camera_runner.pause(paused)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/monitor/status", response_model=MonitorStatusOut)
def get_monitor_status(
    _user: UserOut = Depends(require_user_or_admin),
) -> MonitorStatusOut:
    return MonitorStatusOut(**camera_runner.get_status())


@router.get("/api/monitor/frame")
def get_monitor_frame(
    preview: bool = False,
    _user: UserOut = Depends(require_user_or_admin),
):
    if preview:
        if _user.role != "admin":
            raise HTTPException(403, "Only administrators can calibrate the camera.")
        cfg = load_camera_config()
        jpg = capture_preview_jpeg(cfg.source_uri) if cfg.source_uri and cfg.source_type in ("RTSP", "RECORDED_VIDEO") else None
    else:
        jpg = camera_runner.get_frame_jpeg()
    if jpg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No video frame available yet.")
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/monitor/recorded-stream")
async def stream_recorded_preview(
    request: Request,
    session_id: str,
    _user: UserOut = Depends(require_user_or_admin),
):
    async def frames():
        previous_seq = -1
        while not await request.is_disconnected():
            running, seq, jpeg = await asyncio.to_thread(
                camera_runner.wait_for_recorded_frame, session_id, previous_seq,
            )
            if seq != previous_seq:
                previous_seq = seq
                if jpeg is not None:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
            if not running:
                break

    return StreamingResponse(
        frames(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
