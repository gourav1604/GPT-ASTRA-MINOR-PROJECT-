# Bus Entry/Exit Time Logger

A minimal gate monitoring system using **YOLO11** (`yolo11n.pt`) and **ByteTrack** to detect buses crossing a calibrated gate line, decide **Entered** (`ENTRY`) or **Exited** (`EXIT`), and log the date and 12-hour time to SQLite (`bus_events`).

## Requirements

- Windows 10/11 or Linux (CPU laptop supported; GPU optional)
- Python 3.11–3.13 and Node.js 20+
- YOLO11 weights (`yolo11n.pt`) downloaded via `scripts/download_models.py`

## Setup & Run (Windows PowerShell)

1. Copy `.env.example` to `.env`, set `ADMIN_PASSWORD`, `USER_PASSWORD`, and `JWT_SECRET_KEY`, then install dependencies and download `yolo11n.pt`:
   ```powershell
   Copy-Item .env.example .env; python -m venv backend\.venv; backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt; backend\.venv\Scripts\python.exe scripts\download_models.py; npm --prefix frontend install
   ```
2. Start the backend API (`http://127.0.0.1:8000`):
   ```powershell
   Set-Location backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. Start the frontend (`http://127.0.0.1:5173`):
   ```powershell
   Set-Location frontend; npm run dev
   ```

Docker Compose (`SQLite` only):
```powershell
Copy-Item .env.example .env; docker compose up --build
```

## Laptop Camera (Live Mode)

- **Must run locally (not in Docker):** The `Laptop camera` source uses OpenCV (`CAP_DSHOW`) to open your host Windows webcam directly, which Docker containers cannot access.
- **Demo tip:** Play a bus video on your phone at full brightness in landscape orientation, hold the phone in front of the laptop camera, and avoid screen glare/reflections. Use **Camera Setup** to pick camera `0–3` and position the gate line.

## Phone Camera (Live Mode)

- **Browser Mode (No App Install):** Select **Phone camera → Phone Browser** in **Camera Setup**. Open the shown local `https://<LAN-IP>:8443/phone?key=...` link on your phone (same Wi-Fi or mobile hotspot), accept the self-signed local certificate warning once (**Advanced → Proceed**), allow camera access, and tap **Start Camera**. Over USB (`adb reverse tcp:8000 tcp:8000`), use the shown `http://localhost:8000/phone?key=...` fallback link.
- **IP Camera App Fallback:** Select **Phone IP Camera / DroidCam URL** to pull an `http://` MJPEG or `rtsp://` feed (for example Android *IP Webcam* or *DroidCam*) directly via OpenCV.
- Uses a separate normalized `[0, 1]` gate line so your saved video and laptop camera setups remain unchanged.

## Login Info

Login accounts and passwords are configured via `.env` (see `.env.example` for variable names):
- **Admin** (`ADMIN_USERNAME` / `ADMIN_PASSWORD`): views Event Log & Live Monitor, configures Camera Setup, starts/stops detection, and clears logs.
- **User** (`USER_USERNAME` / `USER_PASSWORD`): views Event Log and Live Monitor only.

## Tests

```powershell
Set-Location backend; .\.venv\Scripts\python.exe -m pytest -v
```

## Known Limitations

- Detection accuracy depends on gate camera angle, lighting, video resolution, and downloaded `yolo11n.pt` weights.
- Real CCTV RTSP streams or recorded gate `.mp4` videos must be supplied by the operator.
- CPU-only laptops process frames at lower throughput than GPU machines.
