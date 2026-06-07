"""Persist normalized DTOs (from any adapter) into the DB.

Upserts instruments by (symbol, isin), writes point-in-time position snapshots,
and records transactions. Idempotent on (account, instrument, snapshot_date) and
on transaction external_id so re-running an import or a daily job is safe.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.base import IngestResult, NormalizedInstrument
from app.models import (
    Instrument,
    PositionSnapshot,
    Transaction,
)


async def _get_or_create_instrument(
    session: AsyncSession, ni: NormalizedInstrument
) -> Instrument:
    stmt = select(Instrument)
    if ni.isin:
        stmt = stmt.where(Instrument.isin == ni.isin)
    elif ni.symbol:
        stmt = stmt.where(Instrument.symbol == ni.symbol)
    else:
        stmt = stmt.where(Instrument.name == ni.name)
    existing = (await session.execute(stmt)).scalars().first()
    if existing:
        return existing

    instrument = Instrument(
        symbol=ni.symbol,
        isin=ni.isin,
        name=ni.name,
        currency=ni.currency,
        instrument_type=ni.instrument_type,
    )
    session.add(instrument)
    await session.flush()
    return instrument


async def persist(session: AsyncSession, account_id: int, result: IngestResult) -> dict:
    """Persist holdings + transactions for an account. Returns a small summary."""
    holdings_written = 0
    for h in result.holdings:
        instrument = await _get_or_create_instrument(session, h.instrument)
        existing = (
            await session.execute(
                select(PositionSnapshot).where(
                    PositionSnapshot.account_id == account_id,
                    PositionSnapshot.instrument_id == instrument.id,
                    PositionSnapshot.snapshot_date == h.as_of,
                )
            )
        ).scalars().first()
        if existing:
            existing.quantity = h.quantity
            existing.market_value = h.market_value
            existing.original_currency = h.original_currency
        else:
            session.add(
                PositionSnapshot(
                    account_id=account_id,
                    instrument_id=instrument.id,
                    quantity=h.quantity,
                    market_value=h.market_value,
                    original_currency=h.original_currency,
                    snapshot_date=h.as_of,
                )
            )
        holdings_written += 1

    txns_written = 0
    for t in result.transactions:
        if t.external_id:
            dup = (
                await session.execute(
                    select(Transaction).where(Transaction.external_id == t.external_id)
                )
            ).scalars().first()
            if dup:
                continue
        instrument_id = None
        if t.instrument is not None:
            instrument = await _get_or_create_instrument(session, t.instrument)
            instrument_id = instrument.id
        session.add(
            Transaction(
                account_id=account_id,
                instrument_id=instrument_id,
                type=t.type,
                amount=t.amount,
                currency=t.currency,
                quantity=t.quantity,
                date=t.date,
                external_id=t.external_id,
            )
        )
        txns_written += 1

    await session.commit()
    return {
        "holdings": holdings_written,
        "transactions": txns_written,
        "warnings": result.warnings,
    }
