"""Read endpoints that power the dashboard: consolidated value over time,
allocation vs target, and benchmark comparison. All converted to a per-view base
currency at display time. Missing data degrades gracefully."""

from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.db import get_session
from app.core.deps import get_current_user
from app.models import (
    Benchmark,
    ClassificationDimension,
    ClassificationSource,
    ClassificationTag,
    PositionSnapshot,
    Price,
    TargetAllocation,
    User,
)
from app.services.allocation import PositionValue, compute_allocation
from app.services.benchmark import SeriesPoint, compare
from app.services.currency import MissingRateError, convert
from app.services.fx import latest_rate_map
from app.services.snapshot import ValuedPosition, consolidate_value_over_time

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


async def _converted_positions(
    session: AsyncSession, base: str
) -> tuple[list[ValuedPosition], list[str]]:
    rates = await latest_rate_map(session)
    rows = (await session.execute(select(PositionSnapshot))).scalars().all()
    out: list[ValuedPosition] = []
    warnings: list[str] = []
    for r in rows:
        try:
            value = convert(float(r.market_value), r.original_currency, base, rates)
        except MissingRateError:
            warnings.append(
                f"No FX rate {r.original_currency}->{base}; excluded a position"
            )
            continue
        out.append(ValuedPosition(snapshot_date=r.snapshot_date, base_value=value))
    return out, warnings


@router.get("/value-over-time")
async def value_over_time(
    base: str = Query(default="USD"),
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    base = base.upper()
    positions, warnings = await _converted_positions(session, base)
    series = consolidate_value_over_time(positions)
    return {
        "base_currency": base,
        "series": [{"date": p.date.isoformat(), "total": p.total} for p in series],
        "warnings": warnings,
    }


def _category_for(
    instrument, dimension: ClassificationDimension, tags: list[ClassificationTag]
) -> str | None:
    # Instrument-type dimension is intrinsic to the instrument.
    if dimension == ClassificationDimension.type:
        return instrument.instrument_type.value if instrument.instrument_type else None
    # Otherwise prefer a manual tag, then a provider tag.
    manual = next(
        (t.value for t in tags if t.dimension == dimension
         and t.source == ClassificationSource.manual),
        None,
    )
    if manual:
        return manual
    return next(
        (t.value for t in tags if t.dimension == dimension
         and t.source == ClassificationSource.provider),
        None,
    )


@router.get("/allocation")
async def allocation(
    dimension: ClassificationDimension = Query(...),
    base: str = Query(default="USD"),
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    base = base.upper()
    rates = await latest_rate_map(session)

    # Latest snapshot per (account, instrument).
    snaps = (
        await session.execute(
            select(PositionSnapshot).options(selectinload(PositionSnapshot.instrument))
        )
    ).scalars().all()
    latest: dict[tuple[int, int], PositionSnapshot] = {}
    for s in snaps:
        key = (s.account_id, s.instrument_id)
        if key not in latest or s.snapshot_date > latest[key].snapshot_date:
            latest[key] = s

    tags_by_instrument: dict[int, list[ClassificationTag]] = {}
    for t in (await session.execute(select(ClassificationTag))).scalars().all():
        tags_by_instrument.setdefault(t.instrument_id, []).append(t)

    positions: list[PositionValue] = []
    warnings: list[str] = []
    for s in latest.values():
        instrument = s.instrument
        try:
            value = convert(float(s.market_value), s.original_currency, base, rates)
        except MissingRateError:
            warnings.append(f"No FX rate for {s.original_currency}->{base}; excluded")
            continue
        category = _category_for(
            instrument, dimension, tags_by_instrument.get(s.instrument_id, [])
        )
        positions.append(PositionValue(value=value, category=category))

    targets = {
        t.category: t.target_pct
        for t in (await session.execute(
            select(TargetAllocation).where(TargetAllocation.dimension == dimension)
        )).scalars().all()
    }
    rows = compute_allocation(positions, targets)
    return {
        "dimension": dimension.value,
        "base_currency": base,
        "rows": [
            {
                "category": r.category,
                "actual_value": r.actual_value,
                "actual_pct": r.actual_pct,
                "target_pct": r.target_pct,
                "drift_pct": r.drift_pct,
            }
            for r in rows
        ],
        "warnings": warnings,
    }


@router.get("/benchmark")
async def portfolio_vs_benchmark(
    benchmark_id: int = Query(...),
    base: str = Query(default="USD"),
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    base = base.upper()
    bench = await session.get(Benchmark, benchmark_id)
    if not bench:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Benchmark not found")

    positions, warnings = await _converted_positions(session, base)
    portfolio_series = [
        SeriesPoint(p.date, p.total) for p in consolidate_value_over_time(positions)
    ]

    # Benchmark price series for the same instrument symbol (stored as a Price row
    # keyed by a synthetic instrument is out of scope; here we read benchmark prices
    # if they have been loaded into Price under a matching instrument). For v1 we
    # look up Price rows by benchmark currency-agnostic close.
    bench_prices = (
        await session.execute(
            select(Price).where(Price.instrument_id == benchmark_id).order_by(Price.date)
        )
    ).scalars().all()
    benchmark_series = [SeriesPoint(p.date, float(p.close)) for p in bench_prices]

    result = compare(portfolio_series, benchmark_series)
    if not benchmark_series:
        warnings.append("No benchmark price history loaded yet")
    return {
        "base_currency": base,
        "benchmark": {"id": bench.id, "name": bench.name, "symbol": bench.symbol},
        "dates": [d.isoformat() for d in result.dates],
        "portfolio": result.portfolio,
        "benchmark_series": result.benchmark,
        "portfolio_return_pct": result.portfolio_return_pct,
        "benchmark_return_pct": result.benchmark_return_pct,
        "excess_return_pct": result.excess_return_pct,
        "caveat": result.caveat,
        "warnings": warnings,
    }
