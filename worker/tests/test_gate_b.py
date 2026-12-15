"""GATE B: a QQQ collar through the composer equals citronix's own collar logic on the same QQQ data (see gate_kit.reference_collar for what that
reference is and why it is not `strategies/collar.py`).

* On the real QQQ data (skipped until `~/data/mich/options/QQQ` exists): every standard period must be exact, every daily NAV to the cent.
* On a made-up stand-in for QQQ (citronix's synthetic QQQ_2024 moved into 2023, tests only): the same equality, so the harness and the symbol plumbing
  are proven before the real data arrives. Nothing from the stand-in is ever served.
* On SPY (real data): the harness itself agrees with the built-in collar it wraps (so a QQQ difference could not be the harness).
"""
from __future__ import annotations

import pytest

from mich_worker.symbols import install_dividends, load_dividends, store_for

from .conftest import fixtures_dir, make_mini_qqq, needs_data, needs_qqq_real, needs_qqq_synthetic, qqq_real_dir
from .gate_kit import PERIODS, compare_collar


@pytest.fixture
def qqq_dividends():
    from options_backtester.instruments.master import InstrumentMaster
    saved = dict(InstrumentMaster._registry)
    install_dividends("QQQ", load_dividends("QQQ"))
    yield
    InstrumentMaster._registry.clear()
    InstrumentMaster._registry.update(saved)


@needs_qqq_synthetic
def test_a_stand_in_for_qqq_the_composed_collar_is_citronixs_collar(tmp_path, qqq_dividends):
    store = store_for(make_mini_qqq(tmp_path / "QQQ"), fixtures_dir() / "DGS3MO.csv")
    r = compare_collar(store, "QQQ", "2023-01-01", "2023-12-31")
    assert r["sessions"] == 90 and r["traded"] and r["positions_equal"]
    assert r["identical_nav"] and r["max_nav_diff"] == 0.0 and r["composed"] == r["citronix"], r


@needs_qqq_real
@pytest.mark.parametrize("pid,start,end", PERIODS)
def test_real_qqq_the_composed_collar_is_citronixs_collar(qqq_dividends, pid, start, end):
    store = store_for(qqq_real_dir(), fixtures_dir() / "DGS3MO.csv")
    r = compare_collar(store, "QQQ", start, end)
    assert r["traded"] and r["positions_equal"] and r["identical_nav"] and r["max_nav_diff"] == 0.0, r
    assert r["composed"] == r["citronix"] and r["early_assignments"][0] == r["early_assignments"][1], r


@needs_data
def test_on_spy_the_harness_agrees_with_the_builtin_collar(real_store):
    r = compare_collar(real_store, "SPY", "2016-01-01", "2018-12-31")
    assert r["traded"] and r["identical_nav"] and r["composed"] == r["citronix"] and r["early_assignments"][0] == r["early_assignments"][1], r
