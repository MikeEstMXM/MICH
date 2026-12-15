"""CORRECTNESS GATE (needs the real 2010-2023 options data; skipped without it).

Each of the three verified specs must reproduce its built-in strategy over the standard periods, through the same engine and the same
data, with results computed by MICH's own metrics.

* 2010-2023, the gate's headline: EXACT. Every daily NAV equal to the cent, so CAGR and max drawdown are equal.
* The other four standard periods: CAGR and max drawdown within 1e-5 (0.001 percentage points). Only the partial covered call
  differs, and only in the 2020 period: the built-in charges no interest on a small negative cash
  balance, the compiled strategy charges the collar's rate (risk-free + 2%), a gap of cents on $100,000.
"""
from __future__ import annotations

import pytest

from .conftest import needs_data
from .gate_kit import BUILTINS, PERIODS, compare

pytestmark = needs_data
TOL = 1e-5


@pytest.mark.parametrize("key", BUILTINS)
def test_full_period_is_exact(real_store, key):
    r = compare(real_store, key, "2010-01-01", "2023-12-31")
    assert r["sessions"] == 3491 and r["positions_equal"]
    assert r["identical_nav"] and r["max_nav_diff"] == 0.0, r
    assert r["builtin"] == r["composed"]


@pytest.mark.parametrize("key", BUILTINS)
@pytest.mark.parametrize("pid,start,end", PERIODS[1:])
def test_other_standard_periods_within_tolerance(real_store, key, pid, start, end):
    r = compare(real_store, key, start, end)
    assert abs(r["builtin"]["cagr"] - r["composed"]["cagr"]) <= TOL, r
    assert abs(r["builtin"]["max_dd"] - r["composed"]["max_dd"]) <= TOL, r
    assert r["positions_equal"], r
    if key != "PARTIAL_COVERED_CALL":
        assert r["max_nav_diff"] <= 0.01, r     # collar and put-spread collar are exact in every period
    else:
        assert r["max_nav_diff"] < 5.0, r       # cents to a few dollars on $100,000: the negative-cash interest


def test_the_benchmark_for_spy_is_citronixs_spy_buy_and_hold_every_day_of_the_real_data(real_store):
    """The composer's benchmark is now `SymbolBuyHold(symbol)`: for SPY it must be the same series the pre-run and every published result use."""
    from options_backtester.runner import historical_engine as he

    from mich_worker.underlying import SymbolBuyHold
    eng = he.HistoricalBacktestEngine(data_store=real_store, initial_capital=100_000.0, risk_free_rate=0.045)
    a = eng.run_strategy(he.SPYBuyHoldStrategy(), "2010-01-01", "2023-12-31")
    b = eng.run_strategy(SymbolBuyHold("SPY"), "2010-01-01", "2023-12-31")
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]] and len(a["equity_curve"]) == 3491
