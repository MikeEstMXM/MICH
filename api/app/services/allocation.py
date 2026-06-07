"""Allocation analysis: actual allocation per risk dimension and drift vs target.

Operates on already-converted (base-currency) position values, so it is pure and
fully unit-testable. Holdings with no classification for a dimension are bucketed
as "Unclassified" — missing data degrades gracefully rather than failing.
"""

from __future__ import annotations

from dataclasses import dataclass

UNCLASSIFIED = "Unclassified"


@dataclass(frozen=True)
class PositionValue:
    """A position's base-currency value plus its category for one dimension."""

    value: float
    category: str | None  # None -> Unclassified


@dataclass(frozen=True)
class AllocationRow:
    category: str
    actual_value: float
    actual_pct: float
    target_pct: float | None
    drift_pct: float | None  # actual_pct - target_pct


def compute_allocation(
    positions: list[PositionValue],
    targets: dict[str, float] | None = None,
) -> list[AllocationRow]:
    """Return one row per category (union of actual + target categories)."""
    targets = targets or {}
    total = sum(p.value for p in positions)

    actual: dict[str, float] = {}
    for p in positions:
        category = p.category or UNCLASSIFIED
        actual[category] = actual.get(category, 0.0) + p.value

    categories = sorted(set(actual) | set(targets))
    rows: list[AllocationRow] = []
    for category in categories:
        actual_value = actual.get(category, 0.0)
        actual_pct = (actual_value / total * 100.0) if total else 0.0
        target_pct = targets.get(category)
        drift = (actual_pct - target_pct) if target_pct is not None else None
        rows.append(
            AllocationRow(
                category=category,
                actual_value=actual_value,
                actual_pct=actual_pct,
                target_pct=target_pct,
                drift_pct=drift,
            )
        )
    return rows
