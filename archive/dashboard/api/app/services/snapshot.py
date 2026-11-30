"""Consolidated portfolio value over time across all accounts.

Pure aggregation helpers (DB-free) so the consolidation logic is testable. Each
input value is assumed already converted to the chosen base currency.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ValuedPosition:
    snapshot_date: date
    base_value: float  # value already converted to the reporting base currency


@dataclass(frozen=True)
class TotalPoint:
    date: date
    total: float


def consolidate_value_over_time(positions: list[ValuedPosition]) -> list[TotalPoint]:
    """Sum base-currency position values by snapshot date, ascending by date."""
    totals: dict[date, float] = {}
    for p in positions:
        totals[p.snapshot_date] = totals.get(p.snapshot_date, 0.0) + p.base_value
    return [TotalPoint(d, totals[d]) for d in sorted(totals)]
