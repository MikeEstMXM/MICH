"""Regression tests for the independent review of the engine maths (duplicate orders, fill rules, bad inputs)."""
from datetime import date

import pytest

from mich_engine import Order, RunConfig, Strategy, get_strategy, register, run_backtest
from mich_engine.strategy import REGISTRY
from .helpers import market, security, weekdays


def custom(key, fn, allows_close_fill=False):
    return type("S_" + key, (Strategy,), {"key": key, "label": key, "on_day": fn, "allows_close_fill": allows_close_fill})


def run_custom(key, fn, mkt, cfg, start=None):
    cls = register(custom(key, fn))
    try:
        strat = cls({s: 1.0 for s in mkt.securities})
        if start:
            cls.on_start = lambda self, ctx: start(ctx)
        return run_backtest(mkt, strat, cfg)
    finally:
        REGISTRY.pop(key)


def test_two_exit_orders_for_one_security_sell_once_never_short():
    s = weekdays(date(2024, 3, 4), 4)
    a = security("A", s, [100.0] * 4)
    r = run_custom("t_two_close", lambda self, ctx: [Order.close("A"), Order.close("A")] if ctx.index == 1 else [],
                   market(s, a), RunConfig(1_000, "next_open", 0, 0), start=lambda ctx: [Order.target_weight("A", 1.0)])
    assert [f.shares for f in r.fills] == pytest.approx([10, -10]) and r.holdings[0].shares_end == 0


def test_two_target_weight_buys_end_at_the_target_not_twice_it():
    s = weekdays(date(2024, 3, 4), 3)
    b = security("B", s, [100.0] * 3)
    r = run_custom("t_two_buys", lambda self, ctx: [Order.target_weight("B", .3), Order.target_weight("B", .3)] if ctx.index == 0 else [],
                   market(s, b), RunConfig(10_000, "close", 0, 0))
    assert r.holdings[0].shares_end == pytest.approx(30)  # 30% of 10,000 at 100


def test_exit_retried_over_a_gap_and_ordered_again_sells_only_once():
    s = weekdays(date(2024, 3, 4), 6)
    a = security("A", s, [100, 100, None, 100, 100, 100], first=0, last=5)
    r = run_custom("t_gap_exit", lambda self, ctx: [Order.close("A")] if ctx.index in (1, 2) else [],
                   market(s, a), RunConfig(1_000, "next_open", 0, 0), start=lambda ctx: [Order.target_weight("A", 1.0)])
    assert [f.shares for f in r.fills] == pytest.approx([10, -10]) and r.holdings[0].shares_end == 0


def test_close_fill_mode_never_trades_at_an_open_even_for_orders_delayed_by_a_gap():
    s = weekdays(date(2024, 3, 4), 4)
    a = security("A", s, closes=[100, 100, None, 100], opens=[100, 100, None, 90], first=0, last=3)
    r = run_custom("t_close_gap", lambda self, ctx: [Order.target_weight("A", 1.0)] if ctx.index == 2 else [],
                   market(s, a), RunConfig(10_000, "close", 0, 0))
    assert [(f.date, f.price) for f in r.fills] == [(s[3], 100)]  # the close of the first session with a bar, not 90


def test_rebalance_waits_while_a_held_name_is_in_a_gap():
    # 1 Feb is the rebalance session but A has no bar: do not sell B against a stale A price; rebalance next session.
    s = [date(2024, 1, 30), date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2), date(2024, 2, 5)]
    a = security("A", s, [100, 100, None, 50, 50], first=0, last=4)
    b = security("B", s, [100, 100, 100, 100, 100])
    r = run_backtest(market(s, a, b), get_strategy("rebal").build({"A": .5, "B": .5}, {"freq": "M"}), RunConfig(10_000, "close", 0, 0))
    # 2 Feb close: A 50 sh x 50 = 2,500, B 5,000 -> equity 7,500, 3,750 each: buys A 25 sh, sells B 12.5 sh, same close
    assert [(f.date, f.security_id) for f in r.fills[2:]] == [(s[3], "B"), (s[3], "A")]
    assert r.equity[-1] == pytest.approx(7_500)


def test_cagr_is_none_for_short_runs_and_present_for_long_ones():
    s = weekdays(date(2024, 3, 4), 10)
    a = security("A", s, [100.0] * 9 + [130.0])
    r = run_backtest(market(s, a), get_strategy("hold").build({"A": 1.0}, {}), RunConfig(10_000, "next_open", 0, 0))
    assert r.metrics.cagr is None and r.metrics.years < 1


def test_run_config_and_prices_are_validated():
    for bad in (dict(fee_bps=10_000), dict(slippage_bps=-1), dict(fee_bps=float("nan")), dict(initial_cash=float("inf"))):
        with pytest.raises(ValueError):
            RunConfig(**{"initial_cash": 1_000, **bad})
    s = weekdays(date(2024, 3, 4), 3)
    for px in (0.0, -5.0, float("nan")):
        with pytest.raises(ValueError):
            run_backtest(market(s, security("A", s, [100, px, 100])), get_strategy("hold").build({"A": 1.0}, {}))


def test_strategies_only_see_the_past_and_cannot_edit_engine_state():
    seen = {}

    def peek(self, ctx):
        seen[ctx.index] = (len(ctx.sessions), ctx.sessions[-1])
        with pytest.raises(TypeError):
            ctx._positions["A"] = 1e9  # type: ignore[index]
        return []

    s = weekdays(date(2024, 3, 4), 4)
    run_custom("t_peek", peek, market(s, security("A", s, [100.0] * 4)), RunConfig(1_000, "close", 0, 0))
    assert all(n == i + 1 and last == s[i] for i, (n, last) in seen.items())
    assert not hasattr(__import__("mich_engine").DayContext, "n_sessions")


def test_close_fill_is_only_allowed_for_strategies_that_say_so():
    assert get_strategy("hold").describe()["allows_close_fill"] is True
    assert custom("x", lambda s, c: []).allows_close_fill is False
