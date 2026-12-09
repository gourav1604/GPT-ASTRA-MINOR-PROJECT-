from __future__ import annotations

import asyncio
import time
from typing import Optional

import cv2
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.config import settings
from app.schemas import LiveStartRequest, LiveStatusOut, UserOut
from app.security import get_stream_user, require_admin, require_user_or_admin
from app.services.detector import ModelWeightsMissingError
from app.services.video_processor import (
    WebcamOpenError,
    live_runner,
    load_camera_config,
    resize_max_width,
)


router = APIRouter(prefix="/api/live", tags=["Live Webcam"])


def _mjpeg_chunk(jpeg_bytes: bytes) -> bytes:
    return b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg_bytes + b"\r\n"


@router.post("/start", response_model=LiveStatusOut)
def start_live_camera(
    payload: Optional[LiveStartRequest] = None,
    _admin: UserOut = Depends(require_admin),
) -> LiveStatusOut:
    camera_index = payload.camera_index if payload is not None else None
    try:
        data = live_runner.start(camera_index=camera_index)
        return LiveStatusOut(**data)
    except (WebcamOpenError, ModelWeightsMissingError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/stop", response_model=LiveStatusOut)
def stop_live_camera(
    _admin: UserOut = Depends(require_admin),
) -> LiveStatusOut:
    return LiveStatusOut(**live_runner.stop())


@router.get("/status", response_model=LiveStatusOut)
def get_live_status(
    _user: UserOut = Depends(require_user_or_admin),
) -> LiveStatusOut:
    return LiveStatusOut(**live_runner.get_status())


@router.get("/stream")
async def stream_live_frames(
    request: Request,
    preview: bool = Query(default=False),
    camera_index: Optional[int] = Query(default=None, ge=0, le=3),
    current_user: UserOut = Depends(get_stream_user),
):
    if live_runner.is_running():
        async def _live_generator():
            last_seq = -1
            while live_runner.is_running():
                if await request.is_disconnected():
                    break
                running, seq, jpg = await asyncio.to_thread(live_runner.wait_for_frame, last_seq, 0.4)
                if jpg is not None and seq != last_seq:
                    last_seq = seq
                    yield _mjpeg_chunk(jpg)
                elif not running:
                    break
                await asyncio.sleep(0.01)

        return StreamingResponse(
            _live_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store"},
        )

    if not preview:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Laptop camera live detection is not running.",
        )

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: admin privileges required for camera setup preview.",
        )

    target_idx = load_camera_config().camera_index if camera_index is None else camera_index
    try:
        cap = live_runner.acquire_preview_capture(target_idx)
    except WebcamOpenError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    interval = 1.0 / float(max(1, min(20, int(settings.LIVE_TARGET_FPS))))
    max_width = max(160, int(settings.LIVE_MAX_WIDTH))

    async def _preview_generator():
        try:
            while not live_runner._preview_stop_ev.is_set():
                if await request.is_disconnected():
                    break
                t0 = time.monotonic()
                ok, frame = await asyncio.to_thread(cap.read)
                if ok and frame is not None:
                    small = resize_max_width(frame, max_width)
                    ok_enc, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 78])
                    if ok_enc:
                        yield _mjpeg_chunk(buf.tobytes())
                elapsed = time.monotonic() - t0
                await asyncio.sleep(max(0.01, interval - elapsed))
        finally:
            live_runner.release_preview_capture(cap)

    return StreamingResponse(
        _preview_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )
