"""Build an in-memory RateMap from stored FX rates for display-time conversion."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FxRate
from app.services.currency import RateMap


async def latest_rate_map(session: AsyncSession) -> RateMap:
    """Most-recent rate for each (base, quote) pair. Good enough for v1 display."""
    rows = (
        await session.execute(select(FxRate).order_by(FxRate.date.asc()))
    ).scalars().all()
    rates: RateMap = {}
    for r in rows:  # ascending date => last write wins = most recent
        rates[(r.base.upper(), r.quote.upper())] = r.rate
    return rates
