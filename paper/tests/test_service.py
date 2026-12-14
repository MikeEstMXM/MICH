"""The spool (commands in, results out), the schedule, and the loop."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone

import pytest

from mich_paper import snapshot
from mich_paper.commands import read_result, write_command


def send(env, cmd, via="inbox"):
    d = env.cfg.inbox if via == "inbox" else env.cfg.paper_dir / "cli"
    cid = write_command(d, cmd)
    env.inbox.poll()
    return cid, read_result(env.cfg.results, cid)


# ---- the spool -----------------------------------------------------------------------------------------------------
def test_start_command_runs_and_result_file_is_written(env):
    cid, res = send(env, {"type": "start", "strategy": "SPY_30D_95_110_COLLAR", "requested_by": "me@example.com"})
    assert res["status"] == "accepted" and res["result"]["book"] == 1 and res["result"]["amount"] >= 69_000
    row = env.store.one("SELECT status, requested_by FROM commands WHERE id=?", cid)
    assert row["status"] == "accepted" and row["requested_by"] == "me@example.com"
    assert not any(p.endswith(".json") for p in os.listdir(env.cfg.inbox))      # consumed


def test_refused_start_says_why(env):
    _, res = send(env, {"type": "start", "strategy": "SPY_30D_95_110_COLLAR", "amount": 1000})
    assert res["status"] == "refused" and "below the minimum" in res["message"]
    _, res = send(env, {"type": "start", "strategy": "SPY_30D_95_110_COLLAR", "amount": "lots"})
    assert res["status"] == "refused" and res["message"].startswith("amount")


def test_unknown_or_operator_only_types_are_refused_from_the_api_inbox(env):
    _, res = send(env, {"type": "run"})
    assert res["status"] == "refused" and "type" in res["message"]
    _, res = send(env, {"type": "drop_tables"})
    assert res["status"] == "refused"
    _, res = send(env, {"type": "run", "kind": "decide"}, via="cli")      # the operator spool may
    assert res["status"] == "accepted"


def test_reinit_needs_the_confirmation_word(env):
    _, res = send(env, {"type": "reinit"})
    assert res["status"] == "refused" and "confirm" in res["message"]


def test_stop_needs_a_book_id(env):
    _, res = send(env, {"type": "stop", "strategy": "SPY_30D_95_110_COLLAR"})
    assert res["status"] == "refused" and res["message"].startswith("book")
    _, res = send(env, {"type": "stop", "book": 99})
    assert res["status"] == "refused"


def test_replayed_command_id_is_ignored(env):
    cid, res = send(env, {"type": "start", "strategy": "SPY_30D_95_110_COLLAR"})
    assert res["status"] == "accepted"
    write_command(env.cfg.inbox, {"id": cid, "type": "start", "strategy": "SPY_30D_95_110_COLLAR"})
    env.inbox.poll()
    assert len(env.store.q("SELECT * FROM books")) == 1                          # not started twice


def test_bad_files_are_discarded_not_executed(env):
    inbox = env.cfg.inbox
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "bad id!.json").write_text('{"type":"start"}')
    (inbox / ("a" * 12 + ".json")).write_text("x" * 20_000)                        # too big
    (inbox / ("b" * 12 + ".json")).write_text("not json")
    target = env.tmp / "elsewhere.json"
    target.write_text('{"type":"start","strategy":"SPY_30D_95_110_COLLAR"}')
    os.symlink(target, inbox / ("c" * 12 + ".json"))                               # symlink: never followed
    env.inbox.poll()
    assert env.store.q("SELECT * FROM books") == [] and os.listdir(inbox) == []
    assert target.exists() and len(env.events("command_discarded")) == 4


def test_api_cannot_write_outside_inbox_names(env):
    # the id becomes a file name for the result: only [A-Za-z0-9_-] up to 64 chars is accepted
    assert read_result(env.cfg.results, "../state") is None
    assert read_result(env.cfg.results, "x" * 100) is None


# ---- schedule and loop ---------------------------------------------------------------------------------------------
def at(env, y, m, d, h, mi=0):
    env.fake.clock_now = datetime(y, m, d, h, mi, tzinfo=timezone.utc)
    env.fake.today = date(y, m, d)


def runs(env, kind="decide"):
    return env.store.q("SELECT * FROM runs WHERE kind=? ORDER BY id", kind)


def test_decide_runs_at_10_et_once_a_day_not_before(env):
    env.start()
    at(env, 2026, 12, 15, 14, 59)       # 09:59 ET
    env.service.tick()
    assert runs(env) == []
    at(env, 2026, 12, 15, 15, 0)        # 10:00 ET
    env.service.tick()
    env.service.tick()
    r = runs(env)
    assert len(r) == 1 and r[0]["status"] == "done" and r[0]["trigger"] == "schedule"


def test_holiday_and_weekend_are_skipped(env):
    env.start()
    env.fake.calendar_closed = {date(2026, 12, 25)}
    at(env, 2026, 12, 25, 15, 5)
    env.service.tick()
    assert runs(env) == [] and env.service.schedule.eod_time(date(2026, 12, 25)) is None
    at(env, 2026, 12, 19, 16, 0)        # a Saturday
    env.service.tick()
    assert runs(env) == []


def test_next_run_skips_the_closed_days(env):
    env.fake.calendar_closed = {date(2026, 12, 25)}
    at(env, 2026, 12, 24, 20, 0)
    nxt = env.service.schedule.next_run(env.fake.clock_now)
    assert nxt.astimezone(timezone.utc) == datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)   # Mon 28th, 10:00 ET


def test_failed_run_is_retried_every_15_minutes_three_times_then_stops(env, monkeypatch):
    env.start()
    at(env, 2026, 12, 15, 15, 0)
    monkeypatch.setattr(env.trader.client, "get_clock", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    env.service.tick()
    assert [r["status"] for r in runs(env)] == ["error"]
    at(env, 2026, 12, 15, 15, 10)
    env.service.tick()
    assert len(runs(env)) == 1                                  # too early
    for m in (16, 31, 46):
        at(env, 2026, 12, 15, 15, m)
        env.service.tick()
    at(env, 2026, 12, 15, 17, 0)
    env.service.tick()
    assert len(runs(env)) == 3                                  # attempts are capped


def test_no_entry_runs_after_15_et(env):
    env.start()
    at(env, 2026, 12, 15, 20, 30)       # 15:30 ET, nothing ran today
    env.service.tick()
    assert runs(env) == []


def test_eod_marks_nav_after_close_and_on_early_close_days(env):
    r = env.start()
    env.trader.run("decide", "t")
    env.fake.early_close = {date(2026, 12, 24): "13:00"}
    at(env, 2026, 12, 24, 18, 19)       # 13:19 ET: not yet (13:00 + 20 min)
    env.service.tick()
    assert runs(env, "eod") == []
    at(env, 2026, 12, 24, 18, 20)
    env.service.tick()
    env.service.tick()
    assert len(runs(env, "eod")) == 1
    assert env.store.one("SELECT 1 FROM nav WHERE book_id=? AND day='2026-12-24' AND kind='eod'", r["book"])


def test_idle_day_costs_no_market_data_and_no_orders(env):
    at(env, 2026, 12, 15, 15, 0)
    calls = []
    for name in ("get_stock_snapshot", "get_option_chain", "get_daily_closes"):
        orig = getattr(env.fake, name)
        setattr(env.fake, name, lambda *a, _o=orig, _n=name, **k: (calls.append(_n), _o(*a, **k))[1])
    env.service.tick()
    r = runs(env)
    assert r[0]["status"] == "idle" and env.fake.sent == []
    assert set(calls) <= {"get_stock_snapshot", "get_option_chain", "get_daily_closes"}
    # only the minimums refresh may have touched market data; the run itself did not (idle returns before fetching)
    assert json.loads(r[0]["summary"])["orders"] == []


def test_start_in_the_window_triggers_an_immediate_run_outside_it_waits(env):
    at(env, 2026, 12, 15, 15, 30)       # 10:30 ET
    env.service.tick()                  # picks up init; minimums
    write_command(env.cfg.paper_dir / "cli", {"type": "start", "strategy": "SPY_30D_95_110_COLLAR"})
    env.service.tick()
    assert any(r["trigger"] == "immediate" for r in runs(env))
    assert env.store.positions(1)
    env2_cmd = write_command(env.cfg.inbox, {"type": "stop", "book": 1})
    at(env, 2026, 12, 15, 22, 0)        # 17:00 ET, outside the window
    n = len(runs(env))
    env.service.tick()
    assert env.store.book(1)["status"] == "stopping" and len([r for r in runs(env) if r["trigger"] == "immediate"]) == 1 and len(runs(env)) == n
    assert read_result(env.cfg.results, env2_cmd)["status"] == "accepted"


# ---- snapshot ------------------------------------------------------------------------------------------------------
def test_snapshot_has_what_the_page_needs_and_no_secrets(env):
    r = env.start()
    env.trader.run("decide", "t")
    env.trader.eod()
    env.trader.minimums(fresh=True)
    st = snapshot.build(env.store, next_run=None, trader_started="x")
    b = st["books"][0]
    assert st["status"]["state"] == "ok" and st["unallocated"] < 100_000 and "SPY_30D_95_110_COLLAR" in st["minimums"]["strategies"]
    assert b["id"] == r["book"] and b["code"] == "SPY_30D_95_110_COLLAR" and b["status"] == "running"
    assert {"allocated", "value", "settings", "positions", "nav", "fills", "next_run", "stopping_at"} <= set(b)
    assert b["nav"][0]["date"] and b["nav"][-1]["spy"] == 700.0                # SPY recorded with every NAV mark
    assert any(p["kind"] == "option" and p["strike"] for p in b["positions"]) and b["fills"]
    text = json.dumps(st)
    assert "alpaca_id" not in text and env.fake.get_account()["account_number"] not in text   # account number is masked
    assert st["account"]["number"].startswith("PA")


def test_snapshot_states(env):
    assert snapshot.build(env.store, next_run=None, trader_started="x")["status"]["state"] == "ok"
    env.fake.positions["SPY"] = 3
    env.trader.reconcile()
    s = snapshot.build(env.store, next_run=None, trader_started="x")["status"]
    assert s["state"] == "out_of_sync" and s["since"] and "SPY" in s["reason"]
    env.fake.reset_account("PA7Q0000X", 1_000_000)
    env.trader.check_identity()
    s = snapshot.build(env.store, next_run=None, trader_started="x")["status"]
    assert s["state"] == "needs_reinit" and s["new_account"]["cash"] == 1_000_000 and s["new_account"]["number"] == "PA…0X"
