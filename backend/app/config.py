from __future__ import annotations

from pathlib import Path
import secrets
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parent.parent
DEMO_PATH = BACKEND_DIR / "demo" / "sistec-campus.mp4"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    TIMEZONE: str = "Asia/Kolkata"
    APP_ENV: str = "development"

    JWT_SECRET_KEY: str = secrets.token_urlsafe(48)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = secrets.token_urlsafe(15)
    USER_USERNAME: str = "user"
    USER_PASSWORD: str = secrets.token_urlsafe(15)

    DATABASE_URL: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'bus_monitor.db').as_posix()}"

    DATA_DIR: str = str(BACKEND_DIR / "data")
    MODELS_DIR: str = str(BACKEND_DIR / "models")
    MAX_UPLOAD_MB: int = 250

    YOLO_MODEL_PATH: str = str(BACKEND_DIR / "models" / "yolo11n.pt")
    DETECTION_CONF_THRESHOLD: float = 0.35
    FRAME_STRIDE: int = 2
    TRACK_BUFFER_FRAMES: int = 30
    LINE_HYSTERESIS_MARGIN: float = 0.025
    DUPLICATE_EVENT_COOLDOWN_SEC: int = 30
    LIVE_MAX_WIDTH: int = 640
    LIVE_TARGET_FPS: int = 12
    LIVE_CONF_THRESHOLD: float = 0.35
    PHONE_HTTPS_ENABLED: bool = True
    PHONE_HTTPS_PORT: int = 8443
    DASHBOARD_PORT: int = 8000
    PHONE_NO_FRAME_TIMEOUT_SEC: float = 5.0

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def data_path(self) -> Path:
        path = Path(self.DATA_DIR)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()

    @property
    def uploads_path(self) -> Path:
        return self.data_path / "uploads"

    @property
    def snapshots_path(self) -> Path:
        return self.data_path / "snapshots"

    @property
    def certs_path(self) -> Path:
        return self.data_path / "certs"

    @property
    def camera_config_path(self) -> Path:
        return self.data_path / "camera_config.json"

    @property
    def models_path(self) -> Path:
        path = Path(self.MODELS_DIR)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()

    @property
    def yolo_weights_path(self) -> Path:
        path = Path(self.YOLO_MODEL_PATH)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()


settings = Settings()
