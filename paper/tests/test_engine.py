"""Integration tests: the trader against a fake Alpaca account (netting, split, retries, partial fills, lifecycle,
coverage, reconciliation, reset detection, Start/Stop rules). Strategy plans are stubbed where the test is about the plumbing;
the Start / minimum tests run citronix's real strategy classes on the fake chain."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from mich_paper import engine as eng
from mich_paper.alpaca import AlpacaError
from mich_paper.engine import Refused
from mich_paper.strategies import Plan

CALL = "SPY270115C00775000"
PUT = "SPY270115P00650000"


def fund(env, n=1, cash=200_000.0):
    """n books with `cash` each (stub strategy names are real catalogue keys)."""
    env.fake.cash = cash * n
    env.store.set("unallocated_cash", repr(cash * n))
    ids = []
    for i in range(n):
        keys = ["SPY_30D_95_110_COLLAR", "SPY_PUT_SPREAD_COLLAR", "CONDITIONAL_BXMC"]
        with env.store.tx():
            cur = env.store.x("INSERT INTO books(strategy,label,status,settings,amount,cash,state,start_spot,started_at) VALUES(?,?,?,?,?,?,?,?,?)",
                              keys[i], keys[i], "running", "{}", cash, cash, "{}", 700.0, "2026-12-14T00:00:00Z")
            env.store.add_unallocated(-cash)
            ids.append(cur.lastrowid)
    return ids


def give(env, book, sym, qty, price):
    """Put a position in a book and the same position (and cash) in the fake account."""
    env.store.apply_fill(book, symbol=sym, qty=qty, price=price, ts="2026-12-14T00:00:00Z", source="test")
    env.fake.positions[sym] = env.fake.positions.get(sym, 0) + qty
    if not env.fake.positions[sym]:
        del env.fake.positions[sym]
    env.fake.cash -= qty * price * (100 if sym != "SPY" else 1)


def stub_plans(monkeypatch, plans: dict):
    """plans: {book id: Plan}"""
    def fake_plan(view, market, today, quote_of, cache, reserve, entry=0.0):
        p = plans[view.id] if view.id in plans else Plan()
        p.opened = p.opened or ["stub"]     # the stubbed books are test plumbing, not new strategy books
        return p
    monkeypatch.setattr(eng, "plan_book", fake_plan)


def book_pos(env, b):
    return env.store.positions(b)


def alpaca_matches_books(env):
    res = env.trader.reconcile()
    assert res["ok"], res
    return res


# ---- netting and the split -----------------------------------------------------------------------------------------
def test_net_order_is_sent_not_the_gross_and_each_book_gets_its_own_part(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, b, PUT, 1, 5.0)                      # book b holds one put
    # book a buys 3 puts, book b sells its 1: the net of +2 is what goes to Alpaca
    stub_plans(monkeypatch, {a: Plan(d_options={PUT: 3}), b: Plan(d_options={PUT: -1})})
    r = env.trader.run("decide", "test")
    sent = [o for o in env.fake.sent if o["symbol"] == PUT]
    assert len(sent) == 1 and sent[0]["side"] == "buy" and sent[0]["qty"] == "2"   # one net order, +2
    assert book_pos(env, a) == {PUT: 3} and book_pos(env, b) == {}                 # a: +3, b: -1 (closed its put)
    assert env.fake.positions[PUT] == 3
    fills = env.store.q("SELECT book_id, qty, price FROM fills WHERE source='run' ORDER BY book_id")
    assert {f["book_id"]: f["qty"] for f in fills} == {a: 3, b: -1} and len({f["price"] for f in fills}) == 1  # same price for both
    assert r["status"] == "done"
    alpaca_matches_books(env)


def test_orders_have_deterministic_ids_and_are_persisted_before_sending(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    r = env.trader.run("decide", "test")
    o = env.store.one("SELECT * FROM orders")
    assert o["cid"] == f"mich-20261214-{env.store.get('inst')}-r{r['run']}-B-00"
    assert env.fake.sent[0]["client_order_id"] == o["cid"] and o["status"] == "filled" and o["alpaca_id"]


def test_partial_fill_is_booked_pro_rata_then_the_rest_later(env, monkeypatch):
    a, b = fund(env, 2)
    stub_plans(monkeypatch, {a: Plan(d_options={CALL: -0}, d_shares=600), b: Plan(d_shares=400)})
    env.fake.fill_fraction = 0.5
    env.trader.run("decide", "test")
    got = {r["book_id"]: r["q"] for r in env.store.q("SELECT book_id, SUM(qty) q FROM fills WHERE symbol='SPY' GROUP BY book_id")}
    # half of 1000 fills, the unfilled half is re-quoted twice and half of each fills: 875 in all, always 3:2 between the books
    assert got == {a: 525, b: 350} and env.fake.positions["SPY"] == 875
    for o in env.store.q("SELECT * FROM orders WHERE symbol='SPY'"):
        assert o["status"] == "canceled" and o["booked_qty"] == o["filled_qty"]
    assert [o["cid"][-2:] for o in env.store.q("SELECT cid FROM orders WHERE symbol='SPY' ORDER BY id")] == ["00", "0b", "0c"]
    alpaca_matches_books(env)


def test_late_fill_after_the_run_is_picked_up_by_sync(env, monkeypatch):
    a, b = fund(env, 2)
    stub_plans(monkeypatch, {a: Plan(d_shares=60), b: Plan(d_shares=40)})
    env.fake.fill_fraction = 0.5
    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)   # the cancel never lands: order stays open
    env.trader.run("decide", "test")
    first = env.store.one("SELECT cid, booked_qty, filled_qty FROM orders WHERE symbol='SPY'")
    assert first["booked_qty"] == 50
    env.fake.fill_rest(first["cid"])
    env.trader.sync_orders()
    got = {r["book_id"]: r["q"] for r in env.store.q("SELECT book_id, SUM(qty) q FROM fills WHERE symbol='SPY' GROUP BY book_id")}
    assert got == {a: 60, b: 40}                                       # each book ends with exactly what it asked for
    alpaca_matches_books(env)


def test_lost_response_is_fetched_by_cid_never_resent(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.lose_response_once = True      # Alpaca takes the order, the answer never arrives
    env.trader.run("decide", "test")
    assert len(env.fake.sent) == 1 and len(env.fake.orders) == 1        # one order at the broker, one attempt by us
    assert book_pos(env, a) == {"SPY": 100}
    alpaca_matches_books(env)


def test_duplicate_cid_422_means_already_sent(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.trader.run("decide", "test")
    o = env.store.one("SELECT * FROM orders")
    # the same send again (a crash and restart that re-sends the persisted order): 422 -> fetch by cid, no second order
    payload = {"symbol": "SPY", "qty": "100", "side": "buy", "type": "limit", "time_in_force": "day", "limit_price": "701", "client_order_id": o["cid"]}
    env.trader._send(o["id"], payload)
    assert len(env.fake.orders) == 1 and env.store.positions(a) == {"SPY": 100}


def test_cid_that_belongs_to_another_order_is_not_booked(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    r = env.trader.run("decide", "test")
    o = env.store.one("SELECT * FROM orders")
    env.store.x("INSERT INTO orders(run_id,phase,cid,symbol,side,qty,requests,status,created_at,updated_at) VALUES(1,'B','zz','SPY','buy',7,'{\"1\":7}','planned','t','t')")
    oid = env.store.one("SELECT id FROM orders WHERE cid='zz'")["id"]
    env.trader._send(oid, {"symbol": "SPY", "qty": "7", "side": "buy", "client_order_id": o["cid"], "type": "limit", "time_in_force": "day", "limit_price": "1"})
    assert env.events("cid_collision") and env.store.positions(a) == {"SPY": 100}


def test_rejected_order_books_nothing_and_leaves_an_event(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.reject_next = "insufficient buying power"
    env.trader.run("decide", "test")
    assert env.store.positions(a) == {} and env.store.book(a)["cash"] == 200_000 and env.events("order_rejected")
    alpaca_matches_books(env)


# ---- coverage ------------------------------------------------------------------------------------------------------
def test_plan_that_leaves_calls_uncovered_is_dropped_before_anything_is_sent(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_options={CALL: -1})})        # sells a call with no shares in the book
    r = env.trader.run("decide", "test")
    assert env.fake.sent == [] and env.events("coverage_refused") and r["status"] == "done"


def test_another_books_shares_do_not_cover_my_calls(env, monkeypatch):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)                              # a holds the shares, b holds none
    stub_plans(monkeypatch, {b: Plan(d_options={CALL: -1})})      # b wants a call: the account has shares, b does not
    env.trader.run("decide", "test")
    assert env.fake.sent == [] and CALL not in env.fake.positions


def test_share_sale_is_cut_while_short_calls_still_need_the_shares(env, monkeypatch):
    a, = fund(env, 1)
    give(env, a, "SPY", 100, 700.0)
    give(env, a, CALL, -1, 1.0)
    env.fake.quote_override[CALL] = (0.0, 0.0)     # the call cannot be bought back (no quote)
    stub_plans(monkeypatch, {a: Plan(d_shares=-100, d_options={CALL: 1})})
    env.trader.run("decide", "test")
    assert env.fake.positions.get("SPY") == 100        # shares kept: the call is still open
    alpaca_matches_books(env)


# ---- lifecycle from activities -------------------------------------------------------------------------------------
def _collar_books(env):
    a, b = fund(env, 2)
    for bk in (a, b):
        give(env, bk, "SPY", 100, 700.0)
        give(env, bk, CALL, -1, 1.0)
    assert env.trader.reconcile()["ok"]
    return a, b


def test_assignment_goes_to_the_book_that_held_the_call(env):
    a, b = fund(env, 2)
    give(env, a, "SPY", 100, 700.0)
    give(env, a, CALL, -1, 1.0)
    give(env, b, "SPY", 100, 700.0)
    assert env.trader.reconcile()["ok"]
    cash_a = env.store.book(a)["cash"]
    env.fake.assign(CALL, 1)                 # short call assigned: 100 shares go at 775
    env.trader.ingest_activities()
    assert env.store.positions(a) == {} and env.store.positions(b) == {"SPY": 100}
    assert env.store.book(a)["cash"] == pytest.approx(cash_a + 77_500)
    alpaca_matches_books(env)
    assert env.store.one("SELECT handled FROM activities WHERE type='OPASN'")["handled"] == "lifecycle"
    assert env.store.one("SELECT handled FROM activities WHERE type='OPTRD'")["handled"] == "recorded"   # not booked twice
    env.trader.ingest_activities()          # idempotent
    alpaca_matches_books(env)


def test_expiry_removes_the_option_from_every_book_that_holds_it(env):
    a, b = _collar_books(env)
    env.fake.expire(CALL)
    env.trader.ingest_activities()
    assert CALL not in env.store.positions(a) and CALL not in env.store.positions(b)
    assert json.loads(env.store.book(a)["state"]).get("active_expiration") is None
    alpaca_matches_books(env)


def test_alpacas_expiry_day_liquidation_is_split_across_holders(env):
    a, b = _collar_books(env)
    env.fake.liquidate(CALL, 2, 0.05)            # Alpaca buys back both short calls
    env.trader.ingest_activities()
    assert CALL not in env.store.positions(a) and CALL not in env.store.positions(b)
    assert env.events("foreign_fill")
    alpaca_matches_books(env)


def test_fill_nobody_holds_is_an_event_and_then_out_of_sync(env):
    fund(env, 1)
    env.fake.liquidate("SPY", 10, 700.0)         # a sale of shares no book has
    env.trader.ingest_activities()
    res = env.trader.reconcile()
    assert not res["ok"] and env.store.flag("out_of_sync")


def test_dividend_goes_to_books_holding_shares(env):
    a, b = _collar_books(env)
    c0 = env.store.book(a)["cash"]
    env.fake._act("DIV", symbol="SPY", net_amount="4.00", qty="200")
    env.fake.cash += 4
    env.trader.ingest_activities()
    assert env.store.book(a)["cash"] == pytest.approx(c0 + 2.0)
    alpaca_matches_books(env)


# ---- reconciliation, out_of_sync, reset ----------------------------------------------------------------------------
def test_mismatch_sets_out_of_sync_raises_the_event_and_blocks_start(env):
    env.fake.positions["SPY"] = 5                 # something happened in the account that the books do not know
    res = env.trader.reconcile()
    assert not res["ok"] and env.store.flag("out_of_sync")
    ev = env.events("out_of_sync")
    assert ev and ev[-1]["level"] == "critical" and any(n["kind"] == "out_of_sync" for n in env.notes)   # the @ledger hook fired
    with pytest.raises(Refused, match="out_of_sync"):
        env.start()


def test_cash_mismatch_beyond_tolerance_is_out_of_sync_small_drift_is_absorbed(env):
    env.fake.cash -= 0.40
    assert env.trader.reconcile()["ok"] and env.store.unallocated == pytest.approx(99_999.60)
    assert env.events("fees_absorbed")
    env.fake.cash -= 500
    assert not env.trader.reconcile()["ok"] and env.store.flag("out_of_sync")


def test_out_of_sync_clears_when_the_books_match_again(env):
    env.fake.positions["SPY"] = 5
    env.trader.reconcile()
    env.fake.positions.pop("SPY")
    assert env.trader.reconcile()["ok"] and not env.store.flag("out_of_sync") and env.events("out_of_sync_cleared")


def test_run_is_blocked_when_out_of_sync_and_sends_nothing(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.fake.positions["SPY"] = 5
    r = env.trader.run("decide", "test")
    assert r["status"] == "blocked" and len(env.fake.sent) == 0


def test_account_number_change_means_needs_reinit_and_trading_stops(env, monkeypatch):
    a, = fund(env, 1)
    env.fake.reset_account("PA9999999", 1_000_000)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    r = env.trader.run("decide", "test")
    assert r["status"] == "blocked" and env.store.flag("needs_reinit") and env.fake.sent == []
    assert env.events("needs_reinit")[-1]["level"] == "critical"
    with pytest.raises(Refused, match="re-init"):
        env.start()


def test_recreated_account_with_same_number_is_detected_too(env):
    env.fake.created_at = "2026-12-20T00:00:00Z"
    assert env.trader.check_identity() is False and env.store.flag("needs_reinit")


def test_wiped_history_is_detected(env, monkeypatch):
    a, = fund(env, 1)
    stub_plans(monkeypatch, {a: Plan(d_shares=100)})
    env.trader.run("decide", "test")
    env.fake.orders.clear()
    env.fake.by_cid.clear()
    assert env.trader.check_identity() is False and "wiped" in env.store.get("flag_needs_reinit_reason")


def test_reinit_archives_the_books_and_starts_fresh(env, tmp_path):
    a, = fund(env, 1)
    env.fake.reset_account("PA9999999", 1_000_000)
    assert not env.trader.check_identity()
    out = env.trader.reinit("owner@example.com")
    assert out["initialised"] and (env.cfg.archive / out["archived"]).is_file()
    assert env.store.get("account_number") == "PA9999999" and env.store.unallocated == 1_000_000
    assert not env.store.flag("needs_reinit") and env.store.q("SELECT * FROM books") == []
    import sqlite3
    old = sqlite3.connect(env.cfg.archive / out["archived"])
    assert old.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 1     # archived, not deleted
    assert env.trader.check_identity()


def test_reinit_refuses_a_non_flat_account(env):
    env.store.set_flag("needs_reinit", True, "test")
    env.fake.positions["SPY"] = 3
    with pytest.raises(Refused, match="flat"):
        env.trader.reinit()


def test_reinit_is_refused_when_nothing_is_wrong(env):
    with pytest.raises(Refused, match="nothing is wrong"):
        env.trader.reinit()


# ---- Start and Stop ------------------------------------------------------------------------------------------------
def test_minimum_allocation_default_floor_and_cash_limit(env):
    mn = env.trader.minimums(fresh=True)["strategies"]
    floor = mn["SPY_30D_95_110_COLLAR"]["amount"]
    assert 69_000 < floor < 90_000                              # about one 100-share block at SPY 700
    assert mn["CONDITIONAL_BXMC"]["amount"] > 1.9 * 70_000        # needs two blocks (round(0.5 * 2) = 1)
    with pytest.raises(Refused, match="below the minimum"):
        env.start(amount=floor - 5_000)
    with pytest.raises(Refused, match="unallocated"):
        env.start(amount=150_000)
    r = env.start()                                              # default = the minimum
    assert r["amount"] == r["minimum"] and env.store.unallocated == pytest.approx(100_000 - r["amount"])
    assert env.store.one("SELECT strategy, status, cash FROM books")["status"] == "starting"


def test_start_validates_settings_by_field(env):
    with pytest.raises(Refused, match="settings.target_dte"):
        env.start(settings={"target_dte": 9999})
    with pytest.raises(Refused, match="settings.bogus"):
        env.start(settings={"bogus": 1})
    with pytest.raises(Refused, match="unknown strategy"):
        env.start("NOPE")


def test_same_strategy_can_run_twice_with_different_settings_each_with_its_own_book(env):
    env.fake.cash = 400_000
    env.store.set("unallocated_cash", "400000")
    a = env.start(settings={"target_dte": 30})
    b = env.start(settings={"target_dte": 45})
    assert a["book"] != b["book"]
    env.trader.run("decide", "test")
    sa, sb = (json.loads(env.store.book(x["book"])["settings"]) for x in (a, b))
    assert sa["target_dte"] == 30 and sb["target_dte"] == 45
    alpaca_matches_books(env)


def test_start_run_stop_with_real_strategy_books_equal_alpaca_and_account_ends_flat(env):
    r = env.start()
    out = env.trader.run("decide", "test")
    assert out["status"] == "done"
    pos = env.store.positions(r["book"])
    assert pos["SPY"] >= 100 and any(s != "SPY" for s in pos)             # shares and at least one option leg
    assert env.fake.positions == pos
    alpaca_matches_books(env)
    assert env.store.book(r["book"])["status"] == "running"
    env.trader.stop_book(r["book"])
    env.trader.run("decide", "test")
    b = env.store.book(r["book"])
    assert b["status"] == "stopped" and env.fake.positions == {} and b["final_nav"] > 0
    assert env.store.unallocated + 0 == pytest.approx(env.fake.cash)       # the cash came back
    alpaca_matches_books(env)


def test_second_run_without_a_roll_does_nothing(env):
    env.start()
    env.trader.run("decide", "test")
    n = len(env.fake.sent)
    env.fake.clock_now += timedelta(days=1)
    env.fake.today += timedelta(days=1)
    env.trader.run("decide", "test")
    assert len(env.fake.sent) == n


def test_expiring_positions_are_closed_at_the_run_and_the_strategy_rolls(env):
    r = env.start()
    env.trader.run("decide", "test")
    exp = [s for s in env.store.positions(r["book"]) if s != "SPY"][0][3:9]
    from datetime import date
    d = date.fromisoformat("20" + exp[:2] + "-" + exp[2:4] + "-" + exp[4:6])
    env.fake.today = d
    env.fake.clock_now = env.fake.clock_now.replace(year=d.year, month=d.month, day=d.day)
    before = set(env.store.positions(r["book"]))
    env.trader.run("decide", "test")
    after = set(env.store.positions(r["book"]))
    assert after - {"SPY"} and not (after & before - {"SPY"})            # old legs gone, new legs in
    alpaca_matches_books(env)


def test_stop_of_a_book_that_never_traded_releases_cash_at_once(env):
    r = env.start()
    out = env.trader.stop_book(r["book"])
    assert out["status"] == "stopped" and env.store.unallocated == pytest.approx(100_000)


def test_stop_while_out_of_sync_allowed_only_if_it_cannot_strand_other_calls(env):
    a, b = _collar_books(env)
    env.fake.positions["SPY"] += 7              # the account drifted: out of sync
    env.trader.reconcile()
    assert env.store.flag("out_of_sync")
    env.trader.stop_book(a)                     # a's close does not touch b's cover: allowed
    assert env.store.book(a)["status"] == "stopping"
    env.trader.run("decide", "test")
    assert env.store.book(a)["status"] == "stopped" and env.store.positions(b) == {"SPY": 100, CALL: -1}
    assert env.fake.positions["SPY"] == 107     # only a's 100 shares went

    # now a book whose shares the others' calls would need: Alpaca no longer holds what the book says -> refused
    env.fake.positions["SPY"] = 50
    env.trader.reconcile()
    with pytest.raises(Refused, match="not safe"):
        env.trader.stop_book(b)
    assert env.events("stop_refused") and any(n["kind"] == "stop_refused" for n in env.notes)
    assert env.store.book(b)["status"] == "running"


def test_stop_while_reset_is_refused(env):
    r = env.start()
    env.trader.run("decide", "test")
    env.fake.reset_account("PA7", 1_000_000)
    env.trader.check_identity()
    with pytest.raises(Refused, match="re-init"):
        env.trader.stop_book(r["book"])


# ---- NAV marks -----------------------------------------------------------------------------------------------------
def test_eod_mark_records_spy_with_the_nav(env):
    r = env.start()
    env.trader.run("decide", "test")
    env.fake.spot = 710.0
    out = env.trader.eod()
    assert out["synced"]
    rows = env.store.q("SELECT kind, spot, nav FROM nav WHERE book_id=? ORDER BY kind", r["book"])
    assert [x["kind"] for x in rows] == ["eod", "start"] and rows[0]["spot"] == 710.0
    assert rows[0]["nav"] > 60_000
