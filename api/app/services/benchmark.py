"""Benchmarking math (portfolio-level and per-holding).

V1 is APPROXIMATE: contributions/withdrawals are not netted out (no TWR/IRR yet),
so portfolio-vs-index comparisons are distorted by cash flows. Callers must
surface `CASH_FLOW_CAVEAT` in the UI. Both series are rebased to 100 at the first
common date so they can be compared on one axis.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

CASH_FLOW_CAVEAT = (
    "Approximate: contributions and withdrawals are not yet netted out, so this "
    "comparison is distorted by cash flows. True time-/money-weighted returns come "
    "later."
)


@dataclass(frozen=True)
class SeriesPoint:
    date: date
    value: float


@dataclass(frozen=True)
class RebasedComparison:
    dates: list[date]
    portfolio: list[float]  # rebased to 100
    benchmark: list[float]  # rebased to 100
    portfolio_return_pct: float | None
    benchmark_return_pct: float | None
    excess_return_pct: float | None
    caveat: str = CASH_FLOW_CAVEAT


def _to_map(series: list[SeriesPoint]) -> dict[date, float]:
    return {p.date: p.value for p in series}


def rebase_to_100(series: list[SeriesPoint], base_value: float) -> list[float]:
    if not base_value:
        return [0.0 for _ in series]
    return [p.value / base_value * 100.0 for p in series]


def compare(
    portfolio: list[SeriesPoint],
    benchmark: list[SeriesPoint],
) -> RebasedComparison:
    """Align on common dates, rebase both to 100, and compute returns + excess."""
    p_map, b_map = _to_map(portfolio), _to_map(benchmark)
    common = sorted(set(p_map) & set(b_map))
    if not common:
        return RebasedComparison([], [], [], None, None, None)

    p_aligned = [SeriesPoint(d, p_map[d]) for d in common]
    b_aligned = [SeriesPoint(d, b_map[d]) for d in common]

    p_rebased = rebase_to_100(p_aligned, p_aligned[0].value)
    b_rebased = rebase_to_100(b_aligned, b_aligned[0].value)

    p_return = p_rebased[-1] - 100.0 if p_rebased else None
    b_return = b_rebased[-1] - 100.0 if b_rebased else None
    excess = (
        p_return - b_return if p_return is not None and b_return is not None else None
    )

    return RebasedComparison(
        dates=common,
        portfolio=p_rebased,
        benchmark=b_rebased,
        portfolio_return_pct=p_return,
        benchmark_return_pct=b_return,
        excess_return_pct=excess,
    )
