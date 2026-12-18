from fastapi import APIRouter, Depends
from app.config import settings
from app.security import require_admin, require_user_or_admin
from app.services.preferences import Preferences, current, save, clean_snapshots

router = APIRouter(prefix="/api/settings", tags=["Guard room"])


@router.get("", dependencies=[Depends(require_user_or_admin)])
def get_settings():
    return {**current().model_dump(), "timezone": settings.TIMEZONE}


@router.put("", dependencies=[Depends(require_admin)])
def update_settings(prefs: Preferences):
    save(prefs)
    clean_snapshots()
    return get_settings()
