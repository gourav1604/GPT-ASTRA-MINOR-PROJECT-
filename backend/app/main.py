from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app import database as db_module
from app.config import settings
from app.routers import auth, cameras, events, live, phone
from app.seed import get_seed_accounts
from app.services.phone_ssl import phone_https_server
from app.services.video_processor import camera_runner, live_runner, phone_runner


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.data_path.mkdir(parents=True, exist_ok=True)
    settings.uploads_path.mkdir(parents=True, exist_ok=True)
    settings.snapshots_path.mkdir(parents=True, exist_ok=True)
    settings.certs_path.mkdir(parents=True, exist_ok=True)
    settings.models_path.mkdir(parents=True, exist_ok=True)

    db_module.ensure_bus_events_schema(db_module.engine)
    # Warm bcrypt seed accounts from .env
    get_seed_accounts()
    if settings.APP_ENV != "test" and settings.PHONE_HTTPS_ENABLED:
        phone_https_server.start(_app, settings.certs_path, settings.PHONE_HTTPS_PORT)
    try:
        yield
    finally:
        phone_runner.stop()
        phone_runner.stop_preview()
        live_runner.stop()
        live_runner.stop_preview()
        camera_runner.stop()
        phone_https_server.stop()


app = FastAPI(
    title="Bus Entry/Exit Time Logger API",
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


app.include_router(auth.router)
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
