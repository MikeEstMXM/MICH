"""Tests from the second independent review of the fill-identity fix (a fresh reviewer attacked commit 672d647, fake Alpaca only).
The test_review2_* tests were failing on that commit and pin the fixes (a foreign fill waits for our orders that are still working or
unbooked in its symbol, but not for an order Alpaca says never existed; a held fill is asked about again in the same sync);
the test_held2_* tests are attacks that held up."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mich_paper import lifecycle
from mich_paper.alpaca import AlpacaError
from mich_paper.strategies import Plan

from conftest import env  # noqa: F401
from test_engine import alpaca_matches_books, book_pos, fund, give, stub_plans
from test_fill_identity import Flaky, fills, only_order


def plant_order(env, cid, symbol, side, qty, requests, *, at_alpaca=True):
    """An order of ours with no Alpaca id (its submit answer was lost); at_alpaca: Alpaca did accept and fill it at the mid."""
    if at_alpaca:
        env.fake.submit_order({"symbol": symbol, "qty": str(qty), "side": side, "type": "limit", "time_in_force": "day",
                               "limit_price": "700.00", "client_order_id": cid})
    now = env.trader.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    env.store.x("INSERT INTO orders(run_id,phase,cid,symbol,side,qty,intent,limit_price,requests,status,created_at,updated_at) "
                "VALUES(NULL,'B',?,?,?,?,NULL,700.0,?,'planned',?,?)", cid, symbol, side, qty, json.dumps(requests, sort_keys=True), now, now)


# ---- R1: an order we HAVE an id for, whose fills we have not read yet, is 'in flux' too ----------------------------------------
def test_review2_foreign_fill_booked_while_a_known_order_of_ours_has_unread_fills(env, monkeypatch):
    """Our sale of A's 100 SPY is accepted (we have its Alpaca id; the answer said 'new', 0 filled) and fills a moment later.
    Reading orders by id fails (503) except for check_identity's one call. Alpaca then liquidates 100 more. The own FILL is
    'own_fill' (left to the order), the liquidation is 'foreign' at once: no order of ours is unresolved and booked_qty ==
    filled_qty (both stale 0), so it is booked pro rata over A100/B100; then our sale books A -100.
    Expected A {} / B {} (as with working lookups). Observed A -50 (short) / B +50, and reconcile says ok (the sums match)."""
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100), b: Plan()})
    real_submit, real_get = env.fake.submit_order, env.fake.get_order

    def submit(p):                                       # the answer says 'new' (as Alpaca's does); the fill follows a moment later
        o = real_submit(p)
        return {**o, "status": "new", "filled_qty": "0", "filled_avg_price": None}

    def down(oid):
        raise AlpacaError(503, "unavailable")

    monkeypatch.setattr(env.fake, "submit_order", submit)
    monkeypatch.setattr(env.fake, "get_order", down)
    env.trader.run("decide", "t")
    monkeypatch.setattr(env.fake, "submit_order", real_submit)
    o = only_order(env)
    assert o["alpaca_id"] and o["filled_qty"] == 0 and env.fake.positions == {"SPY": 100}    # a known order whose fill is unread
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    calls = {"n": 0}

    def first_only(oid):                                 # check_identity's lookup works; sync_orders' and identify's do not
        calls["n"] += 1
        if calls["n"] > 1:
            raise AlpacaError(503, "unavailable")
        return real_get(oid)

    monkeypatch.setattr(env.fake, "get_order", first_only)
    env.trader.sync()
    monkeypatch.setattr(env.fake, "get_order", real_get)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert env.trader.reconcile()["ok"]                  # the books' sums match Alpaca: nothing flags the wrong split
    assert (book_pos(env, a), book_pos(env, b)) == ({}, {}), (book_pos(env, a), book_pos(env, b))
    alpaca_matches_books(env)


def test_review2_same_race_without_any_outage_partial_fill_then_foreign_fill_between_sync_orders_and_activities(env, monkeypatch):
    """No lookup fails. Our sale of A's 100 is half filled and left open. In the window between sync_orders (reads 50/100) and
    get_activities, the other 50 fill and Alpaca liquidates 100 more. Own FILL: own_fill (unbooked); liquidation: foreign
    (DB says booked == filled), allocated over A50/B100. Expected A {} / B {}; observed A -33 / B +33."""
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100), b: Plan()})
    env.fake.fill_fraction = 0.5
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)            # stays open at Alpaca
    env.trader.run("decide", "t")
    o = only_order(env)
    assert o["status"] == "partially_filled" and o["booked_qty"] == 50 and book_pos(env, a) == {"SPY": 50}
    env.fake.clock_now += timedelta(minutes=10)
    real_acts, done = env.fake.get_activities, {"v": False}

    def acts(after=None, activity_types=None):
        if not done["v"]:
            done["v"] = True
            env.fake.fill_rest(o["cid"])
            env.fake.liquidate("SPY", 100, 699.0)
        return real_acts(after, activity_types)

    monkeypatch.setattr(env.fake, "get_activities", acts)
    env.trader.sync()
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert (book_pos(env, a), book_pos(env, b)) == ({}, {}), (book_pos(env, a), book_pos(env, b))


# ---- R2: a never-created order holds genuine foreign fills for two days -----------------------------------------------------------
def test_review2_foreign_fill_is_held_for_two_days_by_an_order_alpaca_says_it_never_saw(env, monkeypatch):
    """A 'planned' order that never reached Alpaca (crash between INSERT and send, run failed mid-phase) becomes 'unsent' after
    2 min of by-cid NotFound answers, but stays 'unresolved' for 2 days. A genuine foreign fill (Alpaca's own liquidation) in
    the same symbol, whose order Alpaca identifies as not ours, is held all that time: out_of_sync, every decide run blocked,
    Stop refused. Both lookups work and give a definite answer; expected: booked as foreign at the next sync."""
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    plant_order(env, "mich-never-sent", "SPY", "sell", 50, {a: -50}, at_alpaca=False)
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    real_get = env.fake.get_order
    monkeypatch.setattr(env.fake, "get_order", lambda oid: ({"id": oid, "client_order_id": "someone-else", "symbol": "SPY", "side": "sell", "status": "filled"}
                                                           if str(oid).startswith("x") else real_get(oid)))
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert only_order(env)["status"] == "unsent"
    env.fake.clock_now += timedelta(days=1)
    ok = env.trader.sync()
    assert ok is True and book_pos(env, a) == {}, (ok, book_pos(env, a), env.store.get("flag_out_of_sync_reason"))


# ---- R3 (low): held although everything resolves within the same sync ------------------------------------------------------------------
def test_review2_fill_held_by_an_unbooked_order_is_not_retried_after_the_order_is_booked_in_the_same_sync(env, monkeypatch):
    """Booking of our (known, filled) order fails during the first sync_orders and works in the second one of the same sync().
    The foreign fill in between is held (order unbooked), and is not looked at again after sync_orders #2 has booked the order:
    sync() ends out_of_sync with a critical 'books do not match' alert although nothing is wrong any more."""
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100), b: Plan()})
    real_book = env.trader._book_fills

    def bad(row, alp):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(env.trader, "_book_fills", bad)
    env.trader.run("decide", "t")
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)                # get_order of x... is NotFound in the fake: a failed lookup
    real_so, n = env.trader.sync_orders, {"n": 0}

    def so():
        real_so()
        n["n"] += 1
        if n["n"] == 1:
            monkeypatch.setattr(env.trader, "_book_fills", real_book)

    monkeypatch.setattr(env.trader, "sync_orders", so)
    env.fake.clock_now += timedelta(minutes=10)
    ok = env.trader.sync()
    assert only_order(env)["booked_qty"] == 100
    assert ok is True, (ok, env.store.get("flag_out_of_sync_reason"))


# ---- attacked and held up -----------------------------------------------------------------------------------------------------------
def test_held2_two_lost_orders_same_symbol_each_fill_goes_to_its_own_order(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 300, 700.0)
    give(env, b, "SPY", 200, 700.0)
    plant_order(env, "mich-x1", "SPY", "sell", 100, {a: -100})
    env.fake.clock_now += timedelta(seconds=3)
    plant_order(env, "mich-x2", "SPY", "sell", 50, {b: -50})
    ids = {o["client_order_id"]: o["id"] for o in env.fake.orders.values()}
    real_id = env.fake.get_order
    only = {"id": ids["mich-x2"]}

    def get_order(oid):                                  # only the second order can be read by id; nothing by cid
        if only["id"] and oid != only["id"]:
            raise AlpacaError(503, "x")
        return real_id(oid)

    monkeypatch.setattr(env.fake, "get_order", get_order)
    monkeypatch.setattr(env.fake, "get_order_by_cid", lambda c: (_ for _ in ()).throw(AlpacaError(503, "x")))
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300} and book_pos(env, b) == {"SPY": 150}
    only["id"] = None
    env.fake.clock_now += timedelta(minutes=5)
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and book_pos(env, b) == {"SPY": 150} and fills(env, "foreign_fill") == []


def test_held2_exception_right_after_booking_inside_identify_never_double_books(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    plant_order(env, "mich-x1", "SPY", "sell", 100, {a: -100})
    flaky = Flaky(env, monkeypatch)
    flaky.by_cid_down = True
    real_event = env.trader.event

    def ev(level, kind, msg, **d):
        if kind == "fill_identified":
            raise RuntimeError("boom")
        return real_event(level, kind, msg, **d)

    monkeypatch.setattr(env.trader, "event", ev)
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 200}              # booked once, activity not lost
    monkeypatch.setattr(env.trader, "event", real_event)
    env.fake.clock_now += timedelta(minutes=5)
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1 and fills(env, "foreign_fill") == []


def test_held2_nested_tx_rolls_back_the_inner_work_only(env):
    s = env.store
    with s.tx():
        s.set("k1", "a")
        with pytest.raises(ValueError):
            with s.tx():
                s.set("k2", "b")
                raise ValueError
        s.set("k3", "c")
    assert (s.get("k1"), s.get("k2"), s.get("k3")) == ("a", None, "c") and not s.db.in_transaction
    with pytest.raises(ValueError):
        with s.tx():
            s.set("k4", "d")
            with s.tx():
                s.set("k5", "e")
            raise ValueError
    assert s.get("k4") is None and s.get("k5") is None and not s.db.in_transaction


def test_held2_process_without_an_outer_transaction_still_books_a_linked_order_once(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    plant_order(env, "mich-x1", "SPY", "sell", 100, {a: -100})
    env.fake.clock_now += timedelta(minutes=5)
    acts = env.fake.get_activities()
    for _ in range(2):
        lifecycle.process(env.store, acts, init_ts="2026-01-01T00:00:00Z", event=env.trader.event, identify=env.trader._identify_fill)
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1
