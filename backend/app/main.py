from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from app import database as db_module
from app.config import BACKEND_DIR, settings
from app.routers import auth, backups, cameras, events, live, phone, preferences
from app.services.preferences import clean_snapshots
from app.seed import get_seed_accounts
from app.services.phone_ssl import phone_https_server
from app.services.video_processor import camera_runner, live_runner, phone_runner, preload_recorded_detector


async def _cleanup_loop():
    while True:
        await asyncio.to_thread(clean_snapshots)
        await asyncio.sleep(86400)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.data_path.mkdir(parents=True, exist_ok=True)
    settings.uploads_path.mkdir(parents=True, exist_ok=True)
    settings.snapshots_path.mkdir(parents=True, exist_ok=True)
    settings.certs_path.mkdir(parents=True, exist_ok=True)
    settings.models_path.mkdir(parents=True, exist_ok=True)

    db_module.ensure_bus_events_schema(db_module.engine)
    if settings.APP_ENV == "production":
        required = {"ADMIN_PASSWORD", "USER_PASSWORD", "JWT_SECRET_KEY"}
        if (not required.issubset(settings.model_fields_set)
                or len(settings.JWT_SECRET_KEY) < 32
                or any(getattr(settings, key).startswith("change-") for key in required)
                or min(len(settings.USER_PASSWORD), len(settings.ADMIN_PASSWORD)) < 10):
            raise RuntimeError("Set strong account passwords and a random JWT key in .env before production.")
    cleanup = asyncio.create_task(_cleanup_loop())
    # Warm bcrypt seed accounts from .env
    get_seed_accounts()
    if settings.APP_ENV != "test" and settings.yolo_weights_path.is_file():
        preload_recorded_detector()
    if settings.APP_ENV != "test" and settings.PHONE_HTTPS_ENABLED:
        phone_https_server.start(handset, settings.certs_path, settings.PHONE_HTTPS_PORT)
    try:
        yield
    finally:
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup
        phone_runner.stop()
        phone_runner.stop_preview()
        live_runner.stop()
        live_runner.stop_preview()
        camera_runner.stop()
        phone_https_server.stop()
        db_module.engine.dispose()


# The only service exposed to other devices on the LAN is the paired camera.
handset = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
handset.add_api_route("/phone", phone.phone_camera_page, methods=["GET"])
handset.add_api_route("/api/phone/frame", phone.upload_phone_frame, methods=["POST"])

app = FastAPI(
    title="GateScribe · Bus Entry/Exit API",
    version="2.0.0",
    description="Minimal gate bus detection (YOLO11 + ByteTrack) and entry/exit time logger.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(_request: Request, exc: SQLAlchemyError):
    return JSONResponse(
        status_code=500,
        content={
            "detail": "Database operation failed safely. Please retry.",
            "error_type": exc.__class__.__name__,
        },
    )


@app.get("/api/gatescribe.svg", include_in_schema=False)
@handset.get("/api/gatescribe.svg", include_in_schema=False)
def brand_mark():
    return FileResponse(BACKEND_DIR / "app" / "gatescribe.svg", media_type="image/svg+xml")


app.include_router(auth.router)
app.include_router(preferences.router)
app.include_router(backups.router)
app.include_router(events.router)
app.include_router(cameras.router)
app.include_router(live.router)
app.include_router(phone.router)


@app.get("/api/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "timezone": settings.TIMEZONE,
    }


# A local build needs just one process. Docker serves the same build via nginx.
web = BACKEND_DIR.parent / "frontend" / "dist"
if (web / "index.html").is_file():
    def dashboard():
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})

    for page in ("/", "/live", "/camera", "/register", "/reports", "/settings"):
        app.add_api_route(page, dashboard, methods=["GET"], include_in_schema=False)
    app.mount("/", StaticFiles(directory=web), name="dashboard")
