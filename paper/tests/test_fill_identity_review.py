"""Adversarial review of the fill-identity fix. Tests named test_review_* are expected to FAIL on the code under review;
test_held_* document what was attacked and held up (they pass)."""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import timedelta

import pytest

from mich_paper import engine as eng
from mich_paper import snapshot
from mich_paper.alpaca import AlpacaError
from mich_paper.engine import Refused
from mich_paper.strategies import Plan

from conftest import env  # noqa: F401
from test_engine import CALL, alpaca_matches_books, book_pos, fund, give, stub_plans
from test_fill_identity import Flaky, fills, lost_submit, only_order


def foreign_looks_foreign(env, monkeypatch, flaky):
    """get_order for the liquidation order answers (as real Alpaca would) with an order that is not ours; our own order
    is only reachable when the by-id lookup is up."""
    real = env.fake.get_order

    def get_order(oid):
        flaky.calls["id"] += 1
        if str(oid).startswith("x"):
            return {"id": oid, "client_order_id": "someone-else", "symbol": "SPY", "side": "sell", "status": "filled"}
        if flaky.by_id_down:
            raise AlpacaError(503, "unavailable")
        return real(oid)

    monkeypatch.setattr(env.fake, "get_order", get_order)


# ---- foreign fill vs our unbooked fill: foreign fill is booked before the identified own order is booked --------------------------------------
def test_review_foreign_fill_booked_against_holdings_that_still_include_our_unbooked_sale(env, monkeypatch):
    """Cid lookup is down, id lookup works. Our (lost-answer) sale of A's 100 SPY filled first, then Alpaca liquidated 100 more.
    identify() links our order but leaves booking to sync_orders pass 2; the foreign fill that follows in the same ingest is
    booked at once, pro rata over A:100 + B:100 -> A -50, B -50; then our sale books A -100 -> A = -50 (short!), B = +50."""
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100), b: Plan()})
    flaky = Flaky(env, monkeypatch)
    flaky.by_cid_down = True
    flaky.by_id_down = True
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    assert only_order(env)["alpaca_id"] is None and env.fake.positions == {"SPY": 100}
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)                 # later than our fill
    assert "SPY" not in env.fake.positions
    foreign_looks_foreign(env, monkeypatch, flaky)
    flaky.by_id_down = False                              # by cid still down: identify() is the only way to our order
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert book_pos(env, a) == {} and book_pos(env, b) == {}, (book_pos(env, a), book_pos(env, b))
    alpaca_matches_books(env)


def test_review_foreign_fill_bigger_than_our_lost_order_is_booked_while_our_fill_is_held(env, monkeypatch):
    """All lookups down. Our lost sale of 50 (book A) filled first; Alpaca then liquidated 120. The 120 cannot be ours
    (qty > 50) so it is booked as foreign at once against A:100 B:100 (we have not booked our 50 yet). Correct (as with
    working lookups, see the control test): A 50 -> liquidation pro rata over A50/B100 -> A 10, B 20."""
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-50), b: Plan()})
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 120, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    flaky.up()
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert (book_pos(env, a), book_pos(env, b)) == ({"SPY": 10}, {"SPY": 20}), (book_pos(env, a), book_pos(env, b))
    alpaca_matches_books(env)


def test_held_control_same_events_with_working_lookups_give_a10_b20(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, b, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-50), b: Plan()})
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 120, 699.0)
    flaky.up()
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert (book_pos(env, a), book_pos(env, b)) == ({"SPY": 10}, {"SPY": 20})


# ---- a book is not released while an identified fill is not booked yet ----------------------------------------------------
def _lost_buy_identified_but_booking_fails(env, monkeypatch):
    """New book, no positions. Its opening buy of 100 SPY is accepted and filled, the answer is lost. At the sync the order is
    identified from the fill and stored as 'filled', but booking it fails (a database error): booked_qty stays 0."""
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    flaky.by_id_down = False
    real_book, broken = eng.Trader._book_fills, {"on": True}

    def book(self, row, alp):
        if broken["on"]:
            raise sqlite3.OperationalError("disk I/O error")
        return real_book(self, row, alp)

    monkeypatch.setattr(eng.Trader, "_book_fills", book)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    o = only_order(env)
    assert o["alpaca_id"] and o["status"] == "filled" and o["filled_qty"] == 100 and o["booked_qty"] == 0   # the premise
    return a, broken


def test_review_stop_does_not_release_the_book_while_an_identified_fill_is_not_booked(env, monkeypatch):
    a, broken = _lost_buy_identified_but_booking_fails(env, monkeypatch)
    with pytest.raises(Refused, match="still working"):
        env.trader.stop_book(a)
    assert env.store.book(a)["status"] == "running"       # the 200k cash was not handed back while 100 SPY were bought for it
    env.trader.finalise_stops()
    assert env.store.book(a)["status"] == "running"


def test_review_the_fill_is_booked_to_its_book_once_booking_works_again(env, monkeypatch):
    a, broken = _lost_buy_identified_but_booking_fails(env, monkeypatch)
    try:
        env.trader.stop_book(a)
    except Refused:
        pass
    broken["on"] = False
    env.fake.clock_now += timedelta(minutes=10)
    assert env.trader.sync() is True
    booked = {r["book_id"]: r["q"] for r in env.store.q("SELECT book_id, SUM(qty) q FROM fills WHERE source='run' GROUP BY book_id")}
    assert booked == {a: 100} and env.events("fill_for_stopped_book") == []
    assert env.trader.reconcile()["ok"]
    assert env.trader.stop_book(a)["status"] == "stopping"   # and the book can then be stopped normally (it holds the shares)


# ---- valuation: valuation ---------------------------------------------------------------------------------------------
def test_review_option_with_an_empty_snapshot_is_valued_at_zero_not_at_its_entry_price(env, monkeypatch):
    """quote_of({}) -> Quote(0,0,0) -> mid 0.0 is a 'mark', so the short call is a liability of 0 in NAV and page alike and
    marks_missing stays empty. Same silent too-low/too-high number the fix set out to remove."""
    a, = fund(env, 1)
    give(env, a, CALL, -1, 5.0)
    give(env, a, "SPY", 100, 700.0)
    real = env.fake.get_option_snapshots
    monkeypatch.setattr(env.fake, "get_option_snapshots", lambda syms: {s: ({} if s == CALL else v) for s, v in real(syms).items()})
    env.trader.mark_nav("eod")
    book = snapshot.build(env.store, next_run=None, trader_started="x")["books"][0]
    assert book["marks_missing"] == [CALL], book["marks_missing"]


def test_review_nan_mark_shows_nan_position_and_breaks_strict_json(env):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    env.store.setj("marks", {"day": "2026-12-14", "at": "x", "marks": {"SPY": math.nan}})
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    book = st["books"][0]
    assert book["marks_missing"] == ["SPY"] and book["value"] == pytest.approx(200_000.0)     # the valuation side copes
    json.dumps(st, allow_nan=False)          # but the position row carries mark/value NaN (a strict parser rejects the file)
    assert book["positions"][0]["mark"] is None


def test_held_marks_stay_inf_free_for_stopped_book_and_short_option_entry_price(env):
    a, = fund(env, 1)
    give(env, a, CALL, -2, 5.0)
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    b = st["books"][0]
    assert b["marks_missing"] == [CALL] and b["value"] == pytest.approx(b["cash"] - 2 * 100 * 5.0, abs=0.01)
    json.dumps(st, allow_nan=False)


# ---- attacked and held up -------------------------------------------------------------------------------------------------
def test_held_partial_fill_identified_then_rest_fills_later_is_booked_once(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 300, 700.0)
    give(env, b, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-60), b: Plan(d_shares=-40)})
    env.fake.fill_fraction = 0.5
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
    flaky = Flaky(env, monkeypatch)
    flaky.by_cid_down = True
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    o = env.store.one("SELECT * FROM orders ORDER BY id LIMIT 1")
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()                                    # identified by id, half booked
    env.fake.fill_rest(o["cid"])
    env.fake.clock_now += timedelta(minutes=5)
    flaky.up()
    assert env.trader.sync() is True
    for _ in range(2):
        env.fake.clock_now += timedelta(minutes=5)
        assert env.trader.sync() is True
    got = {r["book_id"]: r["q"] for r in env.store.q("SELECT book_id, SUM(qty) q FROM fills WHERE source='run' GROUP BY book_id")}
    assert got == {a: -60, b: -40} and fills(env, "foreign_fill") == []


def test_held_held_fill_released_when_order_found_by_cid_is_booked_once(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    for _ in range(3):
        env.fake.clock_now += timedelta(minutes=3)
        env.trader.sync()
    flaky.by_cid_down = False
    env.fake.clock_now += timedelta(minutes=3)
    env.trader.sync()                                    # order found by cid while the by-id lookup is still down
    flaky.up()
    for _ in range(3):
        env.fake.clock_now += timedelta(minutes=3)
        assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1 and fills(env, "foreign_fill") == []
    alpaca_matches_books(env)


def test_held_exception_inside_identify_holds_instead_of_booking_foreign(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    monkeypatch.setattr(env.fake, "get_order", lambda oid: (_ for _ in ()).throw(TimeoutError("raw timeout")))
    env.fake.clock_now += timedelta(minutes=3)
    env.trader.sync()
    assert fills(env, "foreign_fill") == [] and book_pos(env, a) == {"SPY": 300}
    assert env.store.one("SELECT handled FROM activities WHERE type='FILL'")["handled"] == "held"


def test_held_stopping_book_with_positions_not_released_while_identified_sale_unbooked(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    assert env.trader.stop_book(a)["status"] == "stopping"
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    real = env.fake.get_order
    n = {"c": 0}

    def once(oid):
        n["c"] += 1
        if n["c"] == 1:
            return real(oid)
        raise AlpacaError(503, "x")

    monkeypatch.setattr(env.fake, "get_order", once)
    flaky.by_cid_down = True
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.eod()
    assert env.store.book(a)["status"] == "stopping" and book_pos(env, a) == {"SPY": 100}
    monkeypatch.setattr(env.fake, "get_order", real)
    flaky.up()
    env.trader.eod()
    assert env.store.book(a)["status"] == "stopped" and len(fills(env, "run")) == 1


import random


@pytest.mark.parametrize("seed", range(40))
def test_held_random_outages_own_orders_only_book_exactly_once(env, monkeypatch, seed):
    """Own lost orders (partial and full fills, two books), random failures of each lookup at every call, restarts of the
    process state between syncs: books must end equal to Alpaca with exactly one 'run' booking per order qty."""
    rnd = random.Random(seed)
    a, b = fund(env, 2)
    give(env, a, "SPY", 300, 700.0)
    give(env, b, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-60), b: Plan(d_shares=-40)})
    if rnd.random() < 0.5:
        env.fake.fill_fraction = 0.5
        monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
    real_cid, real_id = env.fake.get_order_by_cid, env.fake.get_order
    p = {"v": 1.0}

    def flaky(fn, nf):
        def g(x):
            if rnd.random() < p["v"]:
                raise AlpacaError(rnd.choice([0, 503, 429]), "x") if (rnd.random() < 0.7 or not nf) else eng.NotFound(404, "nf")
            return fn(x)
        return g

    monkeypatch.setattr(env.fake, "get_order_by_cid", flaky(real_cid, True))
    monkeypatch.setattr(env.fake, "get_order", flaky(real_id, False))
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    o = env.store.one("SELECT * FROM orders ORDER BY id LIMIT 1")
    for i in range(6):
        p["v"] = max(0.0, 1.0 - 0.2 * i) if rnd.random() < 0.8 else 0.5
        env.fake.clock_now += timedelta(minutes=rnd.choice([1, 5, 30, 90]))
        if i == 2 and env.fake.orders[env.fake.by_cid[o["cid"]]]["status"] == "partially_filled":
            env.fake.fill_rest(o["cid"])
        try:
            env.trader.sync()
        except AlpacaError:
            pass            # check_identity does not catch a failing get_order (pre-existing)
    p["v"] = 0.0
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()
    env.trader.sync()
    assert fills(env, "foreign_fill") == []
    spy = env.fake.positions.get("SPY", 0)
    assert book_pos(env, a).get("SPY", 0) + book_pos(env, b).get("SPY", 0) == spy
    ordq = sum(r["booked_qty"] for r in env.store.q("SELECT booked_qty FROM orders"))
    assert -sum(f["qty"] for f in fills(env, "run")) == ordq == 500 - spy
    alpaca_matches_books(env)
