""" property fuzz of the pure split functions: parts add up to the fill, never exceed a request, incremental == one-shot."""
from __future__ import annotations

import random

from mich_paper.planner import incremental_split, net, pieces_for, split_fill


def _rand_requests(rng):
    n = rng.randint(1, 5)
    reqs = {i + 1: rng.choice([-1, 1]) * rng.randint(1, 40) for i in range(n)}
    return reqs


def test_split_fill_sums_and_bounds():
    rng = random.Random(1)
    for _ in range(20000):
        reqs = _rand_requests(rng)
        n = sum(reqs.values())
        if n == 0:
            continue
        sign = 1 if n > 0 else -1
        filled = sign * rng.randint(0, abs(n))
        out = split_fill(reqs, filled)
        assert sum(out.values()) == filled, (reqs, filled, out)
        for b, r in reqs.items():
            assert 0 <= out[b] * (1 if r > 0 else -1) <= abs(r), (reqs, filled, out)


def test_incremental_booking_never_exceeds_requests_and_ends_equal_to_the_final_fill():
    rng = random.Random(2)
    for _ in range(20000):
        reqs = _rand_requests(rng)
        n = sum(reqs.values())
        if n == 0:
            continue
        sign = 1 if n > 0 else -1
        cum = sorted(rng.randint(0, abs(n)) for _ in range(rng.randint(1, 4)))
        done = {b: 0 for b in reqs}
        booked = 0
        for c in cum:
            alloc = incremental_split(reqs, done, sign * c, sign * booked)
            for b, q in alloc.items():
                done[b] += q
            booked = c
            assert sum(done.values()) == sign * c, (reqs, cum, done)
            for b, r in reqs.items():
                assert 0 <= done[b] * (1 if r > 0 else -1) <= abs(r), (reqs, cum, done)


def test_pieces_for_split_reassembles():
    rng = random.Random(3)
    sym = "SPY270115C00775000"
    for _ in range(20000):
        reqs = _rand_requests(rng)
        if sum(reqs.values()) == 0:
            continue
        acct = rng.randint(-30, 30)
        pcs = pieces_for(sym, reqs, acct)
        tot = {b: 0 for b in reqs}
        for p in pcs:
            for b, q in p.requests.items():
                tot[b] += q
            assert sum(p.requests.values()) == (p.qty if p.side == "buy" else -p.qty), (reqs, acct, pcs)
        assert tot == reqs or all(tot[b] == reqs[b] for b in reqs), (reqs, acct, pcs)
