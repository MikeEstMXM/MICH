"""The trader's snapshot has the shape of the shared example `api-examples/paper/state.json` (the one the API's tests and the web's tests use).

The API passes `public/state.json` through (adding only `trader`), and the page's types (`web/lib/paper.ts`) are checked against that example,
so the example is only worth anything if the trader writes what it shows. This builds a real snapshot from a synthetic book and compares
the *shape*: the same keys at every level and the same kind of value (a null fits anything; an empty list or object says nothing).
A difference means the snapshot changed (or the example is out of date): see `api-examples/README.md` for how the two are brought together.
"""
from __future__ import annotations

import json
from pathlib import Path

from mich_paper import snapshot

from conftest import env  # noqa: F401
from test_engine import CALL, fund, give

EXAMPLE = Path(__file__).resolve().parents[2] / "api-examples" / "paper" / "state.json"   # /api-examples in the Docker test image
API_ONLY = {"trader"}   # added by the API (mich_api/paper.py), not written by the trader
MAPS = {"strategies", "defaults", "settings"}   # keyed by strategy or setting name, so the keys are data: only the keys both sides have are compared


def kind(v) -> str:
    return "null" if v is None else "number" if isinstance(v, (int, float)) and not isinstance(v, bool) else type(v).__name__


def differences(real, example, path: str = "state") -> list[str]:
    """Where the two differ in shape. A null on either side, and an empty list or object on either side, are not compared further."""
    if real is None or example is None:
        return []
    if kind(real) != kind(example):
        return [f"{path}: the trader writes a {kind(real)}, the example has a {kind(example)}"]
    if isinstance(real, dict):
        if not real or not example:
            return []
        out = []
        if path.rsplit(".", 1)[-1] not in MAPS:
            out = [f"{path}.{k}: in the example, not written by the trader" for k in sorted(set(example) - set(real))]
            out += [f"{path}.{k}: written by the trader, not in the example" for k in sorted(set(real) - set(example))]
        for k in set(real) & set(example):
            out += differences(real[k], example[k], f"{path}.{k}")
        return out
    if isinstance(real, list):
        return differences(real[0], example[0], f"{path}[]") if real and example else []
    return []


def test_the_snapshot_has_the_shape_of_the_shared_example(env):
    assert EXAMPLE.is_file(), f"{EXAMPLE} is missing: the test build must be able to see the repo's api-examples/ folder"
    a, = fund(env, 1)
    give(env, a, "SPY", 103, 703.4)
    give(env, a, CALL, -1, 5.5)
    env.store.setj("marks", {"day": "2026-12-15", "at": "2026-12-15T15:00:00Z", "marks": {"SPY": 707.1, CALL: 5.1}})
    env.store.setj("minimums", {"as_of": "2026-12-15T14:55:00Z", "spot": 700.0, "strategies": {"SPY_30D_95_110_COLLAR": {"label": "Collar 95/110", "amount": 73920.4}}})
    env.store.x("INSERT INTO nav(book_id,day,kind,spot,cash,stock_value,option_value,nav) VALUES(?,?,?,?,?,?,?,?)", a, "2026-12-14", "start", 700.0, 200000.0, 0.0, 0.0, 200000.0)
    env.store.x("INSERT INTO nav(book_id,day,kind,spot,cash,stock_value,option_value,nav) VALUES(?,?,?,?,?,?,?,?)", a, "2026-12-15", "eod", 707.0, 3200.0, 72831.3, -510.0, 75521.3)
    real = snapshot.build(env.store, next_run=None, trader_started="2026-12-14T11:00:00Z")
    real = json.loads(json.dumps(real, default=str))
    example = json.loads(EXAMPLE.read_text())["body"]
    assert not API_ONLY - set(example), "the example is the API's answer: it carries what the API adds"
    for k in API_ONLY:
        example.pop(k)
    assert real["books"][0]["positions"] and real["books"][0]["nav"] and real["books"][0]["fills"], "the synthetic book must have something in each list, or nothing is compared"
    found = differences(real, example)
    assert not found, "the trader's state.json and api-examples/paper/state.json differ:\n  " + "\n  ".join(found)
