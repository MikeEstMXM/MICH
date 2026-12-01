"""Index membership as a point-in-time tag on company-days, and runs limited to an index's members."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from mich_engine import MarketData, Order, RunConfig, Strategy, get_strategy, run_backtest
from mich_engine.model import in_ranges
from .helpers import market, security, weekdays

D = weekdays(date(2024, 1, 2), 12)  # D[0] .. D[11]
FLAT = [100.0] * 12


def world(indexes, *sids):
    m = market(D, *[security(s, D, FLAT) for s in sids])
    return MarketData(m.sessions, m.securities, indexes)


def hold(weights, **cfg):
    return get_strategy("hold").build(weights, {}), RunConfig(slippage_bps=0, **cfg)


def bought(res, sid):
    return [(f.date, round(f.shares, 6)) for f in res.fills if f.security_id == sid and f.shares > 0]


def test_in_ranges_edges_are_inclusive():
    r = [(date(2024, 1, 5), date(2024, 1, 10)), (date(2024, 2, 1), date.max)]
    assert not in_ranges(r, date(2024, 1, 4)) and in_ranges(r, date(2024, 1, 5)) and in_ranges(r, date(2024, 1, 10))
    assert not in_ranges(r, date(2024, 1, 11)) and not in_ranges(r, date(2024, 1, 31)) and in_ranges(r, date(2026, 1, 1))
    assert not in_ranges([], date(2024, 1, 5))


def test_context_exposes_the_tag_as_of_today_only():
    seen = []

    class Probe(Strategy):
        key = "probe"
        label = "probe"

        def on_day(self, ctx):
            seen.append((ctx.date, ctx.in_index("A", "ix"), ctx.in_index("B", "ix"), ctx.index_members("ix"), ctx.in_index("A", "nope"),
                         ctx.eligible("A"), ctx.members_only))
            return []

    m = world({"ix": {"A": [(D[0], D[11])], "B": [(D[4], D[7])]}}, "A", "B")
    run_backtest(m, Probe({"A": 1.0}), RunConfig())
    by = {d: row for d, *row in seen}
    assert by[D[3]] == [True, False, ("A",), False, True, None]
    assert by[D[4]][1] is True and by[D[4]][2] == ("A", "B") and by[D[7]][1] is True and by[D[8]][1] is False


def test_unrestricted_run_ignores_the_tag():
    s, cfg = hold({"A": 0.5, "B": 0.5})
    a = run_backtest(world({"ix": {"A": [(D[0], D[11])]}}, "A", "B"), s, cfg)
    s2, cfg2 = hold({"A": 0.5, "B": 0.5})
    b = run_backtest(market(D, security("A", D, FLAT), security("B", D, FLAT)), s2, cfg2)
    assert a.equity == b.equity and [(f.date, f.security_id, f.shares) for f in a.fills] == [(f.date, f.security_id, f.shares) for f in b.fills]


def test_non_member_is_not_bought_until_the_day_it_joins():
    m = world({"ix": {"A": [(D[0], D[11])], "B": [(D[5], D[11])]}}, "A", "B")  # B joins on D[5]
    s, cfg = hold({"A": 0.5, "B": 0.5}, members_only="ix")
    res = run_backtest(m, s, cfg)
    assert bought(res, "A") == [(D[0], 50.0)]  # first open (D[0]), 5000 / 100
    # decided at the close of D[5] (the day it joined), filled at the open of D[6]
    assert bought(res, "B") == [(D[6], 50.0)]
    rejected = [e for e in res.events if e.kind == "order_rejected"]
    assert len(rejected) == 1 and rejected[0].security_id == "B" and "ix" in rejected[0].data["reason"]


def test_never_a_member_stays_in_cash():
    m = world({"ix": {"A": [(D[0], D[11])]}}, "A", "B")
    s, cfg = hold({"A": 0.5, "B": 0.5}, members_only="ix")
    res = run_backtest(m, s, cfg)
    assert bought(res, "B") == [] and res.equity[-1] == pytest.approx(10_000)  # flat prices, no costs
    assert sum(1 for e in res.events if e.kind == "order_rejected") == 1  # told once, not every session


def test_membership_is_checked_on_the_fill_day_not_the_decision_day():
    # B's last member day is D[5]. An order decided at the close of D[4] fills at D[5]'s open (member): bought.
    # An order decided at the close of D[5] fills at D[6]'s open (no longer a member): refused.
    class Probe(Strategy):
        key = "probe2"
        label = "probe2"

        def on_day(self, ctx):
            if ctx.date == D[4]:
                return [Order.value("B", 1_000.0)]
            if ctx.date == D[5]:
                return [Order.value("B", 1_000.0)]
            return []

    m = world({"ix": {"B": [(D[0], D[5])]}}, "B")
    res = run_backtest(m, Probe({"B": 1.0}), RunConfig(slippage_bps=0, members_only="ix"))
    assert [(f.date, round(f.shares, 4)) for f in res.fills] == [(D[5], 10.0)]
    assert [(e.date, e.security_id) for e in res.events if e.kind == "order_rejected"] == [(D[6], "B")]


def test_holding_that_leaves_the_index_is_kept_and_can_be_sold():
    class SellB(Strategy):
        key = "sellb"
        label = "sellb"

        def on_start(self, ctx):
            return [Order.target_weight("B", 0.5)]

        def on_day(self, ctx):
            return [Order.close("B")] if ctx.date == D[8] else []

    m = world({"ix": {"B": [(D[0], D[5])]}}, "B")
    res = run_backtest(m, SellB({"B": 1.0}), RunConfig(slippage_bps=0, members_only="ix"))
    assert [(f.date, f.shares) for f in res.fills] == [(D[0], 50.0), (D[9], -50.0)]  # kept through D[6]-D[8], then sold although out
    assert not [e for e in res.events if e.kind == "order_rejected"]


def test_target_above_current_for_a_non_member_buys_nothing_but_a_trim_is_allowed():
    class Resize(Strategy):
        key = "resize"
        label = "resize"

        def on_start(self, ctx):
            return [Order.target_weight("B", 0.5)]

        def on_day(self, ctx):
            if ctx.date == D[7]:
                return [Order.target_weight("B", 0.8)]  # more than held, B is out: refused
            if ctx.date == D[9]:
                return [Order.target_weight("B", 0.2)]  # less than held: fine
            return []

    m = world({"ix": {"B": [(D[0], D[5])]}}, "B")
    res = run_backtest(m, Resize({"B": 1.0}), RunConfig(slippage_bps=0, members_only="ix"))
    assert [(f.date, round(f.shares, 4)) for f in res.fills] == [(D[0], 50.0), (D[10], -30.0)]
    assert len([e for e in res.events if e.kind == "order_rejected"]) == 1


def test_close_fill_checks_the_same_day():
    m = world({"ix": {"A": [(D[3], D[11])]}}, "A")
    s, cfg = hold({"A": 1.0}, members_only="ix", fill="close")
    res = run_backtest(m, s, cfg)
    assert bought(res, "A") == [(D[3], 100.0)]


def test_unknown_index_is_an_error_not_a_free_pass():
    m = world({}, "A")
    s, cfg = hold({"A": 1.0}, members_only="ix")
    with pytest.raises(ValueError, match="no membership data"):
        run_backtest(m, s, cfg)
