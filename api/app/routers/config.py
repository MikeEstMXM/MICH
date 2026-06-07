"""User-configurable settings: target allocations, manual classification tags,
benchmarks, and the holding->benchmark mapping (sensible defaults, never hardcoded)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import get_current_user
from app.models import (
    Benchmark,
    ClassificationSource,
    ClassificationTag,
    HoldingBenchmarkMap,
    TargetAllocation,
    User,
)
from app.schemas import BenchmarkMapIn, ManualClassification, TargetAllocationIn

router = APIRouter(prefix="/config", tags=["config"])


@router.get("/targets")
async def list_targets(
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (await session.execute(select(TargetAllocation))).scalars().all()
    return [
        {"dimension": r.dimension.value, "category": r.category, "target_pct": r.target_pct}
        for r in rows
    ]


@router.put("/targets")
async def set_target(
    body: TargetAllocationIn,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    existing = (
        await session.execute(
            select(TargetAllocation).where(
                TargetAllocation.dimension == body.dimension,
                TargetAllocation.category == body.category,
            )
        )
    ).scalars().first()
    if existing:
        existing.target_pct = body.target_pct
    else:
        session.add(
            TargetAllocation(
                dimension=body.dimension,
                category=body.category,
                target_pct=body.target_pct,
            )
        )
    await session.commit()
    return {"ok": True}


@router.put("/classification")
async def set_manual_classification(
    body: ManualClassification,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    existing = (
        await session.execute(
            select(ClassificationTag).where(
                ClassificationTag.instrument_id == body.instrument_id,
                ClassificationTag.dimension == body.dimension,
                ClassificationTag.source == ClassificationSource.manual,
            )
        )
    ).scalars().first()
    if existing:
        existing.value = body.value
    else:
        session.add(
            ClassificationTag(
                instrument_id=body.instrument_id,
                dimension=body.dimension,
                value=body.value,
                source=ClassificationSource.manual,
            )
        )
    await session.commit()
    return {"ok": True}


@router.get("/benchmarks")
async def list_benchmarks(
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (await session.execute(select(Benchmark))).scalars().all()
    return [
        {"id": r.id, "name": r.name, "symbol": r.symbol, "kind": r.kind, "currency": r.currency}
        for r in rows
    ]


@router.put("/benchmark-map")
async def set_benchmark_map(
    body: BenchmarkMapIn,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    existing = (
        await session.execute(
            select(HoldingBenchmarkMap).where(
                HoldingBenchmarkMap.instrument_id == body.instrument_id
            )
        )
    ).scalars().first()
    if existing:
        existing.benchmark_id = body.benchmark_id
    else:
        session.add(
            HoldingBenchmarkMap(
                instrument_id=body.instrument_id, benchmark_id=body.benchmark_id
            )
        )
    await session.commit()
    return {"ok": True}
