# GateScribe · SISTec guard room

GateScribe records buses that cross one virtual line at the campus entrance. Every crossing has a direction, local date, time to the second and an annotated JPEG when storage is available. The laptop runs the detector and stores the register locally. The project has no bus routes, location tracking, number plate recognition or bus identity database.

## Run on the guard-room laptop

Use 64-bit Python 3.13, Node.js 22 with npm and OpenSSL (included in Git for Windows). Extract the project into a writable directory. Double-click **Start-GateScribe.cmd** on Windows or run this command from the project root.

```sh
python scripts/start.py
```

The first run needs internet for Python and frontend dependencies and any missing model weights. Allow time for PyTorch to install. The launcher creates a private `.env` once, sets up `backend/.venv`, verifies the YOLO11n checksum, builds the UI and starts FastAPI. Keep the terminal open. Press Ctrl+C to stop.

1. Open [GateScribe on this laptop](http://127.0.0.1:8123).
2. Open the generated `.env` file in a text editor. Use `ADMIN_USERNAME` and `ADMIN_PASSWORD` without the quotes. Administrators configure and run the camera, correct records and manage backups.
3. The `USER_USERNAME` and `USER_PASSWORD` account can monitor an active camera, view records and export reports. Keep passwords, keys and camera links private. An existing `.env` is preserved. Replace all example secrets before using an older configuration.

## Present the demo

**Live Monitor → Gate preview** shows the rear of each bus. The **IN** view looks from outside the gate into campus as the bus enters. The **OUT** view looks from inside campus as the bus leaves. The local **Bus preview** uses simulated scenes based on campus photos. **Gate photos** shows the original entrance, exit and side views. Select an image to enlarge it, use the arrow keys to browse and press Escape to close. The preview never changes camera calibration or creates register entries. The demo dashboard also lets you switch from the preview to the latest saved snapshot when available.

**Live Monitor → Demo video → Start demo** runs the included recording when available. If a video was already selected, use **Start detection**. The monitor shows detected buses, the crossing line, current progress, the most recent event and its snapshot. Pause and resume keep the same session. Restart creates a new run and adds its crossings to the demo register.

The public repository contains code only. Use **Camera Setup → Demo video → Upload video** for your own MP4, AVI, MOV or MKV file (default maximum 250 MB). For a local installation with the optional media, place the files below before building. These paths are ignored by Git.

| Local file | Purpose |
| --- | --- |
| `backend/demo/sistec-campus.mp4` | Enables the calibrated SISTec recording |
| `frontend/public/sistec-gate/entry.webp`, `exit.webp` | Simulated rear views of buses entering and leaving campus |
| `frontend/public/sistec-gate/in.jpg`, `out.jpg`, `side.jpg` | Three original gate photos |

Without the two simulated scenes, the preview uses direction diagrams. The photo tab appears only when all three originals are available. The frontend build includes local media from `frontend/public`. Keep builds containing these images on the guard-room computer.

**Load SISTec demo** restores the preset line for the supplied recording. Its camera looks outward from inside campus. The line runs from (20%, 40%) to (60%, 40%) with the inside point at (40%, 75%). A physical gate is optional. With the supplied recording and preset, the tested sequence was Entry, Entry, Exit, Entry. A bus already across the line on the first frame has no observed crossing. These results come from detection and tracking.

Both built-in and uploaded videos play at recording speed. The preview follows frame timestamps and displays up to 30 FPS. A background worker analyzes the recording in order, keeping the configured sampling rate or sampling more often on low-FPS clips. Source FPS describes the file. Detection FPS describes the number of tracked samples per second of footage. Interpolated boxes are for display only. Crossings and snapshots use the original analyzed frames.

The model starts warming up when the server starts. Starting immediately can take a few seconds. Replays can reuse predictions for up to 4,096 identical frames in memory. Each run still tracks buses and evaluates the current line independently. On a busy computer the preview can skip late frames and run ahead of analysis. Leave **Finishing detection** running until **Completed** to include the last crossings. Stop cancels pending analysis.

Set **Recording start** and save the setup to reproduce an original recording time. Blank uses playback start. Pausing or running slowly does not change the timestamps, which use the video offset. Use the register date filter for historical recordings.

## Use a phone

1. Connect phone and laptop to the same trusted Wi-Fi or hotspot. Open **Camera Setup → Phone camera → Phone browser**. Select the laptop's current network address if several appear. If necessary, allow the phone HTTPS port (default 8543) on the private network.
2. Scan the private QR code. Check that the host and port match Camera Setup. The laptop creates a self-signed HTTPS certificate. If the browser cannot use this local certificate, use the USB or IP camera option below. Never share the pairing link. **New pairing code** invalidates old links.
3. Allow camera access, tap **Start Camera**, keep the phone steady in landscape and leave its screen on. The laptop preview should show the road. Keep the whole crossing visible before and after the line.
4. Drag both blue endpoints across the lane. Put the green point on the side **inside campus**. For a camera outside looking in, entry usually goes away from the camera. Use **Flip direction** when needed. Phone calibration is stored separately from video calibration.
5. Choose **Save and open monitor → Start detection** on the laptop. The phone sends JPEG frames over HTTPS. After a browser connection gap, detection resumes with fresh tracks. A crossing entirely missed during the gap cannot be recovered.
6. Stop detection on the laptop and stop the camera on the phone when finished.

**USB fallback** on Android uses the command and localhost link under **Manual pairing and USB** with an authorized ADB connection. **IP camera app** accepts a trusted HTTP MJPEG or RTSP stream. Test the connection, save and preview it before starting. A local laptop webcam and RTSP camera are also supported. Run one detection source at a time.

## Register and reports

- Switch between **Demo mode** (recordings) and **Live data** (cameras). **Settings → Reset demo** removes only recorded-video events and their snapshots after monitoring stops. Existing records from an older database without source metadata are treated as live.
- **Inside now** estimates the non-negative cumulative balance of entries and exits, including previous days. It depends on the opening balance and complete coverage. Repeat crossings are separate events.
- Open **Event Register** to inspect a snapshot, filter dates and directions, or correct an event with a reason. Administrators can exclude a false detection and review the correction history. The original snapshot stays unchanged.
- **Reports** supports daily, weekly, monthly and custom ranges. Export CSV or Excel, or use **Print / PDF**. The default entry window is 08:45–09:35 inclusive in Asia/Kolkata. Reports use the current window. Exits have no punctuality grade.
- **Settings → Backup ZIP** includes both registers, available snapshots and correction history. Restore merges missing events and skips duplicates. Keep backups private. The default archive limit is 250 MB. Snapshot retention defaults to 0 (keep indefinitely). A positive value removes expired images while preserving the event rows.
- SQLite, saved camera configuration, uploaded recordings, local certificates and snapshots live under `backend/data`. Protect this folder. The register backup excludes passwords, camera configuration and uploaded videos.

## Development and tests

The frontend uses React, TypeScript and Vite. The backend uses FastAPI, SQLite, YOLO11n (COCO bus class) and ByteTrack. The crossing test follows the bottom centre of a tracked box across the bounded line and ignores small movements within a margin. Lighting, occlusion, frame rate, camera movement and incorrect calibration affect accuracy. Check results with actual buses before relying on the system at a gate.

After local setup, run these checks in PowerShell from the project root.

```powershell
npm.cmd --prefix frontend run build
Set-Location backend
.\.venv\Scripts\python.exe -m pytest -q
```

With the optional clip and model installed, set `$env:GATESCRIBE_TEST_DEMO="1"` before pytest to include the real inference regression. For hot reload, run the API from `backend` on port 8000 and `npm run dev` from `frontend` on port 5173. Use a single API worker.

For Docker, run `python scripts/setup_env.py`, `python scripts/download_models.py` and `docker compose up --build` from the project root. Open http://127.0.0.1:8080. Docker can report an internal container address for the phone. Use the laptop's LAN address with the mapped HTTPS port or run the local launcher for direct webcam access and LAN pairing.
