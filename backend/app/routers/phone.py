from __future__ import annotations

import asyncio
import io
import qrcode
import secrets
import time
from typing import Literal, Optional

import cv2
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, StreamingResponse, Response

from app.config import settings
from app.schemas import PhoneStartRequest, PhoneStatusOut, PhoneTestUrlRequest, RtspTestResponse, UserOut
from app.security import get_stream_user, require_admin, require_user_or_admin, validate_camera_stream_url
from app.services.detector import ModelWeightsMissingError
from app.services.video_processor import (
    PhoneStreamError,
    load_camera_config,
    phone_runner,
    resize_max_width,
    rotate_phone_key,
    test_phone_stream_url,
)


router = APIRouter(tags=["Phone Camera"])

_MAX_PHONE_FRAME_BYTES = 3 * 1024 * 1024

_PHONE_PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no" />
  <link rel="icon" type="image/svg+xml" href="/api/gatescribe.svg" />
  <title>GateScribe AI · SISTec phone camera</title>
  <meta name="referrer" content="no-referrer" />
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0f172a;
      color: #f8fafc;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 16px;
    }
    .card {
      width: 100%;
      max-width: 520px;
      background: #1e293b;
      border: 1px solid #334155;
      border-radius: 16px;
      padding: 16px;
      box-shadow: 0 12px 30px rgba(0,0,0,0.35);
    }
    h1 { font-size: 18px; margin: 0 0 4px 0; color: #f8fafc; }
    .sub { font-size: 13px; color: #94a3b8; margin: 0 0 14px 0; }
    .video-wrap {
      position: relative;
      width: 100%;
      aspect-ratio: 4 / 3;
      background: #020617;
      border-radius: 12px;
      overflow: hidden;
      border: 1px solid #334155;
    }
    video { width: 100%; height: 100%; object-fit: contain; display: block; }
    .badge {
      display: inline-block;
      margin-top: 12px;
      padding: 6px 12px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 600;
      background: #334155;
      color: #e2e8f0;
    }
    .badge.ok { background: #064e3b; color: #6ee7b7; }
    .badge.err { background: #7f1d1d; color: #fecaca; }
    .event-box {
      margin-top: 10px;
      padding: 10px 12px;
      border-radius: 10px;
      background: #0f172a;
      border: 1px solid #334155;
      font-size: 14px;
      color: #cbd5e1;
      min-height: 40px;
      display: flex;
      align-items: center;
    }
    .controls {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-top: 14px;
    }
    button {
      padding: 13px 14px;
      border: none;
      border-radius: 12px;
      font-size: 15px;
      font-weight: 600;
      cursor: pointer;
    }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    .btn-primary { background: #ffca3d; color: #111e33; }
    .btn-stop { background: #ef4444; color: #fff; }
    .btn-sec { background: #334155; color: #f8fafc; grid-column: span 2; }
    .key-row {
      margin-top: 12px;
      display: flex;
      gap: 8px;
      align-items: center;
    }
    .key-row input {
      flex: 1;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid #475569;
      background: #0f172a;
      color: #f8fafc;
      font-size: 13px;
    }
    .hint { font-size: 12px; color: #94a3b8; margin-top: 10px; line-height: 1.45; }
  </style>
</head>
<body>
  <div class="card">
    <h1><img src="/api/gatescribe.svg" width="30" height="30" style="vertical-align:middle" alt="" />
      GateScribe <span style="color:#ffca3d">AI</span> · SISTec</h1>
    <p class="sub">Phone Camera Streamer · Keep the phone steady in landscape. Leave this page open while monitoring.</p>

    <div class="video-wrap">
      <video id="preview" autoplay playsinline muted></video>
    </div>

    <div>
      <span id="statusBadge" class="badge">Ready — tap Start Camera</span>
    </div>

    <div id="eventBox" class="event-box">Waiting for laptop detection...</div>

    <div class="controls">
      <button id="btnStart" class="btn-primary" type="button">Start Camera</button>
      <button id="btnStop" class="btn-stop" type="button" disabled>Stop</button>
      <button id="btnFlip" class="btn-sec" type="button">Switch Camera (Rear / Front)</button>
    </div>

    <div class="key-row">
      <input id="keyInput" type="password" autocomplete="off" aria-label="Pairing key" placeholder="Pairing key from Camera Setup" />
    </div>

    <p class="hint">
      Keep screen awake while recording. Note: mobile browsers require either this HTTPS page
      or USB <code>localhost</code> to allow camera access.
    </p>
  </div>

  <script>
    (function () {
      const video = document.getElementById("preview");
      const statusBadge = document.getElementById("statusBadge");
      const eventBox = document.getElementById("eventBox");
      const btnStart = document.getElementById("btnStart");
      const btnStop = document.getElementById("btnStop");
      const btnFlip = document.getElementById("btnFlip");
      const keyInput = document.getElementById("keyInput");

      const params = new URLSearchParams(window.location.hash.slice(1) || window.location.search);
      if (params.get("key")) {
        keyInput.value = params.get("key").trim();
        history.replaceState(null, "", location.pathname);
      }

      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");

      let stream = null;
      let running = false;
      let facing = "environment";
      let timerId = null;
      let inFlight = false;
      let generation = 0;
      let sentFrames = 0;

      function setStatus(text, kind) {
        statusBadge.textContent = text;
        statusBadge.className = "badge" + (kind ? " " + kind : "");
      }

      function stopMedia() {
        generation += 1;
        running = false;
        if (timerId !== null) {
          clearTimeout(timerId);
          timerId = null;
        }
        if (stream) {
          stream.getTracks().forEach((t) => t.stop());
          stream = null;
        }
        video.srcObject = null;
        btnStart.disabled = false;
        btnStop.disabled = true;
      }

      async function openCamera() {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
          throw new Error(
            "Camera API blocked by browser. Open the HTTPS link from Camera Setup and accept the local certificate."
          );
        }
        if (stream) {
          stream.getTracks().forEach((t) => t.stop());
          stream = null;
        }
        const constraints = {
          audio: false,
          video: {
            facingMode: { ideal: facing },
            width: { ideal: 640 },
            height: { ideal: 480 },
          },
        };
        stream = await navigator.mediaDevices.getUserMedia(constraints);
        video.srcObject = stream;
        await video.play();
      }

      async function sendNextFrame() {
        if (!running) return;
        const session = generation;
        let timeout;
        const started = performance.now();
        if (!inFlight && video.readyState >= 2 && video.videoWidth > 0) {
          inFlight = true;
          try {
            const maxW = 640;
            const scale = video.videoWidth > maxW ? maxW / video.videoWidth : 1;
            canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
            canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);

            const blob = await new Promise((resolve) =>
              canvas.toBlob(resolve, "image/jpeg", 0.72)
            );
            if (blob && running && session === generation) {
              const controller = new AbortController();
              timeout = setTimeout(() => controller.abort(), 3500);
              const resp = await fetch("/api/phone/frame", {
                method: "POST",
                headers: { "Content-Type": "image/jpeg", "X-Phone-Key": keyInput.value.trim() },
                signal: controller.signal,
                body: blob,
              });
              const data = await resp.json().catch(() => ({}));
              if (session !== generation) return;
              if (!resp.ok) {
                setStatus(data.detail || "Upload rejected (" + resp.status + ")", "err");
                if (resp.status === 403) {
                  stopMedia();
                  return;
                }
              } else {
                sentFrames += 1;
                if (data.running) {
                  setStatus("Streaming & Detecting buses (" + sentFrames + " frames)", "ok");
                } else {
                  setStatus("Connected — Preview active on laptop (" + sentFrames + ")", "ok");
                }
                eventBox.textContent = data.last_event_text
                  ? data.last_event_text
                  : (data.running ? "Detection active — watching gate line..." : "Ready — click Start on laptop Live Monitor");
              }
            }
          } catch (_err) {
            if (session === generation) setStatus("Network interrupted — retrying...", "err");
          } finally {
            clearTimeout(timeout);
            inFlight = false;
          }
        }
        if (running && session === generation) {
          const elapsed = performance.now() - started;
          const wait = Math.max(15, 85 - elapsed);
          timerId = setTimeout(sendNextFrame, wait);
        }
      }

      btnStart.addEventListener("click", async () => {
        if (!keyInput.value.trim()) {
          setStatus("Enter pairing key from Camera Setup first.", "err");
          return;
        }
        try {
          setStatus("Starting phone camera...", "");
          btnStart.disabled = true;
          await openCamera();
          sentFrames = 0;
          running = true;
          btnStop.disabled = false;
          sendNextFrame();
        } catch (err) {
          stopMedia();
          setStatus(err && err.message ? err.message : "Could not open phone camera.", "err");
        }
      });

      btnStop.addEventListener("click", () => {
        stopMedia();
        setStatus("Camera stopped", "");
      });
      window.addEventListener("pagehide", stopMedia);

      btnFlip.addEventListener("click", async () => {
        facing = facing === "environment" ? "user" : "environment";
        if (running) {
          try {
            await openCamera();
          } catch (err) {
            stopMedia();
            setStatus(err && err.message ? err.message : "Unable to switch camera.", "err");
          }
        } else {
          setStatus("Selected: " + (facing === "environment" ? "Rear" : "Front") + " camera", "");
        }
      });
    })();
  </script>
</body>
</html>
"""


def _mjpeg_chunk(jpeg_bytes: bytes) -> bytes:
    return b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg_bytes + b"\r\n"


@router.get("/phone", response_class=HTMLResponse)
def phone_camera_page() -> HTMLResponse:
    """Serve standalone mobile camera streamer page over HTTPS or localhost."""
    return HTMLResponse(content=_PHONE_PAGE_HTML, headers={"Cache-Control": "no-store"})


@router.get("/api/phone/qr")
def pairing_code(index: int = Query(0, ge=0), _admin: UserOut = Depends(require_admin)):
    urls = phone_runner.get_status()["lan_urls"]
    if index >= len(urls):
        raise HTTPException(404, "No phone link is available on that network.")
    buf = io.BytesIO()
    qrcode.make(urls[index]).save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/api/phone/frame")
async def upload_phone_frame(
    request: Request,
    key: Optional[str] = Query(default=None),
    x_phone_key: Optional[str] = Header(default=None),
):
    """Receive one JPEG frame pushed from the phone browser."""
    cfg = load_camera_config()
    provided = (key or x_phone_key or "").strip()
    if not provided.isascii() or not provided or not secrets.compare_digest(provided, cfg.phone_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid phone pairing key. Re-open the link shown in Camera Setup.",
        )

    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > _MAX_PHONE_FRAME_BYTES:
            raise HTTPException(413, "Frame image exceeds maximum 3 MB limit.")
        chunks.extend(chunk)
    body = bytes(chunks)
    if not body:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty camera frame payload.")

    try:
        return await asyncio.to_thread(phone_runner.ingest_browser_frame, body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/api/phone/test-url", response_model=RtspTestResponse)
def test_phone_url(
    payload: PhoneTestUrlRequest,
    _admin: UserOut = Depends(require_admin),
) -> RtspTestResponse:
    """Test whether an IP Camera / DroidCam HTTP or RTSP stream URL responds with video."""
    cfg = load_camera_config()
    raw_url = (payload.stream_url or cfg.phone_stream_url or "").strip()
    if not raw_url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No phone stream URL provided or configured.",
        )
    try:
        validated = validate_camera_stream_url(raw_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    reachable, masked_url, msg = test_phone_stream_url(validated)
    return RtspTestResponse(reachable=reachable, masked_url=masked_url, message=msg)


@router.post("/api/phone/start", response_model=PhoneStatusOut)
def start_phone_camera(
    payload: Optional[PhoneStartRequest] = None,
    _admin: UserOut = Depends(require_admin),
) -> PhoneStatusOut:
    """Start phone camera bus detection (browser upload or IP stream URL)."""
    mode = payload.phone_mode if payload is not None else None
    stream_url = payload.stream_url if payload is not None else None
    try:
        data = phone_runner.start(phone_mode=mode, stream_url=stream_url)
        return PhoneStatusOut(**data)
    except (PhoneStreamError, ModelWeightsMissingError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/api/phone/stop", response_model=PhoneStatusOut)
def stop_phone_camera(
    _admin: UserOut = Depends(require_admin),
) -> PhoneStatusOut:
    """Stop phone camera detection and release any IP stream capture."""
    return PhoneStatusOut(**phone_runner.stop())


@router.post("/api/phone/rotate-key", response_model=PhoneStatusOut)
def regenerate_phone_key(
    _admin: UserOut = Depends(require_admin),
) -> PhoneStatusOut:
    """Generate a new phone pairing key so previous mobile browser links stop uploading."""
    rotate_phone_key()
    return PhoneStatusOut(**phone_runner.get_status())


@router.get("/api/phone/status", response_model=PhoneStatusOut)
def get_phone_status(
    current_user: UserOut = Depends(require_user_or_admin),
) -> PhoneStatusOut:
    """Return live phone camera status, LAN HTTPS URLs (admin), and gate line telemetry."""
    data = phone_runner.get_status()
    if current_user.role != "admin":
        data["pairing_key"] = ""
        data["lan_urls"] = []
        data["usb_url"] = ""
    return PhoneStatusOut(**data)


@router.get("/api/phone/stream")
async def stream_phone_frames(
    request: Request,
    preview: bool = Query(default=False),
    phone_mode: Optional[Literal["BROWSER", "STREAM_URL"]] = Query(default=None),
    stream_url: Optional[str] = Query(default=None),
    current_user: UserOut = Depends(get_stream_user),
):
    """Stream MJPEG frames for Live Monitor detection or Camera Setup calibration preview."""
    if phone_runner.is_running():
        async def _live_generator():
            last_seq = -1
            while phone_runner.is_running():
                if await request.is_disconnected():
                    break
                running, seq, jpg = await asyncio.to_thread(phone_runner.wait_for_frame, last_seq, 0.4)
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
            detail="Phone camera detection is not running.",
        )

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: admin privileges required for camera setup preview.",
        )

    cfg = load_camera_config()
    target_mode = phone_mode or cfg.phone_mode or "BROWSER"

    if target_mode == "STREAM_URL":
        raw_url = (stream_url or cfg.phone_stream_url or "").strip()
        if not raw_url:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No phone stream URL configured.",
            )
        try:
            cap = phone_runner.acquire_stream_preview_capture(raw_url)
        except (PhoneStreamError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        interval = 1.0 / float(max(1, min(20, int(settings.LIVE_TARGET_FPS))))
        max_width = max(160, int(settings.LIVE_MAX_WIDTH))

        async def _stream_preview_generator():
            try:
                while not phone_runner._preview_stop_ev.is_set():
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
                phone_runner.release_stream_preview_capture(cap)

        return StreamingResponse(
            _stream_preview_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store"},
        )

    async def _browser_preview_generator():
        last_seq = -1
        while not phone_runner.is_running():
            if await request.is_disconnected():
                break
            seq, jpg = await asyncio.to_thread(phone_runner.wait_for_preview_frame, last_seq, 0.4)
            if jpg is not None and seq != last_seq:
                last_seq = seq
                yield _mjpeg_chunk(jpg)
            await asyncio.sleep(0.01)

    return StreamingResponse(
        _browser_preview_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )
