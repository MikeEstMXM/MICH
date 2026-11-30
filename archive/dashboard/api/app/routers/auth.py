"""Single-user auth: login sets an httpOnly JWT cookie; logout clears it."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_session
from app.core.deps import SESSION_COOKIE, get_current_user
from app.core.security import create_access_token, verify_password
from app.models import User
from app.schemas import LoginRequest

router = APIRouter(prefix="/auth", tags=["auth"])
_settings = get_settings()


@router.post("/login")
async def login(
    body: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    user = (
        await session.execute(select(User).where(User.email == body.email))
    ).scalars().first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")

    token = create_access_token(user.email)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=_settings.plaid_env != "sandbox",
        samesite="lax",
        max_age=_settings.jwt_expire_minutes * 60,
    )
    return {"email": user.email}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/me")
async def me(user: User = Depends(get_current_user)):
    return {"email": user.email}
