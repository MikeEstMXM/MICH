"""A fill is booked exactly once, to the right book, whichever lookup fails and for however long; a book's value agrees with its NAV.

Regression tests for two defects found in the 2026-12-24 survey:
1. An order is accepted and filled, the submit answer is lost, and at the next sync the lookup by client_order_id fails. The fill
   was booked as a foreign fill (its order id was unknown) and again from the order once the lookup worked.
2. snapshot.py valued shares with no stored mark at 0, so a $200,000 book showed $130,000 while the NAV was right.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mich_paper import engine as eng
from mich_paper import snapshot
from mich_paper.alpaca import AlpacaError, NotFound
from mich_paper.db import Store
from mich_paper.engine import Refused, Trader
from mich_paper.strategies import Plan

from conftest import env  # noqa: F401
from test_engine import CALL, alpaca_matches_books, book_pos, fund, give, stub_plans


class Flaky:
    """Switches the two ways of finding one of our orders on and off: by client_order_id and by Alpaca id."""

    def __init__(self, env, monkeypatch, kind=AlpacaError):
        self.env, self.kind = env, kind
        self.by_cid_down = self.by_id_down = False
        self.calls = {"cid": 0, "id": 0}
        real_cid, real_id = env.fake.get_order_by_cid, env.fake.get_order

        def by_cid(cid):
            self.calls["cid"] += 1
            if self.by_cid_down:
                raise self.kind(503, "unavailable")
            return real_cid(cid)

        def by_id(oid):
            self.calls["id"] += 1
            if self.by_id_down:
                raise self.kind(503, "unavailable")
            return real_id(oid)

        monkeypatch.setattr(env.fake, "get_order_by_cid", by_cid)
        monkeypatch.setattr(env.fake, "get_order", by_id)

    def down(self):
        self.by_cid_down = self.by_id_down = True

    def up(self):
        self.by_cid_down = self.by_id_down = False


def lost_submit(env, monkeypatch):
    """The next order is accepted (and fills), but the answer never arrives."""
    real = env.fake.submit_order

    def submit(p):
        real(p)
        raise AlpacaError(0, "network error: TimeoutError")

    monkeypatch.setattr(env.fake, "submit_order", submit)
    return lambda: monkeypatch.setattr(env.fake, "submit_order", real)


def sells_100_with_lost_answer(env, monkeypatch, books=None):
    """Books hold SPY; the run sells 100, Alpaca fills it, the submit answer is lost and every lookup is down."""
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    return flaky


def fills(env, source=None):
    sql, args = "SELECT book_id, qty, source FROM fills", ()
    if source:
        sql, args = sql + " WHERE source=?", (source,)
    return [dict(r) for r in env.store.q(sql + " ORDER BY id", *args)]


def only_order(env):
    return env.store.one("SELECT * FROM orders")


# ---- bug 1: booked exactly once ---------------------------------------------------------------------------------------
def test_lookup_fails_for_several_syncs_then_the_fill_is_booked_once(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    assert only_order(env)["alpaca_id"] is None and env.fake.positions == {"SPY": 200}
    for i in range(5):                                  # five syncs in a row cannot tell whose fill this is
        env.fake.clock_now += timedelta(minutes=10)
        assert env.trader.sync() is False
        assert book_pos(env, a) == {"SPY": 300}          # held, not booked (and not called foreign)
        assert fills(env, "foreign_fill") == [] and fills(env, "run") == []
        assert env.store.flag("out_of_sync") and "held" in env.store.get("flag_out_of_sync_reason")
    assert env.store.one("SELECT handled FROM activities WHERE type='FILL'")["handled"] == "held"
    flaky.up()
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200}
    assert [(f["qty"], f["source"]) for f in fills(env) if f["source"] != "test"] == [(-100, "run")]
    o = only_order(env)
    assert o["alpaca_id"] and o["status"] == "filled" and o["booked_qty"] == 100
    assert not env.store.flag("out_of_sync")
    for _ in range(3):                                   # and nothing more happens on later syncs
        env.fake.clock_now += timedelta(hours=1)
        assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1
    alpaca_matches_books(env)


def test_only_the_lookup_by_id_fails(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    flaky.by_cid_down = False                            # by client_order_id works again, by Alpaca id does not
    assert env.trader.sync() is True                     # the order is found by its cid and booked from it
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1 and fills(env, "foreign_fill") == []
    alpaca_matches_books(env)


def test_only_the_lookup_by_cid_fails(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    flaky.by_id_down = False                             # the fill's order is asked for by its Alpaca id: that is how it is identified
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1 and fills(env, "foreign_fill") == []
    alpaca_matches_books(env)


def test_not_found_counts_as_a_failed_lookup_too(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = Flaky(env, monkeypatch, kind=NotFound)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300} and fills(env, "foreign_fill") == []
    flaky.up()
    assert env.trader.sync() is True and book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1


def test_a_held_fill_is_retried_after_it_left_the_activity_window(env, monkeypatch):
    """The held fill is kept with its payload: it is retried even when Alpaca's next answer no longer lists it."""
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300}
    monkeypatch.setattr(env.fake, "get_activities", lambda after=None, activity_types=None: [])
    env.fake.clock_now += timedelta(days=4)
    flaky.up()
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 200} and len(fills(env, "run")) == 1


def test_a_held_fill_stays_visible_and_gets_louder(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    sells_100_with_lost_answer(env, monkeypatch)
    env.trader.sync()
    first = env.events("fill_held")
    assert first and first[-1]["level"] == "warning"
    env.fake.clock_now += timedelta(hours=3)
    env.trader.sync()
    assert env.events("fill_held")[-1]["level"] == "critical"
    assert any(n["kind"] == "fill_held" and n["level"] == "critical" for n in env.notes)    # the @ledger hook is told
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    assert st["status"]["state"] == "out_of_sync" and "held" in st["status"]["reason"]
    assert any(e["kind"] == "fill_held" for e in st["events"])
    assert st["account"]["last_reconcile"]["held_fills"] == 1


def test_a_foreign_fill_is_still_recorded_and_the_own_fill_still_booked_once(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    env.fake.liquidate("SPY", 50, 699.0)                 # somebody else sells 50 as well (an order we never sent)
    foreign_id = [x for x in env.fake.activities if str(x.get("order_id", "")).startswith("x")][0]["order_id"]
    real_by_id = env.fake.get_order
    monkeypatch.setattr(env.fake, "get_order", lambda oid: ({"id": oid, "client_order_id": "someone-else", "symbol": "SPY", "side": "sell"}
                                                            if oid == foreign_id and not flaky.by_id_down else real_by_id(oid)))
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300}              # both held while nothing can be identified
    flaky.up()
    assert env.trader.sync() is True
    assert book_pos(env, a) == {"SPY": 150}
    assert sorted((f["source"], f["qty"]) for f in fills(env) if f["source"] != "test") == [("foreign_fill", -50), ("run", -100)]
    alpaca_matches_books(env)


def test_a_fill_that_no_unresolved_order_could_own_is_foreign_at_once(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    give(env, a, CALL, -1, 5.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    sells_100_with_lost_answer(env, monkeypatch)
    env.fake.positions[CALL] = -1
    env.fake.liquidate(CALL, 1, 4.0)                     # a different symbol and side: cannot be our lost SPY sale
    env.trader.sync()
    assert [(f["source"], f["qty"]) for f in fills(env, "foreign_fill")] == [("foreign_fill", 1)]
    assert env.store.one("SELECT handled FROM activities WHERE type='FILL' AND payload LIKE ?", f"%{CALL}%")["handled"] == "foreign_fill"


def test_partial_fills_arriving_while_lookups_fail(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 300, 700.0)
    give(env, b, "SPY", 200, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-60), b: Plan(d_shares=-40)})
    env.fake.fill_fraction = 0.5
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)    # the order stays open at Alpaca
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")
    restore()
    o = env.store.one("SELECT * FROM orders WHERE symbol='SPY' ORDER BY id LIMIT 1")
    assert o["alpaca_id"] is None
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()
    env.fake.fill_rest(o["cid"])                         # the other half fills later, still unresolved
    env.fake.clock_now += timedelta(minutes=5)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300} and book_pos(env, b) == {"SPY": 200}
    assert len(env.store.q("SELECT 1 FROM activities WHERE handled='held'")) >= 2
    flaky.up()
    assert env.trader.sync() is True
    got = {r["book_id"]: r["q"] for r in env.store.q("SELECT book_id, SUM(qty) q FROM fills WHERE source='run' GROUP BY book_id")}
    assert got == {a: -60, b: -40}                       # pro rata between the books, once
    assert env.fake.positions["SPY"] == 400 and book_pos(env, a) == {"SPY": 240} and book_pos(env, b) == {"SPY": 160}
    assert fills(env, "foreign_fill") == []
    alpaca_matches_books(env)


def test_restart_while_a_fill_is_held(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    env.trader.sync()
    assert book_pos(env, a) == {"SPY": 300}
    env.store.close()                                    # the trader process ends; the database stays
    store2 = Store(env.cfg.db_path)
    trader2 = Trader(env.cfg, store2, env.fake, now=lambda: env.fake.clock_now, sleep=lambda s: None, notifier=env.notes.append)
    trader2.recover()
    try:
        env.fake.clock_now += timedelta(hours=2)
        assert trader2.sync() is False                   # still cannot tell: still held, still not booked
        assert store2.positions(a) == {"SPY": 300}
        flaky.up()
        assert trader2.sync() is True
        assert store2.positions(a) == {"SPY": 200}
        assert [r["source"] for r in store2.q("SELECT source FROM fills WHERE source IN ('run','foreign_fill')")] == ["run"]
        assert trader2.reconcile()["ok"]
    finally:
        store2.close()


def test_restart_between_the_lost_answer_and_the_first_sync(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 300, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    env.store.close()
    store2 = Store(env.cfg.db_path)
    trader2 = Trader(env.cfg, store2, env.fake, now=lambda: env.fake.clock_now, sleep=lambda s: None, notifier=env.notes.append)
    trader2.recover()
    try:
        flaky.by_cid_down = True
        flaky.by_id_down = False
        env.fake.clock_now += timedelta(minutes=3)
        assert trader2.sync() is True
        assert store2.positions(a) == {"SPY": 200}
        assert [r["source"] for r in store2.q("SELECT source FROM fills WHERE source IN ('run','foreign_fill')")] == ["run"]
    finally:
        store2.close()


# ---- Stop while an order is unresolved --------------------------------------------------------------------------------
def test_stop_is_refused_while_the_book_has_an_unresolved_order_then_closes_cleanly(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    flaky = sells_100_with_lost_answer(env, monkeypatch)
    assert env.fake.positions.get("SPY") is None
    with pytest.raises(Refused, match="still working"):
        env.trader.stop_book(a)
    assert env.store.book(a)["status"] == "running"      # nothing was released while the sale may have happened
    assert book_pos(env, a) == {"SPY": 100}
    flaky.up()
    env.trader.sync()
    assert book_pos(env, a) == {}
    out = env.trader.stop_book(a)
    assert out["status"] == "stopped"
    assert fills(env, "foreign_fill") == [] and len(fills(env, "run")) == 1
    alpaca_matches_books(env)


def test_a_stopping_book_is_not_released_while_its_closing_order_is_unresolved(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    out = env.trader.stop_book(a)                        # positions left: the book is 'stopping', its sale goes out at the next run
    assert out["status"] == "stopping"
    flaky = Flaky(env, monkeypatch)
    flaky.down()
    restore = lost_submit(env, monkeypatch)
    env.trader.run("decide", "t")                        # sends the closing sale, answer lost
    restore()
    assert env.store.book(a)["status"] == "stopping" and book_pos(env, a) == {"SPY": 100}
    env.fake.clock_now += timedelta(minutes=10)
    env.trader.eod()
    assert env.store.book(a)["status"] == "stopping"
    flaky.up()
    env.trader.eod()
    assert env.store.book(a)["status"] == "stopped" and book_pos(env, a) == {}
    assert len(fills(env, "run")) == 1 and fills(env, "foreign_fill") == []
    assert env.store.unallocated == pytest.approx(env.fake.cash)    # all the cash is back in the pool, once
    alpaca_matches_books(env)


# ---- bug 2: a book's value agrees with its NAV ------------------------------------------------------------------------
def snap_book(env):
    return snapshot.build(env.store, next_run=None, trader_started="x")["books"][0]


def test_value_of_shares_without_a_mark_is_the_entry_price_and_says_so(env):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    b = snap_book(env)
    assert b["value"] == pytest.approx(200_000.0)        # was 130,000: the shares counted as 0
    assert b["marks_missing"] == ["SPY"]
    assert b["positions"][0]["mark"] is None and b["positions"][0]["value"] is None   # no market value is claimed
    nav = env.trader.mark_nav("eod")                     # SPY is quoted at 700 by the fake
    assert b["value"] == pytest.approx(nav[a], abs=0.01)


def test_value_with_marks_agrees_with_the_nav_and_names_nothing_missing(env):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 650.0)
    give(env, a, CALL, -1, 5.0)
    env.fake.spot = 720.0
    nav = env.trader.mark_nav("eod")
    b = snap_book(env)
    assert b["marks_missing"] == [] and b["value"] == pytest.approx(nav[a], abs=0.01)
    assert {p["symbol"]: p["mark"] for p in b["positions"]}["SPY"] == 720.0
    row = env.store.one("SELECT stock_value, option_value, nav FROM nav WHERE book_id=? AND kind='eod'", a)
    assert row["stock_value"] == pytest.approx(72_000.0)


def test_option_without_a_quote_is_valued_at_each_books_own_entry_price_everywhere(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, CALL, -1, 5.0)
    give(env, b, CALL, -1, 9.0)
    give(env, a, "SPY", 100, 700.0)
    monkeypatch.setattr(eng, "mark_quotes", lambda client, syms: {})      # no option quote at all
    nav = env.trader.mark_nav("eod")
    env.trader.update_marks()
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    by_id = {x["id"]: x for x in st["books"]}
    for book in st["books"]:
        assert book["value"] == pytest.approx(nav[book["id"]], abs=0.01)     # the page and the NAV say the same
    assert by_id[a]["marks_missing"] == [CALL] and by_id[b]["marks_missing"] == [CALL]    # SPY itself is marked
    assert nav[a] == pytest.approx(env.store.book(a)["cash"] + 100 * 700.0 - 100 * 5.0, abs=0.01)
    assert nav[b] == pytest.approx(env.store.book(b)["cash"] - 100 * 9.0, abs=0.01)    # b's own entry price (9.0), not a's (5.0)


def test_snapshot_keeps_schema_1_and_every_existing_field(env):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    assert st["schema"] == 1
    book = st["books"][0]
    for k in ("id", "code", "label", "status", "started", "stopped", "allocated", "cash", "value", "settings", "defaults", "citronix_commit",
              "start_spot", "next_run", "stopping_at", "positions", "nav", "fills", "note"):
        assert k in book
    json.dumps(st)
