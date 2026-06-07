"""Normalized ORM schema. All source adapters map into these tables.

Designed so true returns (TWR/IRR) can be added later without a migration:
transactions (incl. contributions/withdrawals) are captured from day one, and
position_snapshot stores point-in-time market value with original currency.
"""

from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --- Enums -------------------------------------------------------------------

class SourceType(str, enum.Enum):
    plaid = "plaid"
    csv = "csv"


class InstrumentType(str, enum.Enum):
    stock = "stock"
    fund = "fund"
    etf = "etf"
    bond = "bond"
    cash = "cash"
    other = "other"


class ClassificationDimension(str, enum.Enum):
    sector = "sector"
    cap = "cap"  # market-cap size bucket
    type = "type"  # instrument type


class ClassificationSource(str, enum.Enum):
    provider = "provider"
    manual = "manual"


class TransactionType(str, enum.Enum):
    buy = "buy"
    sell = "sell"
    contribution = "contribution"
    withdrawal = "withdrawal"
    dividend = "dividend"
    fee = "fee"
    other = "other"


# --- Tables ------------------------------------------------------------------

class User(Base):
    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Account(Base):
    __tablename__ = "account"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    institution: Mapped[str] = mapped_column(String(120))
    source_type: Mapped[SourceType] = mapped_column(Enum(SourceType))
    base_currency: Mapped[str] = mapped_column(String(3))
    # Plaid linkage (only for source_type == plaid). Token is encrypted at rest.
    plaid_item_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    encrypted_access_token: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    snapshots: Mapped[list["PositionSnapshot"]] = relationship(back_populates="account")
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="account")


class Instrument(Base):
    __tablename__ = "instrument"
    __table_args__ = (UniqueConstraint("symbol", "isin", name="uq_instrument_symbol_isin"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    isin: Mapped[str | None] = mapped_column(String(12), nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str] = mapped_column(String(3))
    instrument_type: Mapped[InstrumentType] = mapped_column(
        Enum(InstrumentType), default=InstrumentType.other
    )
    # Cached provider metadata (sector, market_cap, etc.) — may be partial/missing.
    provider_metadata: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    classifications: Mapped[list["ClassificationTag"]] = relationship(
        back_populates="instrument"
    )


class ClassificationTag(Base):
    """Sector / market-cap / type label for an instrument.

    `manual` source overrides `provider`. Both may be absent — missing
    classification is valid and bucketed as "Unclassified" downstream.
    """

    __tablename__ = "classification_tag"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "dimension", "source", name="uq_classification_unique"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    dimension: Mapped[ClassificationDimension] = mapped_column(
        Enum(ClassificationDimension)
    )
    value: Mapped[str] = mapped_column(String(120))
    source: Mapped[ClassificationSource] = mapped_column(Enum(ClassificationSource))

    instrument: Mapped["Instrument"] = relationship(back_populates="classifications")


class PositionSnapshot(Base):
    """Point-in-time holding. The value-over-time backbone.

    Stores the holding's ORIGINAL currency; conversion happens at display time.
    """

    __tablename__ = "position_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "instrument_id", "snapshot_date", name="uq_snapshot_unique"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    quantity: Mapped[float] = mapped_column(Numeric(20, 6))
    market_value: Mapped[float] = mapped_column(Numeric(20, 4))
    original_currency: Mapped[str] = mapped_column(String(3))
    snapshot_date: Mapped[date] = mapped_column(Date)

    account: Mapped["Account"] = relationship(back_populates="snapshots")
    instrument: Mapped["Instrument"] = relationship()


class Transaction(Base):
    """Captured from day one so TWR/IRR can be added later with no migration."""

    __tablename__ = "transaction"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instrument.id"), nullable=True
    )
    type: Mapped[TransactionType] = mapped_column(Enum(TransactionType))
    amount: Mapped[float] = mapped_column(Numeric(20, 4))
    currency: Mapped[str] = mapped_column(String(3))
    quantity: Mapped[float | None] = mapped_column(Numeric(20, 6), nullable=True)
    date: Mapped[date] = mapped_column(Date)
    external_id: Mapped[str | None] = mapped_column(String(120), nullable=True)

    account: Mapped["Account"] = relationship(back_populates="transactions")
    instrument: Mapped["Instrument | None"] = relationship()


class Price(Base):
    __tablename__ = "price"
    __table_args__ = (
        UniqueConstraint("instrument_id", "date", name="uq_price_unique"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    date: Mapped[date] = mapped_column(Date)
    close: Mapped[float] = mapped_column(Numeric(20, 6))
    currency: Mapped[str] = mapped_column(String(3))


class FxRate(Base):
    __tablename__ = "fx_rate"
    __table_args__ = (
        UniqueConstraint("base", "quote", "date", name="uq_fx_unique"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    rate: Mapped[float] = mapped_column(Float)
    date: Mapped[date] = mapped_column(Date)


class Benchmark(Base):
    __tablename__ = "benchmark"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    symbol: Mapped[str] = mapped_column(String(40))  # provider symbol, e.g. GSPC
    kind: Mapped[str] = mapped_column(String(40), default="index")  # index | peer
    currency: Mapped[str] = mapped_column(String(3), default="USD")


class HoldingBenchmarkMap(Base):
    """User-configurable instrument -> benchmark mapping (sensible defaults)."""

    __tablename__ = "holding_benchmark_map"
    __table_args__ = (
        UniqueConstraint("instrument_id", name="uq_holding_benchmark"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    benchmark_id: Mapped[int] = mapped_column(ForeignKey("benchmark.id"))


class TargetAllocation(Base):
    __tablename__ = "target_allocation"
    __table_args__ = (
        UniqueConstraint("dimension", "category", name="uq_target_unique"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dimension: Mapped[ClassificationDimension] = mapped_column(
        Enum(ClassificationDimension)
    )
    category: Mapped[str] = mapped_column(String(120))
    target_pct: Mapped[float] = mapped_column(Float)
