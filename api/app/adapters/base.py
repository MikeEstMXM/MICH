"""Pluggable source-adapter contract.

Every data source (Plaid, CSV, future institutions) maps its raw shape into these
normalized DTOs. The rest of the app consumes ONLY these DTOs, so a new account
slots in by adding an adapter — no core changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.models import InstrumentType, TransactionType


@dataclass(frozen=True)
class NormalizedInstrument:
    name: str
    currency: str
    symbol: str | None = None
    isin: str | None = None
    instrument_type: InstrumentType = InstrumentType.other


@dataclass(frozen=True)
class NormalizedHolding:
    instrument: NormalizedInstrument
    quantity: float
    market_value: float
    original_currency: str
    as_of: date


@dataclass(frozen=True)
class NormalizedTransaction:
    type: TransactionType
    amount: float
    currency: str
    date: date
    instrument: NormalizedInstrument | None = None
    quantity: float | None = None
    external_id: str | None = None


@dataclass(frozen=True)
class NormalizedBalance:
    currency: str
    amount: float
    as_of: date


@dataclass
class IngestResult:
    holdings: list[NormalizedHolding] = field(default_factory=list)
    transactions: list[NormalizedTransaction] = field(default_factory=list)
    balances: list[NormalizedBalance] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class SourceAdapter(Protocol):
    """Contract implemented by every ingestion source."""

    source_name: str

    def fetch(self) -> IngestResult:  # pragma: no cover - protocol
        ...
