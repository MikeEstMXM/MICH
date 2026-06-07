"""Cron-triggered job endpoint. Protected by a shared secret header so only
Vercel Cron (configured with the same secret) can invoke it."""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.jobs.daily import carry_forward_snapshot, refresh_fx, refresh_prices
from app.models import Account

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _require_cron_secret(authorization: str | None = Header(default=None)) -> None:
    # Vercel Cron issues a GET with `Authorization: Bearer $CRON_SECRET`.
    expected = os.environ.get("CRON_SECRET")
    if not expected or authorization != f"Bearer {expected}":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid cron secret")


@router.get("/daily", dependencies=[Depends(_require_cron_secret)])
async def run_daily(session: AsyncSession = Depends(get_session)):
    currencies = sorted(
        {
            a.base_currency.upper()
            for a in (await session.execute(select(Account))).scalars().all()
        }
        | {"USD", "GBP"}
    )
    fx_warnings = await refresh_fx(session, currencies)
    price_warnings = await refresh_prices(session)
    written = await carry_forward_snapshot(session)
    return {
        "snapshots_written": written,
        "warnings": fx_warnings + price_warnings,
    }
