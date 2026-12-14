"""Regression tests for the third independent review (fresh reviewer, fake Alpaca; each failed before its fix)."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mich_paper.alpaca import AlpacaClient, AlpacaError
from mich_paper.strategies import Plan
from test_engine import CALL, PUT, book_pos, fund, give, stub_plans
from test_service import at, runs

PUT_LOW = "SPY270115P00600000"
PUT_HIGH = "SPY270115P00720000"


# F1: POST retried inside AlpacaClient: first attempt 504 (the order may have been created), last attempt 429.
def test_post_5xx_then_429_is_not_reported_as_a_definite_rejection():
    seq = iter([(504, b"{}"), (429, b'{"message":"rate limit"}'), (429, b'{"message":"rate limit"}'), (429, b'{"message":"rate limit"}')])
    cl = AlpacaClient("PKTEST", "s", transport=lambda *a: next(seq), sleep=lambda s: None)
    with pytest.raises(AlpacaError) as ei:
        cl.submit_order({"symbol": "SPY", "qty": "1", "side": "buy", "type": "limit", "time_in_force": "day",
                         "limit_price": "1", "client_order_id": "x"})
    # an earlier attempt had an unknown outcome, so the final error must say "unknown" (status 0 / >= 500), not 429
    assert ei.value.status == 0 or ei.value.status >= 500, ei.value.status


def test_engine_marks_order_rejected_while_it_is_working_at_alpaca(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.fill_fraction = 0.0
    real = env.fake.submit_order

    def accepted_then_unknown(payload):      # what AlpacaClient.submit_order raises after 504 (processed) + 429, 429, 429
        real(payload)
        raise AlpacaError(0, "outcome unknown after retries (last answer 429)")

    monkeypatch.setattr(env.fake, "submit_order", accepted_then_unknown)
    env.trader.run("decide", "t")
    monkeypatch.undo()
    working = env.fake.get_open_orders()
    row = env.store.one("SELECT status FROM orders")
    # an order is working at Alpaca but our row is terminal: nothing will ever cancel it, book it or see it
    assert not (working and row["status"] == "rejected"), (working, dict(row))


# F2: short put cap ignores the cash already securing the book's existing short puts
def test_second_short_put_is_not_secured_by_the_same_cash(env, monkeypatch):
    a, = fund(env, 1, cash=70_000.0)
    give(env, a, PUT_LOW, -1, 5.0)                    # one short 600 put, secured by 60k of the 70k cash
    stub_plans(monkeypatch, {a: Plan(d_options={PUT_LOW: -1})})
    env.trader.run("decide", "t")
    assert book_pos(env, a).get(PUT_LOW, 0) >= -1, book_pos(env, a)   # second one would need another 60k


# F3: a long put at a higher strike that already covers a short at that higher strike is reused for a new lower short
def test_long_put_covering_a_higher_short_is_not_counted_again(env, monkeypatch):
    a, = fund(env, 1, cash=10_000.0)                  # no cash to secure anything
    give(env, a, PUT_HIGH, 1, 20.0)
    give(env, a, "SPY270115P00700000", -1, 15.0)      # covered by the 720 long
    env.store.x("UPDATE books SET cash=5000 WHERE id=?", a)
    env.fake.cash = 5000 + 1 * 20 * 100 * 0 + 0       # keep the fake close; reconcile is not asserted here
    stub_plans(monkeypatch, {a: Plan(d_options={PUT_LOW: -1})})
    env.trader.run("decide", "t")
    # 720 long can only cover one short; a second short (600) is naked in the book
    assert book_pos(env, a).get(PUT_LOW, 0) == 0, book_pos(env, a)


# F4: a run that did only stops while out of sync counts as the day's run and is never retried
def test_done_stops_only_does_not_end_the_days_trading(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    env.trader.stop_book(a)
    stub_plans(monkeypatch, {b: Plan(d_shares=100)})
    at(env, 2026, 12, 15, 15, 0)
    env.fake.cash += 50.0                               # transient mismatch (cleared below)
    env.service.tick()
    first = [r["status"] for r in runs(env)]
    env.fake.cash -= 50.0
    # book a is flat at Alpaca too after the stop run; book b never traded
    at(env, 2026, 12, 15, 15, 20)
    env.service.tick()
    assert len(runs(env)) == 2 or first == ["blocked"], (first, [r["status"] for r in runs(env)])


# F5: an internal cross books a short call at once, before the shares that cover it are bought (and they may never fill)
def test_internally_crossed_short_call_is_not_booked_before_its_shares_arrive(env, monkeypatch):
    a, b = fund(env, 2)
    stub_plans(monkeypatch, {a: Plan(d_shares=100, d_options={CALL: -1}), b: Plan(d_options={CALL: 1})})
    env.fake.fill_fraction = 0.0                       # the share purchase does not fill
    env.trader.run("decide", "t")
    pos = book_pos(env, a)
    assert not (pos.get(CALL, 0) < 0 and pos.get("SPY", 0) < 100), f"book a holds a short call with {pos.get('SPY', 0)} shares: {pos}"


# F6: one activity without a timestamp stops every activity from being ingested (sort key is outside the savepoint)
def test_one_malformed_activity_does_not_block_the_others(env):
    from mich_paper import lifecycle
    bad = {"id": "bad-1", "activity_type": "JNLC", "net_amount": "5"}          # neither transaction_time, created_at nor date
    good = {"id": "good-1", "activity_type": "JNLC", "date": "2026-12-15", "transaction_time": "2026-12-15T15:00:00Z", "net_amount": "10.0"}
    before = env.store.unallocated
    try:
        lifecycle.process(env.store, [bad, good], init_ts="2026-12-14T00:00:00Z", event=lambda *a, **k: None)
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"process raised {type(e).__name__}: {e}")
    assert env.store.unallocated == before + 10.0


# F5b: Stop of book b (short call still open) + new book a entering the same collar: the call is crossed and booked at once, the
# share leg cancels to a zero net, is "not crossed" and therefore never sent: a ends with a short call and no shares, nothing goes to Alpaca
def test_stop_plus_new_entry_same_call_leaves_the_new_book_with_a_naked_short_call(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, b, "SPY", 100, 700.0)
    give(env, b, CALL, -1, 3.0)
    env.trader.stop_book(b)
    stub_plans(monkeypatch, {a: Plan(d_shares=100, d_options={CALL: -1})})
    env.trader.run("decide", "t")
    pos = book_pos(env, a)
    assert not (pos.get(CALL, 0) < 0 and pos.get("SPY", 0) < 100), f"book a: {pos}; sent: {[(o['symbol'], o['side'], o['qty']) for o in env.fake.sent]}"


# (passes) a half-applied activity is rolled back completely and booked exactly once when retried
def test_error_row_retry_is_all_or_nothing(env, monkeypatch):
    from mich_paper import lifecycle
    from mich_paper.db import Store
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, a, CALL, -1, 3.0)
    give(env, b, "SPY", 100, 700.0)
    give(env, b, CALL, -1, 3.0)
    act = {"id": "asn-1", "activity_type": "OPASN", "symbol": CALL, "qty": "2", "transaction_time": "2026-12-15T15:00:00Z"}
    real = Store.apply_fill
    n = {"i": 0}

    def flaky(self, *a, **k):
        n["i"] += 1
        if n["i"] == 3:
            raise RuntimeError("disk")
        return real(self, *a, **k)

    monkeypatch.setattr(Store, "apply_fill", flaky)
    before = (dict(book_pos(env, a)), dict(book_pos(env, b)), env.store.q("SELECT cash FROM books ORDER BY id")[0]["cash"])
    with env.store.tx():
        assert lifecycle.process(env.store, [act], init_ts="2026-12-14T00:00:00Z", event=lambda *x, **k: None) == {"error": 1}
    assert (book_pos(env, a), book_pos(env, b), env.store.q("SELECT cash FROM books ORDER BY id")[0]["cash"]) == before
    monkeypatch.setattr(Store, "apply_fill", real)
    with env.store.tx():
        assert lifecycle.process(env.store, [act], init_ts="2026-12-14T00:00:00Z", event=lambda *x, **k: None) == {"lifecycle": 1}
    assert book_pos(env, a) == {} and book_pos(env, b) == {}


# (passes) retries are bounded: a day that is blocked / market_closed is tried max_attempts times, nothing is sent
@pytest.mark.parametrize("how", ["blocked", "market_closed"])
def test_retry_loop_is_bounded_and_sends_nothing(env, how):
    env.start()
    if how == "blocked":
        env.store.set_flag("needs_reinit", True, "x")
    else:
        env.fake.open = False
    calls = {"n": 0}
    real = env.fake.get_account

    def counted():
        calls["n"] += 1
        return real()
    env.fake.get_account = counted
    for h in range(15, 21):
        for m in range(0, 60, 1):
            at(env, 2026, 12, 15, h, m)
            env.service.tick()
    assert len(runs(env)) == env.cfg.max_attempts and not env.fake.sent
    assert calls["n"] < 60, calls
