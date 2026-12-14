"""Multi-run fuzz probe (third review): several runs in a row, Stop, lost responses, cancels that fail, late fills."""
from __future__ import annotations

import random
from datetime import timedelta

import pytest

from conftest import Env
from mich_paper.alpaca import AlpacaError
from mich_paper.planner import short_call_contracts
from mich_paper.strategies import Plan
from test_engine import CALL, PUT, fund, give, stub_plans
import mich_paper.engine as eng

CALL2 = "SPY270115C00780000"


@pytest.mark.parametrize("seed", range(int(__import__("os").environ.get("FUZZ_N", "120"))))
def test_multi_run_sequences(tmp_path, monkeypatch, seed):
    rng = random.Random(seed)
    env = Env(tmp_path)
    log = []
    if __import__("os").environ.get("NOCROSS"):
        monkeypatch.setattr(eng.Trader, "_cross_internally", lambda *a, **k: None)
    try:
        assert env.trader.initialise()
        env.fake.clock_now += timedelta(minutes=1)
        ids = fund(env, rng.randint(2, 3))
        for b in ids:
            if rng.random() < 0.7:
                give(env, b, "SPY", 100 * rng.randint(1, 3), 700.0)
            if rng.random() < 0.4:
                give(env, b, PUT, rng.choice([-1, 1, 2]), 5.0)
            if rng.random() < 0.4 and env.store.positions(b).get("SPY", 0) >= 100:
                give(env, b, CALL, -1, 3.0)
        real_submit = env.fake.submit_order
        real_cancel = env.fake.cancel_order
        for step in range(rng.randint(2, 5)):
            live = [b["id"] for b in env.store.live_books()]
            kind = rng.choice(["run", "run", "run", "stop", "late", "sync", "assign", "expire"] if __import__("os").environ.get("LIFE") else ["run", "run", "run", "stop", "late", "sync"])
            log.append(kind)
            if kind == "stop" and live:
                b = rng.choice(live)
                try:
                    env.trader.stop_book(b)
                except eng.Refused:
                    log.append("refused")
            elif kind == "late":
                for o in list(env.fake.orders.values()):
                    if o["status"] in ("new", "partially_filled") and rng.random() < 0.7:
                        env.fake.fill_rest(o["client_order_id"])
            elif kind == "sync":
                env.trader.sync()
            elif kind in ("assign", "expire"):
                for sym in (CALL, PUT, CALL2):
                    q = env.fake.positions.get(sym, 0)
                    if kind == "assign" and q < 0:
                        env.fake.assign(sym, 1)
                        break
                    if kind == "expire" and rng.random() < 0.3 and q:
                        env.fake.expire(sym)
                        break
            else:
                plans = {}
                for b in live:
                    have = env.store.positions(b)
                    sh = have.get("SPY", 0)
                    d_sh = rng.choice([0, 0, rng.randint(-sh, 300)]) if sh else rng.choice([0, 100, 200])
                    d_opt = {}
                    if rng.random() < 0.5:
                        d_opt[PUT] = rng.randint(-2, 3)
                    if rng.random() < 0.5 and sh + d_sh >= 100:
                        d_opt[CALL] = rng.randint(-((sh + d_sh) // 100), 1)
                    if rng.random() < 0.3 and sh + d_sh >= 200:
                        d_opt[CALL2] = -1
                    plans[b] = Plan(d_shares=d_sh, d_options={k: v for k, v in d_opt.items() if v})
                stub_plans(monkeypatch, plans)
                env.fake.fill_fraction = rng.choice([1, 1, 0.5, 0.0])
                mode = rng.choice(["ok", "ok", "lose_after", "lose_before", "cancel_fails"])
                log.append(mode)
                if mode == "lose_after":
                    env.fake.lose_response_once = True
                elif mode == "lose_before":
                    n = {"i": 0}

                    def sub(payload, n=n):
                        n["i"] += 1
                        if n["i"] == 1:
                            raise AlpacaError(0, "network error: TimeoutError")
                        return real_submit(payload)
                    monkeypatch.setattr(env.fake, "submit_order", sub)
                elif mode == "cancel_fails":
                    monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)
                r = env.trader.run("decide", "t")
                if __import__("os").environ.get("DBG"):
                    print("PLANS", {k:(v.d_shares, v.d_options) for k,v in plans.items()}, "fill", env.fake.fill_fraction, mode, r["status"], r["notes"])
                    for o in env.store.q("SELECT cid,symbol,side,qty,status,filled_qty,booked_qty,requests FROM orders"): print("  ", tuple(o))
                    print("  books", {b: env.store.positions(b) for b in ids}, "alp", env.fake.positions)
                monkeypatch.setattr(env.fake, "submit_order", real_submit)
                monkeypatch.setattr(env.fake, "cancel_order", real_cancel)
            env.fake.clock_now += timedelta(minutes=rng.choice([0, 1, 20]))
        # settle everything, then the books must equal Alpaca
        env.fake.fill_fraction = 1.0
        env.fake.clock_now += timedelta(minutes=30)
        monkeypatch.undo()
        env.trader.sync()
        diag = env.trader.reconcile()
        evs = [(e["kind"], e["message"][:140]) for e in env.events() if e["level"] != "info"]
        assert diag["ok"], (seed, log, diag, evs)
        for b in env.store.q("SELECT * FROM books"):
            pos = env.store.positions(b["id"])
            if b["status"] == "stopped":
                assert not pos, (seed, log, "stopped with positions", b["id"], pos)
            assert pos.get("SPY", 0) >= 100 * short_call_contracts(pos), (seed, log, b["id"], pos, evs)
    finally:
        env.store.close()
