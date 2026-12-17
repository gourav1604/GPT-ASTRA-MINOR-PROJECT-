from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlparse, urlunparse

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.schemas import UserOut


bearer_scheme = HTTPBearer(auto_error=False)
_CONTROL_CHARS_RE = re.compile(r"[\r\n\x00\t]")


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(username: str, role: str, expires_minutes: Optional[int] = None) -> str:
    expire_delta = timedelta(minutes=expires_minutes or settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    now = datetime.now(timezone.utc)
    payload = {
        "sub": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + expire_delta).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _user_from_jwt(raw_token: str) -> UserOut:
    payload = decode_access_token(raw_token)
    username = payload.get("sub")
    role = payload.get("role")
    if not username or role not in ("admin", "user"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed auth token.")
    return UserOut(username=username, role=role)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> UserOut:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _user_from_jwt(credentials.credentials)


def get_stream_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    token: Optional[str] = Query(default=None),
) -> UserOut:
    if credentials is not None and credentials.scheme.lower() == "bearer":
        return _user_from_jwt(credentials.credentials)
    if token:
        return _user_from_jwt(token)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Please sign in.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_user_or_admin(current_user: UserOut = Depends(get_current_user)) -> UserOut:
    if current_user.role not in ("admin", "user"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: valid role required.",
        )
    return current_user


def require_admin(current_user: UserOut = Depends(get_current_user)) -> UserOut:
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: admin privileges required for this action.",
        )
    return current_user


def validate_camera_stream_url(
    raw_url: str,
    allowed_schemes: tuple[str, ...] = ("http", "https", "rtsp", "rtsps"),
) -> str:
    """Validate a camera stream URL and reject unsafe schemes or control characters."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("Stream URL cannot be empty.")
    if _CONTROL_CHARS_RE.search(cleaned):
        raise ValueError("Stream URL contains invalid control characters.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in allowed_schemes:
        allowed_txt = ", ".join(f"{s}://" for s in allowed_schemes)
        raise ValueError(f"Stream URL must start with one of: {allowed_txt}.")
    if not parsed.hostname:
        raise ValueError("Stream URL must include a valid camera hostname or IP address.")
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise ValueError("Stream URL port must be between 1 and 65535.")
    return cleaned


def validate_rtsp_url(raw_url: str) -> str:
    """Validate an RTSP/RTSPS URL and reject unsafe schemes or control characters."""
    return validate_camera_stream_url(raw_url, allowed_schemes=("rtsp", "rtsps"))


def mask_rtsp_url(uri: Optional[str]) -> Optional[str]:
    """Redact credentials from RTSP or HTTP camera stream URLs for UI and logs."""
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme.lower() in ("rtsp", "rtsps", "http", "https"):
        host_part = parsed.hostname or ""
        if parsed.port:
            host_part = f"{host_part}:{parsed.port}"
        if parsed.username:
            netloc = f"{parsed.username}:****@{host_part}"
        elif parsed.password:
            netloc = f"****@{host_part}"
        else:
            netloc = host_part
        return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, ""))
    return uri
