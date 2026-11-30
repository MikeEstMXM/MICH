from datetime import date

import pytest

from app.services.benchmark import CASH_FLOW_CAVEAT, SeriesPoint, compare, rebase_to_100


def test_rebase_to_100():
    series = [SeriesPoint(date(2026, 1, 1), 200), SeriesPoint(date(2026, 2, 1), 220)]
    assert rebase_to_100(series, 200) == pytest.approx([100.0, 110.0])


def test_compare_aligns_common_dates_and_computes_excess():
    portfolio = [
        SeriesPoint(date(2026, 1, 1), 1000),
        SeriesPoint(date(2026, 2, 1), 1100),  # +10%
        SeriesPoint(date(2026, 3, 1), 1200),  # +20%
    ]
    benchmark = [
        SeriesPoint(date(2026, 1, 1), 4000),
        SeriesPoint(date(2026, 2, 1), 4200),  # +5%
        SeriesPoint(date(2026, 3, 1), 4400),  # +10%
    ]
    result = compare(portfolio, benchmark)
    assert result.portfolio[0] == 100.0 and result.benchmark[0] == 100.0
    assert result.portfolio_return_pct == pytest.approx(20.0)
    assert result.benchmark_return_pct == pytest.approx(10.0)
    assert result.excess_return_pct == pytest.approx(10.0)
    assert result.caveat == CASH_FLOW_CAVEAT


def test_compare_only_uses_overlapping_dates():
    portfolio = [SeriesPoint(date(2026, 1, 1), 100), SeriesPoint(date(2026, 2, 1), 110)]
    benchmark = [SeriesPoint(date(2026, 2, 1), 50), SeriesPoint(date(2026, 3, 1), 55)]
    result = compare(portfolio, benchmark)
    assert result.dates == [date(2026, 2, 1)]


def test_compare_no_overlap_returns_empty():
    portfolio = [SeriesPoint(date(2026, 1, 1), 100)]
    benchmark = [SeriesPoint(date(2026, 2, 1), 50)]
    result = compare(portfolio, benchmark)
    assert result.dates == []
    assert result.excess_return_pct is None
