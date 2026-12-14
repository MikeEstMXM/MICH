"""Regression tests for the second independent review (fresh reviewer, fake Alpaca; every one failed before its fix)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from mich_paper import lifecycle
from mich_paper.alpaca import AlpacaError
from mich_paper.engine import Refused, TERMINAL
from mich_paper.planner import short_call_contracts
from mich_paper.strategies import Plan
from test_engine import CALL, PUT, alpaca_matches_books, book_pos, fund, give, stub_plans
from test_service import at, runs

CALL2 = "SPY270115C00780000"


# R1: a cap that removes one book's request must never turn the net order the other way round
def test_cap_that_flips_the_direction_of_a_net_order_sends_nothing_wrong(env, monkeypatch):
    a, b = fund(env, 2)
    env.store.x("UPDATE books SET cash=100 WHERE id=?", a)            # a cannot secure a short put
    env.store.add_unallocated(199_900)
    stub_plans(monkeypatch, {a: Plan(d_options={PUT: -2}), b: Plan(d_options={PUT: 1})})
    env.trader.run("decide", "t")
    assert not [o for o in env.fake.sent if o["side"] == "sell"], env.fake.sent      # b wanted to BUY; a's sale was cut
    assert not env.events("order_book_failed") and not env.events("run_failed")
    assert env.trader.reconcile()["ok"]


# R2: Stop's share sale is not handed to another book (crossed, or hidden in a bigger net buy) while its short call is open
@pytest.mark.parametrize("b_wants", [100, 150])
def test_stop_never_sells_shares_that_a_still_open_short_call_needs(env, monkeypatch, b_wants):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, a, CALL, -1, 1.0)
    env.fake.quote_override[CALL] = (0.0, 0.0)            # the call cannot be bought back
    stub_plans(monkeypatch, {b: Plan(d_shares=b_wants)})
    env.trader.stop_book(a)
    env.trader.run("decide", "t")
    pos = book_pos(env, a)
    assert pos.get(CALL, 0) == -1
    assert pos.get("SPY", 0) >= 100 * short_call_contracts(pos), f"a: {pos}; b: {book_pos(env, b)}"
    alpaca_matches_books(env)


# R3: two short-call pieces in one phase share the same shares
def test_short_call_caps_are_cumulative_per_book(env, monkeypatch):
    x, y = fund(env, 2)
    give(env, x, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {y: Plan(d_shares=200, d_options={CALL: -1, CALL2: -1})})
    real = env.fake.submit_order

    def submit(payload):                                  # shares fill only half; options fully
        env.fake.fill_fraction = 0.5 if payload["symbol"] == "SPY" else 1.0
        return real(payload)

    monkeypatch.setattr(env.fake, "submit_order", submit)
    env.trader.run("decide", "t")
    pos = book_pos(env, y)
    assert pos.get("SPY", 0) < 200
    assert pos.get("SPY", 0) >= 100 * short_call_contracts(pos), f"book y: {pos}"


# R4: a submit whose outcome is unknown is not a rejection: it may still arrive
def _lost_submit(env, monkeypatch, plans):
    real = env.fake.submit_order
    held: list[dict] = []

    def lost(payload):
        held.append(dict(payload))
        raise AlpacaError(0, "network error: TimeoutError")

    monkeypatch.setattr(env.fake, "submit_order", lost)
    stub_plans(monkeypatch, plans)
    env.trader.run("decide", "t")
    monkeypatch.setattr(env.fake, "submit_order", real)
    return held, real


def test_unknown_submit_outcome_is_not_rejected_and_a_late_fill_goes_to_the_asking_book(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    held, real = _lost_submit(env, monkeypatch, {a: Plan(d_shares=-100)})
    assert env.store.one("SELECT status FROM orders")["status"] == "planned"
    real(held[0])                                         # Alpaca finally processes the request that timed out
    env.fake.clock_now += timedelta(minutes=30)
    env.trader.sync()
    assert book_pos(env, a) == {} and book_pos(env, b) == {"SPY": 100}
    alpaca_matches_books(env)


def test_unknown_submit_outcome_working_order_is_cancelled_not_doubled(env, monkeypatch):
    a, = fund(env, 1)
    env.fake.fill_fraction = 0.0
    held, real = _lost_submit(env, monkeypatch, {a: Plan(d_shares=100)})
    real(held[0])                                         # working at Alpaca, unknown to us
    assert len(env.fake.get_open_orders()) == 1
    env.fake.clock_now += timedelta(minutes=15)
    env.fake.fill_fraction = 1.0
    env.trader.run("decide", "t")
    assert env.fake.positions.get("SPY", 0) == 100 and book_pos(env, a) == {"SPY": 100}
    assert not env.fake.get_open_orders()
    alpaca_matches_books(env)


def test_order_given_up_as_unsent_is_still_found_if_it_turns_up_later(env, monkeypatch):
    a, = fund(env, 1)
    held, real = _lost_submit(env, monkeypatch, {a: Plan(d_shares=100)})
    env.fake.clock_now += timedelta(minutes=3)
    env.trader.sync_orders()                              # nothing at Alpaca after 3 minutes: 'unsent'
    assert env.store.one("SELECT status FROM orders")["status"] == "unsent"
    real(held[0])                                         # ... and then it arrives and fills
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync_orders()
    assert book_pos(env, a) == {"SPY": 100}
    alpaca_matches_books(env)


# R5: a decide run held back by a mismatch that clears is tried again
def test_transient_out_of_sync_does_not_cost_the_whole_day(env):
    env.start()
    at(env, 2026, 12, 15, 15, 0)
    env.fake.cash += 50.0
    env.service.tick()
    assert [r["status"] for r in runs(env)] == ["blocked"]
    env.fake.cash -= 50.0
    at(env, 2026, 12, 15, 15, 20)
    env.service.tick()
    assert len(runs(env)) == 2


# R6: an activity that could not be booked is retried, not marked handled
def test_unreadable_activity_is_retried_at_the_next_sync(env, monkeypatch):
    calls = {"n": 0}
    real = lifecycle._handle

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("layout not as documented")
        return real(*a, **k)

    monkeypatch.setattr(lifecycle, "_handle", flaky)
    act = {"id": "act-1", "activity_type": "JNLC", "date": "2026-12-15", "transaction_time": "2026-12-15T15:00:00Z", "net_amount": "10.0"}
    before = env.store.unallocated
    ev = lambda *a, **k: None  # noqa: E731
    assert lifecycle.process(env.store, [act], init_ts="2026-12-14T00:00:00Z", event=ev) == {"error": 1}
    assert lifecycle.process(env.store, [act], init_ts="2026-12-14T00:00:00Z", event=ev) == {"unallocated_cash": 1}
    assert env.store.unallocated == before + 10.0
    assert lifecycle.process(env.store, [act], init_ts="2026-12-14T00:00:00Z", event=ev) == {}     # booked once


# R7: smaller things
@pytest.mark.parametrize("amount", [float("nan"), float("inf"), -5, 0, True])
def test_start_refuses_a_nonsense_amount_when_called_directly(env, amount):
    with pytest.raises(Refused):
        env.trader.start_book("SPY_30D_95_110_COLLAR", None, amount)


def test_a_stopped_order_is_not_terminal():
    assert "stopped" not in TERMINAL
