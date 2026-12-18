from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from app.config import settings

from app.schemas import LoginRequest, TokenResponse, UserOut
from app.security import create_access_token, get_current_user
from app.seed import authenticate_seed_user


router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, response: Response) -> TokenResponse:
    account = authenticate_seed_user(payload.username, payload.password)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = create_access_token(account.username, account.role)
    response.set_cookie("astra_session", token, max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                        httponly=True, secure=request.url.scheme == "https", samesite="strict", path="/api")
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=token,
        user=UserOut(username=account.username, role=account.role),  # type: ignore[arg-type]
    )


@router.get("/me", response_model=UserOut)
def get_me(current_user: UserOut = Depends(get_current_user)) -> UserOut:
    return current_user


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie("astra_session", path="/api", httponly=True, samesite="strict")
    return {"ok": True}
