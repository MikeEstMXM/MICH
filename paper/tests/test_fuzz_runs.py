"""Randomized runs through the whole money path (netting, caps, partial fills, re-quotes, late fills); invariants after each."""
from __future__ import annotations

import random

import pytest

from conftest import Env
from mich_paper.planner import short_call_contracts
from mich_paper.strategies import Plan
from test_engine import CALL, PUT, fund, give, stub_plans

@pytest.mark.parametrize("seed", [*range(150), 696])   # 24 and 696 once sent a net order the wrong way round
def test_random_run_keeps_books_equal_to_alpaca_and_books_covered(tmp_path, monkeypatch, seed):
    rng = random.Random(seed)
    env = Env(tmp_path)
    try:
        assert env.trader.initialise()
        from datetime import timedelta
        env.fake.clock_now += timedelta(minutes=1)
        n = rng.randint(2, 3)
        ids = fund(env, n)
        plans = {}
        for b in ids:
            if rng.random() < 0.6:
                give(env, b, "SPY", 100 * rng.randint(1, 3), 700.0)
            if rng.random() < 0.4:
                give(env, b, PUT, rng.choice([-2, -1, 1, 2]), 5.0)
        for b in ids:
            have = env.store.positions(b)
            sh = have.get("SPY", 0)
            d_sh = rng.choice([0, 0, rng.randint(-sh, 300)]) if sh else rng.choice([0, 100, 200])
            d_opt = {}
            if rng.random() < 0.6:
                d_opt[PUT] = rng.randint(-2, 3)
            if rng.random() < 0.4 and sh + d_sh >= 100:
                d_opt[CALL] = -rng.randint(1, (sh + d_sh) // 100)
            d_opt = {k: v for k, v in d_opt.items() if v}
            plans[b] = Plan(d_shares=d_sh, d_options=d_opt)
        stub_plans(monkeypatch, plans)
        env.fake.fill_fraction = rng.choice([1, 1, 0.5, 0.3, 0.0])
        if rng.random() < 0.3:
            monkeypatch.setattr(env.fake, "cancel_order", lambda oid: None)   # cancels never land
        env.trader.run("decide", "t")
        # late fills of whatever is still working
        for o in list(env.fake.orders.values()):
            if o["status"] in ("new", "partially_filled") and rng.random() < 0.7:
                env.fake.fill_rest(o["client_order_id"])
        env.fake.clock_now += timedelta(minutes=20)
        monkeypatch.undo()
        res = env.trader.sync()
        diag = env.trader.reconcile()
        assert diag["ok"], (seed, diag, [(e["kind"], e["message"][:120]) for e in env.events() if e["level"] != "info"])
        for b in ids:
            pos = env.store.positions(b)
            assert pos.get("SPY", 0) >= 0
    finally:
        env.store.close()
