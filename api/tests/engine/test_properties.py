"""Invariants that must hold for any prices: random markets, every strategy, every fill mode."""
import random
from datetime import date

import pytest

from mich_engine import RunConfig, get_strategy, run_backtest
from .helpers import market, security, weekdays


def random_market(rng, n_days=120, n_sec=6):
    s = weekdays(date(2023, 12, 20), n_days)
    secs = []
    for k in range(n_sec):
        px, closes, opens = rng.uniform(5, 200), [], []
        for _ in range(n_days):
            opens.append(px * rng.uniform(0.98, 1.02))
            px *= rng.uniform(0.93, 1.07)
            closes.append(px)
        start = rng.choice([0, 0, 0, rng.randrange(1, 30)])
        end = rng.choice([n_days - 1, n_days - 1, rng.randrange(60, n_days)])
        for i in range(n_days):
            if i < start or i > end or (rng.random() < 0.03 and start < i < end):
                closes[i] = opens[i] = None
        secs.append(security(f"S{k}", s, closes, opens, first=start, last=end, delisted=end < n_days - 1))
    return s, secs


@pytest.mark.parametrize("seed", range(25))
@pytest.mark.parametrize("fill", ["next_open", "close"])
@pytest.mark.parametrize("strat,params", [("hold", {}), ("rebal", {"freq": "M"}), ("rebal", {"freq": "Q"})])
def test_invariants(seed, fill, strat, params):
    rng = random.Random(seed)
    s, secs = random_market(rng)
    w = {x.id: 1 / len(secs) for x in secs}
    cfg = RunConfig(10_000, fill, fee_bps=rng.choice([0, 5, 50]), slippage_bps=rng.choice([0, 5, 100]))
    r = run_backtest(market(s, *secs), get_strategy(strat).build(w, params), cfg)
    # money is conserved: per-holding P&L adds up to the change in equity exactly
    assert sum(h.pnl for h in r.holdings) == pytest.approx(r.equity[-1] - 10_000, abs=1e-6)
    # long only, no leverage: never short, cash never negative (rebuilt from fills)
    cash, pos = 10_000.0, {}
    for f in r.fills:
        cash += -f.shares * f.price - f.fee if f.shares > 0 else -f.shares * f.price - f.fee
        pos[f.security_id] = pos.get(f.security_id, 0.0) + f.shares
        assert cash > -1e-6 and pos[f.security_id] > -1e-9
    # a fill only ever happens on a session where the security has a bar
    sec = {x.id: x for x in secs}
    for f in r.fills:
        assert f.date in sec[f.security_id].bars
    assert r.fees_paid == pytest.approx(sum(f.fee for f in r.fills))
    assert len(r.equity) == len(s) and all(e >= 0 for e in r.equity)
    # no position outlives a delisting
    for h in r.holdings:
        if h.delisted:
            assert h.shares_end == 0
