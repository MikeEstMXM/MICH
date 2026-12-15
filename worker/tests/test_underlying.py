"""The symbol plumbing: a strategy on QQQ is the same strategy as on SPY with another label, on citronix's own engine, and SPY is untouched.

Synthetic chains (no data needed). The real-data equalities are in test_gate.py (SPY, the three built-ins) and test_gate_b.py (QQQ).
"""
from __future__ import annotations

import dataclasses
from datetime import date

import pytest

pytest.importorskip("options_backtester")
from options_backtester.instruments.master import InstrumentMaster  # noqa: E402
from options_backtester.runner import historical_engine as he  # noqa: E402

from mich_composer.templates import by_builtin  # noqa: E402
from mich_worker.compiler import compile_spec  # noqa: E402
from mich_worker.symbols import install_dividends, load_dividends  # noqa: E402
from mich_worker.underlying import SymbolBuyHold  # noqa: E402

from .synthetic import make  # noqa: E402

DIVS = {date(2020, 3, 20): 1.4, date(2020, 6, 19): 1.4, date(2020, 9, 18): 1.4}   # three ex-dates inside the synthetic run


@pytest.fixture
def registry():
    """The instrument master is process-wide: whatever a test installs for a symbol is put back afterwards."""
    saved = dict(InstrumentMaster._registry)
    yield InstrumentMaster
    InstrumentMaster._registry.clear()
    InstrumentMaster._registry.update(saved)


def engine(store, capital=100_000.0):
    return he.HistoricalBacktestEngine(data_store=store, initial_capital=capital, risk_free_rate=0.045)


def qqq_spec(key: str, **over):
    return {**by_builtin(key), "underlying": "QQQ", **over}


# ---- the same strategy on another label is the same strategy ----------------------------------------------------------------------
@pytest.mark.parametrize("key", ["SPY_30D_95_110_COLLAR", "PARTIAL_COVERED_CALL", "SPY_PUT_SPREAD_COLLAR"])
def test_a_template_on_qqq_gives_the_same_numbers_as_on_spy_when_the_symbols_pay_the_same_dividends(registry, key):
    install_dividends("SPY", DIVS)
    install_dividends("QQQ", DIVS)
    assert by_builtin(key)["underlying"] == "SPY"
    a = engine(make(320)).run_strategy(compile_spec(by_builtin(key))(), None, None)
    b = engine(make(320, symbol="QQQ")).run_strategy(compile_spec(qqq_spec(key))(), None, None)
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]]
    assert [p["shares"] for p in a["equity_curve"]] == [p["shares"] for p in b["equity_curve"]]
    assert any(p["positions_count"] for p in b["equity_curve"])


def test_the_shares_sit_in_the_ledger_under_the_strategys_own_symbol(registry):
    strat = compile_spec(qqq_spec("SPY_30D_95_110_COLLAR"))()
    engine(make(40, symbol="QQQ")).run_strategy(strat, None, None)
    assert strat.ledger.shares.get("QQQ", 0) > 0 and "SPY" not in strat.ledger.shares and strat.shares == strat.ledger.shares["QQQ"]
    spy = compile_spec(by_builtin("SPY_30D_95_110_COLLAR"))()
    engine(make(40)).run_strategy(spy, None, None)
    assert spy.ledger.shares.get("SPY", 0) > 0 and "QQQ" not in spy.ledger.shares


def test_options_on_qqq_settle_at_qqqs_close_not_a_missing_spy_price(registry):
    # citronix's own SPY collar on a QQQ chain dies at the first expiry (MissingExpirySpotPriceError): the composed one must not
    store = make(120, symbol="QQQ")
    with pytest.raises(Exception, match="Missing authoritative closing spot price for underlying 'QQQ'"):
        engine(store).run_strategy(he.SPYCollar95_110Strategy(), None, None)
    res = engine(store).run_strategy(compile_spec(qqq_spec("SPY_30D_95_110_COLLAR"))(), None, None)
    assert res["equity_curve"][-1]["nav"] > 0 and max(p["positions_count"] for p in res["equity_curve"]) == 2


# ---- dividends --------------------------------------------------------------------------------------------------------------------
def test_dividends_are_the_symbols_own(registry):
    install_dividends("SPY", {date(2020, 3, 20): 1.4})
    install_dividends("QQQ", {date(2020, 4, 20): 0.5})
    store = make(120, symbol="QQQ", path=lambda i: 300.0)
    strat = compile_spec({"version": 2, "underlying": "QQQ", "core": {"pct": 100}})()
    res = engine(store).run_strategy(strat, None, None)
    cash = {p["date"]: p["cash"] for p in res["equity_curve"]}
    shares = res["equity_curve"][0]["shares"]
    # the SPY ex-date (2020-03-20) pays nothing to a QQQ holder; the QQQ one (2020-04-20) pays 0.50 a share
    day = lambda s: cash[s] - cash[max(d for d in cash if d < s)]   # noqa: E731
    assert day("2020-03-20") < 20 and day("2020-04-20") == pytest.approx(shares * 0.5, abs=20)


def test_the_benchmark_for_spy_is_citronixs_own_to_the_cent_and_for_qqq_it_is_qqq(registry):
    install_dividends("QQQ", DIVS)
    spy_store, qqq_store = make(320), make(320, symbol="QQQ")
    a = engine(spy_store).run_strategy(he.SPYBuyHoldStrategy(), None, None)
    b = engine(spy_store).run_strategy(SymbolBuyHold("SPY"), None, None)
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]] and b["strategy"] == "SPY_BUY_HOLD"
    q = engine(qqq_store).run_strategy(SymbolBuyHold("QQQ"), None, None)
    assert q["strategy"] == "QQQ_BUY_HOLD" and q["equity_curve"][-1]["shares"] == a["equity_curve"][-1]["shares"]
    assert q["final_nav"] != a["final_nav"]    # the dividends differ (QQQ's here are DIVS, SPY's are citronix's table)


def test_a_buy_and_hold_spec_equals_the_benchmark_of_its_symbol(registry):
    install_dividends("QQQ", DIVS)
    store = make(320, symbol="QQQ")
    a = engine(store).run_strategy(SymbolBuyHold("QQQ"), None, None)
    b = engine(store).run_strategy(compile_spec({"version": 2, "underlying": "QQQ", "core": {"pct": 100}})(), None, None)
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]]


def test_a_short_call_in_the_money_before_an_ex_date_is_assigned_early_on_qqq_as_on_spy(registry):
    """The engine's early-assignment check, with the symbol made a variable: same events on both labels, shares leave the QQQ ledger key."""
    big = {date(2020, 4, 17): 6.0, date(2020, 5, 15): 6.0, date(2020, 6, 19): 6.0, date(2020, 7, 17): 6.0, date(2020, 8, 21): 6.0, date(2020, 9, 18): 6.0}
    install_dividends("SPY", big)
    install_dividends("QQQ", big)
    rally = lambda i: 300.0 * (1.0 + 0.004 * i)   # noqa: E731  (a steady rally: the 110% calls go in the money)
    spec = {**by_builtin("PARTIAL_COVERED_CALL"), "legs": [{"side": "sell", "type": "call", "strike": {"pct_of_spot": 92}, "qty": {"per_100_shares": 0.5}}]}
    results = {}
    for sym, store in (("SPY", make(200, path=rally)), ("QQQ", make(200, path=rally, symbol="QQQ"))):
        strat = compile_spec({**spec, "underlying": sym})()
        res = engine(store).run_strategy(strat, None, None)
        results[sym] = (len(strat.early_assignment_events), [p["nav"] for p in res["equity_curve"]], [p["shares"] for p in res["equity_curve"]])
    assert results["SPY"][0] > 0 and results["SPY"] == results["QQQ"]


def test_the_mixins_early_assignment_is_citronixs_own_on_spy_where_assignments_really_happen(registry):
    """The real SPY gate has no early assignment in any of the three 2010-2023 runs (counted: 0), so the copied method's assignment branch is
    proved here against citronix's original: the built-in collar (citronix's `_evaluate_early_assignments`) against its spec (ours), on a chain where
    short calls go in the money before large ex-dividend dates. Same events, same NAV, same shares."""
    big = {date(2020, 4, 17): 6.0, date(2020, 5, 15): 6.0, date(2020, 6, 19): 6.0, date(2020, 7, 17): 6.0, date(2020, 8, 21): 6.0, date(2020, 9, 18): 6.0}
    install_dividends("SPY", big)
    store = make(200, path=lambda i: 300.0 * (1.0 + 0.012 * i))
    builtin = he.SPYCollar95_110Strategy()
    a = engine(store).run_strategy(builtin, None, None)
    composed = compile_spec(by_builtin("SPY_30D_95_110_COLLAR"))()
    b = engine(store).run_strategy(composed, None, None)
    assert len(builtin.early_assignment_events) > 0, "the scenario must make citronix assign early"
    assert builtin.early_assignment_events == composed.early_assignment_events
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]] and [p["shares"] for p in a["equity_curve"]] == [p["shares"] for p in b["equity_curve"]]


# ---- the dividend file --------------------------------------------------------------------------------------------------------------
def test_the_qqq_dividend_file_is_the_documented_series():
    d = load_dividends("QQQ")
    dates = sorted(d)
    assert dates[0] == date(2012, 3, 16) and dates[-1] == date(2023, 12, 27) and len(d) == 50
    assert {y: sum(1 for x in dates if x.year == y) for y in range(2012, 2024)} == {2012: 4, 2013: 4, 2014: 5, 2015: 4, 2016: 4, 2017: 4, 2018: 4, 2019: 4,
                                                                                  2020: 4, 2021: 4, 2022: 4, 2023: 5}      # 2014: a late-February one; 2023: the 27 December distribution
    assert d[date(2023, 12, 18)] == 0.80826 and d[date(2012, 12, 21)] == 0.367 and d[date(2020, 9, 21)] == 0.38824
    per_year = {y: sum(a for x, a in d.items() if x.year == y) for y in range(2012, 2024)}
    assert all(0.5 < v < 2.6 for v in per_year.values()), per_year      # 2012: 0.82, 2013: 0.89, ... 2023: 2.54 a share


def test_installing_dividends_leaves_spy_alone_and_is_what_the_master_then_says(registry):
    spy_before = InstrumentMaster.get_dividend("SPY", date(2023, 12, 15))
    install_dividends("QQQ", load_dividends("QQQ"))
    assert InstrumentMaster.get_dividend("QQQ", date(2023, 12, 18)) == 0.80826 and InstrumentMaster.get_dividend("QQQ", date(2023, 12, 19)) == 0.0
    assert InstrumentMaster.get_dividend("SPY", date(2023, 12, 15)) == spy_before == 1.906
    assert InstrumentMaster.get_instrument("QQQ").dividend_schedule[date(2012, 6, 15)] == 0.14312      # citronix's own QQQ table began in 2020
    assert dataclasses.is_dataclass(InstrumentMaster.get_instrument("QQQ"))


def test_a_bad_dividend_file_is_refused(tmp_path):
    (tmp_path / "X.csv").write_text("# c\nex_date,amount,source\n2020-01-01,0.5,a\n2020-01-01,0.6,b\n")
    with pytest.raises(ValueError):
        load_dividends("X", tmp_path)
    (tmp_path / "Y.csv").write_text("ex_date,amount,source\n2020-01-01,-1,a\n")
    with pytest.raises(ValueError):
        load_dividends("Y", tmp_path)
    (tmp_path / "Z.csv").write_text("# nothing\nex_date,amount,source\n")
    with pytest.raises(ValueError):
        load_dividends("Z", tmp_path)
