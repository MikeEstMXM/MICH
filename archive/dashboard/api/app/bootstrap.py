"""First-run bootstrap: create tables (dev), seed the single user and a set of
default broad-market benchmarks. Idempotent."""

from __future__ import annotations

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import Base, SessionLocal, engine
from app.core.security import hash_password
from app.models import Benchmark, User

DEFAULT_BENCHMARKS = [
    {"name": "S&P 500", "symbol": "SPX", "currency": "USD"},
    {"name": "FTSE 100", "symbol": "UKX", "currency": "GBP"},
    {"name": "Bloomberg Global Aggregate Bond", "symbol": "AGG", "currency": "USD"},
]


async def create_tables() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def seed() -> None:
    settings = get_settings()
    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.email == settings.auth_email))
        ).scalars().first()
        if not user:
            session.add(
                User(
                    email=settings.auth_email,
                    password_hash=hash_password(settings.auth_password),
                )
            )
        for b in DEFAULT_BENCHMARKS:
            exists = (
                await session.execute(
                    select(Benchmark).where(Benchmark.symbol == b["symbol"])
                )
            ).scalars().first()
            if not exists:
                session.add(Benchmark(name=b["name"], symbol=b["symbol"], currency=b["currency"]))
        await session.commit()
