"""Tests from the third independent review of the fill-identity fix (a fresh reviewer attacked commit 50dfc00, fake Alpaca only).
The first five pinned its findings (none critical or high): Stop and the decide run clear a flag that was only a held fill their own
settling has just resolved; a book is not released while an order of it that Alpaca has not shown could still turn up; settling does
not cancel an order that is already filled; a held fill is released as foreign once an unsent order is a day old. The test_r3_held_*
tests are attacks that held up."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mich_paper.alpaca import AlpacaError
from mich_paper.engine import Refused
from mich_paper.strategies import Plan

from conftest import env  # noqa: F401
from test_engine import alpaca_matches_books, book_pos, fund, give, stub_plans
from test_fill_identity import Flaky, fills, only_order
from test_fill_identity_review2 import plant_order


# ---- R3-1: 'unsent' order + a genuine liquidation whose order Alpaca will not return --------------------------------------------------
def test_r3_unsent_order_still_holds_a_foreign_fill_two_days_when_the_lookup_says_not_found(env, monkeypatch):
    """review2 R2 pinned: an 'unsent' order must not make foreign fills wait. It only held up in that test because get_order was
    patched to return an order that is 'someone else's'. With the fake's own liquidate() helper (order id 'x..', get_order ->
    NotFound, the same answer the author's own tests use for 'a foreign order') the fill is held for as long as the unsent order is
    'unresolved' (2 days): out_of_sync, decide runs degrade to stops-only, Start/Stop blocked.
    Held while the unsent order is under a day old (a fill whose order Alpaca will not return is not called foreign on a guess); foreign once it is older."""
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    plant_order(env, "mich-never-sent", "SPY", "sell", 50, {a: -50}, at_alpaca=False)
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert only_order(env)["status"] == "unsent"
    env.fake.clock_now += timedelta(hours=2)
    assert env.trader.sync() is False and book_pos(env, a) == {"SPY": 100}      # an unsent order of the same day could still be this fill's
    env.fake.clock_now += timedelta(days=1)                                      # day orders cannot fill a day later: the hold ends
    ok = env.trader.sync()
    assert ok is True and book_pos(env, a) == {}, (ok, book_pos(env, a), env.store.get("flag_out_of_sync_reason"))


# ---- R3-2: Stop is refused (critical stop_refused event) for a condition its own settle step has just cured --------------------------
def test_r3_stop_refused_because_a_fill_is_held_for_an_order_that_stop_itself_just_cancelled(env, monkeypatch):
    """Book A holds 200 SPY. Its sale of 50 stays open at Alpaca (cancel fails once). A genuine liquidation of 100 arrives; at the
    next sync it is held (our order in SPY is still working) and the books go out_of_sync. The operator presses Stop on A:
    stop_book settles open orders (cancel now works, order -> canceled), but never retries the held fill, so stop_blocked_reason
    sees 'book holds 200 SPY, Alpaca holds 100' and refuses (critical 'stop_refused'). A sync() at this moment books the
    liquidation as foreign and everything matches. Expected: Stop works (or re-syncs first). Observed: Refused."""
    a, = fund(env, 1)
    give(env, a, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-50)})
    env.fake.fill_fraction = 0.0                                      # the order rests at Alpaca
    real_cancel = env.fake.cancel_order
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: (_ for _ in ()).throw(AlpacaError(503, "unavailable")))
    env.trader.run("decide", "t")
    assert only_order(env)["status"] == "new"
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    assert env.trader.sync() is False
    assert env.store.one("SELECT handled FROM activities WHERE type='FILL'")["handled"] == "held"
    monkeypatch.setattr(env.fake, "cancel_order", real_cancel)         # the cancel works from now on
    try:
        out = env.trader.stop_book(a)
    except Refused as e:
        pytest.fail(f"Stop refused: {e}; a sync now would book the liquidation as foreign and clear out_of_sync "
                    f"(held={env.store.one('SELECT COUNT(*) n FROM activities WHERE handled=\"held\"')['n']}, "
                    f"order={only_order(env)['status']})")
    assert out["status"] in ("stopping", "stopped")


# ---- R3-3: the scheduled run is spoiled by a flux its own settle step removes ------------------------------------------------------
def test_r3_decide_run_goes_stops_only_for_a_held_fill_whose_cause_the_run_itself_cancels(env, monkeypatch):
    """Same set-up as R3-2 (an open order of ours in SPY that could not be cancelled, then a liquidation). Next day's decide run:
    sync() holds the fill (order still open) -> out_of_sync -> stops_only; then the run cancels/books the order. The run can
    only do stops now; the state stays out_of_sync until the next sync() (eod), and Start is refused meanwhile.
    Expected (weaker than perfect): after the run's own settle step the flag is cleared when nothing is wrong any more.
    Observed: out_of_sync still set after a run that ended with everything settled."""
    a, = fund(env, 1)
    give(env, a, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan()})
    env.fake.fill_fraction = 0.0
    plant_order(env, "mich-open", "SPY", "sell", 50, {a: -50}, at_alpaca=False)
    o = env.fake.submit_order({"symbol": "SPY", "qty": "50", "side": "sell", "type": "limit", "time_in_force": "day",
                               "limit_price": "9999.00", "client_order_id": "mich-open"})
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.run("decide", "t")                                      # sync: order linked (new), fill held; settle: cancelled
    assert only_order(env)["status"] == "canceled"
    assert not env.store.flag("out_of_sync"), env.store.get("flag_out_of_sync_reason")


# ---- R3-4: a late-appearing 'unsent' order of a book that was stopped meanwhile -----------------------------------------------------
def test_r3_unsent_order_materialises_after_its_book_was_stopped_fill_is_dropped_and_books_stay_wrong(env, monkeypatch):
    """A buy of 100 SPY for book A is 'planned' (submit answer lost) and Alpaca says NotFound for >2 minutes -> 'unsent', which
    counts as terminal, so Stop releases A at once (no positions, no open order). The order then turns up at Alpaca and fills. The
    fill is identified (unsent orders can be matched) but _book_fills refuses it ('fill_for_stopped_book'), sets booked_qty=filled
    and the shares are in no book: out_of_sync that no later sync can clear (re-init needs a flat account).
    Expected: Stop must not release a book while an 'unsent' order of it can still be matched (it is looked for for 2 days).
    Observed: book stopped, fill unbooked."""
    a, = fund(env, 1)
    plant_order(env, "mich-late", "SPY", "buy", 100, {a: 100}, at_alpaca=False)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert only_order(env)["status"] == "unsent"
    stopped = env.trader.stop_book(a)["status"]
    env.fake.submit_order({"symbol": "SPY", "qty": "100", "side": "buy", "type": "limit", "time_in_force": "day",
                           "limit_price": "700.00", "client_order_id": "mich-late"})
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    o = only_order(env)
    assert stopped != "stopped", (f"book released while an unsent order of it could still appear; afterwards order booked_qty={o['booked_qty']}/"
                                  f"{o['filled_qty']}, book positions {book_pos(env, a)}, alpaca {env.fake.positions}, "
                                  f"events {[e['kind'] for e in env.events() if e['kind'] == 'fill_for_stopped_book']}, "
                                  f"out_of_sync={env.store.flag('out_of_sync')}: {env.store.get('flag_out_of_sync_reason')}")


# ---- R3-5: noise: settle cancels orders that are already filled --------------------------------------------------------------------
def test_r3_settle_open_orders_tries_to_cancel_a_filled_order_whose_booking_is_pending(env, monkeypatch):
    """_open_orders() now also returns filled-but-unbooked orders, and _settle_open_orders cancels every one of them. Alpaca answers
    422 to a cancel of a filled order -> 'order_cancel_failed' warning (notified) for a perfectly normal state. Expected: no cancel
    for an order whose status is terminal."""
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    real_book = env.trader._book_fills
    monkeypatch.setattr(env.trader, "_book_fills", lambda row, alp: (_ for _ in ()).throw(RuntimeError("db hiccup")))
    env.trader.run("decide", "t")
    monkeypatch.setattr(env.trader, "_book_fills", real_book)
    o = only_order(env)
    assert o["status"] == "filled" and o["booked_qty"] == 0
    calls = []

    def cancel(oid):
        calls.append(oid)
        raise AlpacaError(422, "order is not cancelable")

    monkeypatch.setattr(env.fake, "cancel_order", cancel)
    env.trader._settle_open_orders()
    assert calls == [], f"cancel sent for a filled order {calls}; events: {[e['kind'] for e in env.events('order_cancel_failed')]}"


# ---- attacks that held up ---------------------------------------------------------------------------------------------------------
def test_r3_held_foreign_fill_is_booked_once_when_the_open_order_settles(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-50)})
    env.fake.fill_fraction = 0.0
    real_cancel = env.fake.cancel_order
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
    env.trader.run("decide", "t")
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    for _ in range(3):
        env.fake.clock_now += timedelta(minutes=10)
        assert env.trader.sync() is False
    monkeypatch.setattr(env.fake, "cancel_order", real_cancel)
    env.fake.cancel_order(only_order(env)["alpaca_id"])
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 100} and len(fills(env, "foreign_fill")) == 1
    for _ in range(2):
        env.fake.clock_now += timedelta(hours=1)
        assert env.trader.sync() is True
    assert len(fills(env, "foreign_fill")) == 1
    alpaca_matches_books(env)


def test_r3_held_fill_events_do_not_spam_within_one_sync(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-50)})
    env.fake.fill_fraction = 0.0
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
    env.trader.run("decide", "t")
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert len(env.events("fill_held")) == 1


def test_r3_held_first_decide_attempt_heals_by_itself(env, monkeypatch):
    """R3-3 control: the first decide attempt books the held fill by itself, no second attempt needed."""
    a, = fund(env, 1)
    give(env, a, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan()})
    env.fake.fill_fraction = 0.0
    plant_order(env, "mich-open", "SPY", "sell", 50, {a: -50}, at_alpaca=False)
    env.fake.submit_order({"symbol": "SPY", "qty": "50", "side": "sell", "type": "limit", "time_in_force": "day",
                           "limit_price": "9999.00", "client_order_id": "mich-open"})
    env.fake.clock_now += timedelta(seconds=5)
    env.fake.liquidate("SPY", 100, 699.0)
    env.fake.clock_now += timedelta(minutes=10)
    r1 = env.trader.run("decide", "t")
    assert r1["status"] != "blocked" and not env.store.flag("out_of_sync")      # the first attempt itself heals (it used to need a second one)
    assert book_pos(env, a) == {"SPY": 100}
