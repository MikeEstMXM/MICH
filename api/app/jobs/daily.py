"""Daily maintenance jobs, triggered by Vercel Cron.

Kept incremental and idempotent so they fit serverless duration limits:
- refresh FX rates for currency pairs in use,
- refresh end-of-day prices for instruments that have a symbol,
- carry forward a value-over-time snapshot for today.

Coverage gaps (e.g. UK OEICs missing on Twelve Data) are logged as warnings and
skipped, never fatal.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FxRate, Instrument, Price, PositionSnapshot
from app.marketdata.twelvedata import TwelveDataClient


async def refresh_fx(session: AsyncSession, base_currencies: list[str]) -> list[str]:
    client = TwelveDataClient()
    warnings: list[str] = []
    today = date.today()
    pairs = {(a, b) for a in base_currencies for b in base_currencies if a != b}
    for a, b in pairs:
        rate = client.fx_rate(a, b)
        if rate is None:
            warnings.append(f"FX {a}->{b} unavailable")
            continue
        existing = (
            await session.execute(
                select(FxRate).where(
                    FxRate.base == a, FxRate.quote == b, FxRate.date == today
                )
            )
        ).scalars().first()
        if existing:
            existing.rate = rate
        else:
            session.add(FxRate(base=a, quote=b, rate=rate, date=today))
    await session.commit()
    return warnings


async def refresh_prices(session: AsyncSession, lookback_days: int = 7) -> list[str]:
    client = TwelveDataClient()
    warnings: list[str] = []
    end = date.today()
    start = end - timedelta(days=lookback_days)
    instruments = (
        await session.execute(select(Instrument).where(Instrument.symbol.isnot(None)))
    ).scalars().all()
    for inst in instruments:
        points = client.time_series(inst.symbol, start, end)
        if not points:
            warnings.append(f"No price data for {inst.symbol}")
            continue
        for p in points:
            existing = (
                await session.execute(
                    select(Price).where(
                        Price.instrument_id == inst.id, Price.date == p.date
                    )
                )
            ).scalars().first()
            if existing:
                existing.close = p.close
            else:
                session.add(
                    Price(
                        instrument_id=inst.id,
                        date=p.date,
                        close=p.close,
                        currency=inst.currency,
                    )
                )
    await session.commit()
    return warnings


async def carry_forward_snapshot(session: AsyncSession) -> int:
    """Ensure a snapshot exists for today by carrying forward each position's most
    recent quantity/value. Plaid accounts get fresher values on next sync."""
    today = date.today()
    snaps = (await session.execute(select(PositionSnapshot))).scalars().all()
    latest: dict[tuple[int, int], PositionSnapshot] = {}
    for s in snaps:
        key = (s.account_id, s.instrument_id)
        if key not in latest or s.snapshot_date > latest[key].snapshot_date:
            latest[key] = s

    written = 0
    for s in latest.values():
        if s.snapshot_date == today:
            continue
        exists = (
            await session.execute(
                select(PositionSnapshot).where(
                    PositionSnapshot.account_id == s.account_id,
                    PositionSnapshot.instrument_id == s.instrument_id,
                    PositionSnapshot.snapshot_date == today,
                )
            )
        ).scalars().first()
        if exists:
            continue
        session.add(
            PositionSnapshot(
                account_id=s.account_id,
                instrument_id=s.instrument_id,
                quantity=s.quantity,
                market_value=s.market_value,
                original_currency=s.original_currency,
                snapshot_date=today,
            )
        )
        written += 1
    await session.commit()
    return written
