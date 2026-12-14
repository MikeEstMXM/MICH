"""Regression tests for the findings of the independent review (each one was reproduced before it was fixed)."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from conftest import Env
from mich_paper import config
from mich_paper.alpaca import AlpacaClient, AlpacaError, DuplicateClientOrderId
from mich_paper.commands import read_result, write_command
from mich_paper.engine import Refused
from mich_paper.strategies import Plan, normalise_settings
from test_engine import CALL, PUT, alpaca_matches_books, book_pos, fund, give, stub_plans


def boom(*a, **k):
    raise AlpacaError(500, "server error")


# F1: a run that dies after sending leaves orders working; the next run must not plan on top of them
def test_failed_polling_never_doubles_the_position(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.fill_fraction = 0
    real_get = env.fake.get_order
    monkeypatch.setattr(env.fake, "get_order", boom)           # polling fails, cancel works
    env.trader.run("decide", "t")
    monkeypatch.setattr(env.fake, "get_order", real_get)
    env.fake.fill_fraction = 1
    env.fake.clock_now += timedelta(minutes=15)
    env.trader.run("decide", "t")
    assert env.fake.positions.get("SPY", 0) == 100 and book_pos(env, a) == {"SPY": 100}      # one buy, not two
    alpaca_matches_books(env)


def test_run_refuses_to_plan_while_an_order_of_ours_is_still_working(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.fill_fraction = 0
    monkeypatch.setattr(env.fake, "cancel_order", boom)        # the cancel never lands
    env.trader.run("decide", "t")
    assert len(env.fake.sent) == 1
    r = env.trader.run("decide", "t")
    assert r["status"] == "open_orders" and len(env.fake.sent) == 1 and env.events("open_orders")


# F2: an order accepted by Alpaca but never confirmed to us must not look like a foreign fill
def test_unconfirmed_order_is_not_booked_twice_as_foreign_fill(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100)})
    real_submit, real_by_cid = env.fake.submit_order, env.fake.get_order_by_cid

    def submit_then_fail(payload):
        real_submit(payload)
        raise AlpacaError(503, "unavailable")

    monkeypatch.setattr(env.fake, "submit_order", submit_then_fail)
    monkeypatch.setattr(env.fake, "get_order_by_cid", boom)
    env.trader.run("decide", "t")
    assert env.fake.positions == {} and book_pos(env, a) == {"SPY": 100}        # sold at Alpaca, not yet known to the book
    monkeypatch.setattr(env.fake, "submit_order", real_submit)
    monkeypatch.setattr(env.fake, "get_order_by_cid", real_by_cid)
    assert env.trader.sync()
    assert book_pos(env, a) == {} and not env.events("foreign_fill")
    alpaca_matches_books(env)


# F3: mixed-sign requests with a partial fill used to raise in the split and wedge every later sync
def test_mixed_sign_partial_fill_does_not_wedge_the_trader(env, monkeypatch):
    a, b, c = fund(env, 3)
    give(env, c, "SPY", 12, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=4), b: Plan(d_shares=3), c: Plan(d_shares=-12)})
    env.fake.fill_fraction = 0.2
    r = env.trader.run("decide", "t")
    assert r["status"] == "done"
    assert env.trader.sync()
    alpaca_matches_books(env)
    assert sum(book_pos(env, x).get("SPY", 0) for x in (a, b, c)) == env.fake.positions.get("SPY", 0)
    assert all(abs(book_pos(env, x).get("SPY", 0)) <= 12 for x in (a, b, c))


# F4: a stopping book must not sell shares its own short call needs because another book holds spare shares
def test_stop_does_not_use_another_books_shares_to_cover_its_calls(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, a, CALL, -1, 1.0)
    give(env, b, "SPY", 100, 700.0)
    env.fake.quote_override[CALL] = (0.0, 0.0)                  # the call cannot be bought back
    stub_plans(monkeypatch, {})                                  # book b has nothing to do
    env.trader.stop_book(a)
    env.trader.run("decide", "t")
    assert book_pos(env, a) == {"SPY": 100, CALL: -1} and book_pos(env, b) == {"SPY": 100}
    alpaca_matches_books(env)


# F5: requests that cancel between books are crossed at the mid, not dropped
def test_requests_that_cancel_between_books_are_crossed_internally(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100), b: Plan(d_shares=100)})
    cash_a, cash_b = env.store.book(a)["cash"], env.store.book(b)["cash"]
    env.trader.run("decide", "t")
    assert env.fake.sent == [] and book_pos(env, a) == {} and book_pos(env, b) == {"SPY": 100}
    assert env.store.book(a)["cash"] == pytest.approx(cash_a + 70_000, abs=2) and env.store.book(b)["cash"] == pytest.approx(cash_b - 70_000, abs=2)
    assert env.events("internal_cross")
    alpaca_matches_books(env)


# F6: Stop must not hand back a book's cash while one of its orders is still working
def test_stop_refused_while_the_books_order_is_still_working(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.fill_fraction = 0
    monkeypatch.setattr(env.fake, "cancel_order", boom)
    env.trader.run("decide", "t")
    with pytest.raises(Refused, match="still working"):
        env.trader.stop_book(a)
    assert env.store.book(a)["status"] == "running" and env.store.unallocated == 0


def test_fill_for_a_stopped_book_is_not_booked(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.fill_fraction = 0.5
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
    env.trader.run("decide", "t")
    env.store.x("UPDATE books SET status='stopped', cash=0 WHERE id=?", a)         # forced: how it could have been stopped
    cid = env.store.one("SELECT cid FROM orders")["cid"]
    env.fake.fill_rest(cid)
    env.trader.sync_orders()
    assert env.events("fill_for_stopped_book")


# F7: a first start on a non-flat account asks once, not every tick
def test_non_flat_account_at_first_start_does_not_storm_events(tmp_path):
    e = Env(tmp_path)
    e.fake.positions["SPY"] = 5
    for _ in range(20):
        e.service.tick()
    assert len(e.events("init_refused")) == 1 and len(e.notes) == 1
    e.store.close()


# F8: one unreadable activity is reported and skipped; the others are still booked
def test_poison_activity_does_not_block_the_rest(env):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    env.fake.activities.append({"id": "poison1", "activity_type": "FILL", "transaction_time": env.fake.now_str(), "symbol": "SPY", "qty": "1", "price": "1"})
    env.fake._act("DIV", symbol="SPY", net_amount="1.00", qty="100")
    env.fake.cash += 1
    c0 = env.store.book(a)["cash"]
    env.trader.ingest_activities()                              # must not raise
    assert env.events("activity_unreadable") and env.events("activity_unreadable")[-1]["level"] == "critical"
    assert env.store.one("SELECT handled FROM activities WHERE id='poison1'")["handled"] == "error"
    assert env.store.book(a)["cash"] == pytest.approx(c0 + 1.0)   # the dividend behind it was booked


# F9: entries the trader cannot delete must not starve real commands or repeat their event
def test_undeletable_inbox_entries_do_not_starve_commands(env):
    inbox = env.cfg.inbox
    inbox.mkdir(parents=True, exist_ok=True)
    for i in range(12):
        d = inbox / f"{i:08d}.json"
        d.mkdir()
        (d / "keep").write_text("x")
    cid = write_command(inbox, {"type": "stop", "book": 99})
    for _ in range(3):
        env.inbox.poll()
    assert read_result(env.cfg.results, cid)["status"] == "refused"
    assert len(env.events("command_discarded")) <= 12


def test_fifo_in_the_inbox_does_not_block_the_trader(env):
    inbox = env.cfg.inbox
    inbox.mkdir(parents=True, exist_ok=True)
    os.mkfifo(inbox / ("f" * 12 + ".json"))
    env.inbox.poll()                                             # returns (a blocking open would hang here)
    assert len(env.events("command_discarded")) == 1


# F10: non-finite and huge numbers in settings
@pytest.mark.parametrize("v", [1e999, float("nan"), 10 ** 400, -1e999])
def test_non_finite_or_huge_settings_are_refused_cleanly(env, v):
    with pytest.raises(ValueError):
        normalise_settings("SPY_30D_95_110_COLLAR", {"target_dte": v})
    with pytest.raises(Refused):
        env.start(settings={"target_dte": v})


def test_a_trader_error_does_not_leak_its_text_to_the_api(env, monkeypatch):
    monkeypatch.setattr(env.trader, "start_book", lambda *a, **k: (_ for _ in ()).throw(KeyError("secret internal detail")))
    cid = write_command(env.cfg.inbox, {"type": "start", "strategy": "SPY_30D_95_110_COLLAR"})
    env.inbox.poll()
    res = read_result(env.cfg.results, cid)
    assert res["status"] == "error" and "secret" not in json.dumps(res)
    assert any("secret internal detail" in e["message"] for e in env.events("command_failed"))


# F11: target_dte is limited to what the chain window (15-70 days) can serve
def test_target_dte_is_limited_to_the_served_window():
    assert normalise_settings("SPY_30D_95_110_COLLAR", {"target_dte": 60})["target_dte"] == 60
    for v in (7, 61, 120):
        with pytest.raises(ValueError, match="between 20 and 60"):
            normalise_settings("SPY_30D_95_110_COLLAR", {"target_dte": v})


# F12: a double click must not create two books
def test_double_start_is_refused_but_a_start_after_a_stop_is_fine(env):
    env.fake.cash, = (400_000.0,)
    env.store.set("unallocated_cash", "400000")
    a = env.start()
    with pytest.raises(Refused, match="a moment ago"):
        env.start()
    env.trader.stop_book(a["book"])
    assert env.start()["book"] != a["book"]


# F13: paper keys only, no redirects
def test_only_paper_key_ids_and_no_redirect_following():
    for k in ("AKLIVE", "XYZ", ""):
        with pytest.raises(config.ConfigError):
            AlpacaClient(k, "s")
    assert AlpacaClient("PKOK", "s")
    from mich_paper.alpaca import _OPENER, _NoRedirect
    assert any(isinstance(h, _NoRedirect) for h in _OPENER.handlers)


# F14: interrupted runs are closed; a run on a closed market is retried
def test_interrupted_run_is_marked_aborted_at_start(env):
    env.store.x("INSERT INTO runs(day,kind,trigger,started_at,status) VALUES('2026-12-14','decide','schedule','t','running')")
    env.trader.recover()
    assert env.store.one("SELECT status FROM runs")["status"] == "aborted" and env.events("runs_aborted")


def test_wrong_clock_answer_at_ten_does_not_skip_the_day(env):
    from test_service import at, runs
    env.start()
    at(env, 2026, 12, 15, 15, 0)
    env.fake.open = False
    env.service.tick()
    assert [r["status"] for r in runs(env)] == ["market_closed"]
    env.fake.open = True
    at(env, 2026, 12, 15, 15, 16)
    env.service.tick()
    assert [r["status"] for r in runs(env)] == ["market_closed", "done"]


# found by the real HMM-collar run: a minimum sitting exactly on the 100-share edge bought 99 shares after SPY ticked up
def test_default_start_survives_a_price_rise_before_the_first_run(env):
    r = env.start()
    env.fake.spot *= 1.025                                       # SPY up 2.5 % before the first orders go out
    env.trader.run("decide", "t")
    pos = book_pos(env, r["book"])
    assert pos.get("SPY", 0) >= 100 and any(s != "SPY" for s in pos)      # shares AND a hedge
    alpaca_matches_books(env)


def test_new_book_that_cannot_hedge_at_todays_price_waits_instead_of_buying_shares(env):
    r = env.start()
    env.fake.spot *= 1.12                                        # far beyond any buffer
    out = env.trader.run("decide", "t")
    assert out["status"] == "done" and env.fake.sent == [] and book_pos(env, r["book"]) == {}
    assert "waiting" in env.store.book(r["book"])["state"]
    env.fake.spot /= 1.12                                        # price comes back: the next run enters
    env.fake.clock_now += timedelta(days=1)
    env.fake.today += timedelta(days=1)
    env.trader.run("decide", "t")
    assert any(s != "SPY" for s in book_pos(env, r["book"]))
