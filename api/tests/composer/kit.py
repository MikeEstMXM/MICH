"""Small builders for specs used across the composer tests."""
from __future__ import annotations

import copy

BASE = {"version": 1, "core": {"spy_pct": 100}, "legs": []}


def leg(side="sell", type_="call", strike=None, qty=None, exit_=None):
    out = {"side": side, "type": type_, "strike": strike or {"pct_of_spot": 110}, "qty": qty or {"per_100_shares": 1}}
    if exit_ is not None:
        out["exit"] = exit_
    return out


def spec(*legs, core=100, when=None, execution=None, name=None, dte=None, **extra):
    s = copy.deepcopy(BASE)
    s["core"] = {"spy_pct": core}
    s["legs"] = [copy.deepcopy(l) for l in legs]
    if when is not None:
        s["when"] = when
    if execution is not None:
        s["execution"] = execution
    if name is not None:
        s["name"] = name
    if dte is not None:
        s["dte"] = dte
    s.update(extra)
    return s


def fields(err) -> list[str]:
    return [e["field"] for e in err.errors]
