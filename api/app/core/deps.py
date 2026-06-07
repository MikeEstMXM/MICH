"""Shared FastAPI dependencies (auth)."""

from __future__ import annotations

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import decode_access_token
from app.models import User

SESSION_COOKIE = "mich_session"


async def get_current_user(
    mich_session: str | None = Cookie(default=None),
    session: AsyncSession = Depends(get_session),
) -> User:
    if not mich_session:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    email = decode_access_token(mich_session)
    if not email:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired session")
    user = (
        await session.execute(select(User).where(User.email == email))
    ).scalars().first()
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")
    return user
