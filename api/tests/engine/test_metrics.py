import math
import statistics
from datetime import date

import pytest

from mich_engine.metrics import compute_metrics, drawdown_series, max_drawdown
from .helpers import weekdays


def test_known_series():
    # 100 -> 110 -> 99 -> 108.9 -> 108.9: returns +10%, -10%, +10%, 0
    d = weekdays(date(2024, 3, 4), 5)
    eq = [100, 110, 99, 108.9, 108.9]
    m = compute_metrics(d[:5], [100.0] * 0 + [110, 99, 108.9, 108.9, 108.9][:5], 100.0)
    assert m.total_return == pytest.approx(0.089)
    rets = [-0.1, 0.1, 0.0, 0.0]
    sd = statistics.stdev(rets)
    assert m.volatility == pytest.approx(sd * math.sqrt(252))
    assert m.sharpe == pytest.approx(statistics.mean(rets) / sd * math.sqrt(252))
    assert eq  # silence unused


def test_cagr_uses_calendar_years():
    # exactly 2 calendar years (730.5 days) and a 4x: CAGR 100%
    dates = [date(2020, 1, 1), date(2020, 1, 1).replace(year=2022)]
    m = compute_metrics(dates, [100.0, 400.0], 100.0)
    years = (dates[1] - dates[0]).days / 365.25
    assert m.cagr == pytest.approx(4 ** (1 / years) - 1)
    assert 0.99 < m.cagr < 1.01


def test_flat_curve_has_no_sharpe():
    d = weekdays(date(2024, 3, 4), 4)
    m = compute_metrics(d, [100.0] * 4, 100.0)
    assert m.sharpe is None and m.volatility == 0 and m.max_drawdown.depth == 0


def test_drawdown_unrecovered_and_start_capital_is_a_peak():
    d = weekdays(date(2024, 3, 4), 4)
    dd = max_drawdown(d, [90.0, 80.0, 85.0, 70.0], 100.0)  # never above the starting 100
    assert dd.depth == pytest.approx(-0.30) and dd.peak_date == d[0] and dd.trough_date == d[3]
    assert dd.recovery_date is None and dd.sessions_trough_to_recovery is None
    assert drawdown_series([90.0, 80.0], 100.0) == pytest.approx([-0.1, -0.2])


def test_max_drawdown_picks_the_deepest_not_the_first():
    d = weekdays(date(2024, 3, 4), 8)
    eq = [100, 120, 110, 130, 90, 100, 130, 140]  # dd1 -8.3%, dd2 -30.8% (130 -> 90), recovers on idx 6
    dd = max_drawdown(d, [float(x) for x in eq], 100.0)
    assert dd.depth == pytest.approx(90 / 130 - 1)
    assert (dd.peak_date, dd.trough_date, dd.recovery_date) == (d[3], d[4], d[6])
