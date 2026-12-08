from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.schemas import LoginRequest, TokenResponse, UserOut
from app.security import create_access_token, get_current_user
from app.seed import authenticate_seed_user


router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest) -> TokenResponse:
    account = authenticate_seed_user(payload.username, payload.password)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = create_access_token(account.username, account.role)
    return TokenResponse(
        access_token=token,
        user=UserOut(username=account.username, role=account.role),  # type: ignore[arg-type]
    )


@router.get("/me", response_model=UserOut)
def get_me(current_user: UserOut = Depends(get_current_user)) -> UserOut:
    return current_user
