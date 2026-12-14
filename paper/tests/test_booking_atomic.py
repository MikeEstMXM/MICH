""" a crash in the middle of booking a fill, then recovery: booked exactly once (expected SOUND)."""
from __future__ import annotations

from mich_paper.strategies import Plan
from test_engine import alpaca_matches_books, book_pos, fund, stub_plans


def test_crash_mid_booking_then_sync_books_exactly_once(env, monkeypatch):
    a, b = fund(env, 2)
    stub_plans(monkeypatch, {a: Plan(d_shares=60), b: Plan(d_shares=40)})
    real = env.store.apply_fill
    calls = {"n": 0}

    def flaky(*args, **kw):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("process died")
        return real(*args, **kw)

    monkeypatch.setattr(env.store, "apply_fill", flaky)
    env.trader.run("decide", "t")
    assert book_pos(env, a) == {} and book_pos(env, b) == {}           # rolled back as one unit
    monkeypatch.setattr(env.store, "apply_fill", real)
    for _ in range(3):
        env.trader.sync_orders()
    assert book_pos(env, a) == {"SPY": 60} and book_pos(env, b) == {"SPY": 40}
    alpaca_matches_books(env)
