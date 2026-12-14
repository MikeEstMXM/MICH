"""Starting points for the composer: the three built-in strategies written as specs (each one is checked against the built-in in
`worker/tests/test_gate.py`: same CAGR and max drawdown over 2010-2023), and a blank spec."""
from __future__ import annotations

import copy

from .spec import validate

_COLLAR = {
    "version": 1, "name": "Collar 95/110", "core": {"spy_pct": 100},
    "legs": [
        {"side": "buy", "type": "put", "strike": {"pct_of_spot": 95, "snap": "down"}, "dte": 30, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "call", "strike": {"pct_of_spot": 110, "snap": "up"}, "dte": 30, "qty": {"per_100_shares": 1}},
    ],
    "when": {}, "execution": {"slippage": 0, "no_quote": "use_last"},
}
_PARTIAL = {
    "version": 1, "name": "Partial covered call", "core": {"spy_pct": 100},
    "legs": [{"side": "sell", "type": "call", "strike": {"pct_of_spot": 110}, "dte": 30, "qty": {"per_100_shares": 0.4}}],
    "when": {}, "execution": {"slippage": 0.05, "no_quote": "skip"},
}
_PUT_SPREAD_COLLAR = {
    "version": 1, "name": "Put-spread collar", "core": {"spy_pct": 100},
    "legs": [
        {"side": "buy", "type": "put", "strike": {"pct_of_spot": 95}, "dte": 30, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "put", "strike": {"pct_of_spot": 80}, "dte": 30, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "call", "strike": {"pct_of_spot": 108}, "dte": 30, "qty": {"per_100_shares": 1}},
    ],
    "when": {}, "execution": {"slippage": 0.05, "no_quote": "use_last_or_zero"},
}
_BLANK = {"version": 1, "name": "", "core": {"spy_pct": 100}, "legs": [], "when": {}, "execution": {"slippage": 0.05, "no_quote": "skip"}}

# id, label, one line, built-in it reproduces (None for blank), spec
_ALL = [
    ("collar_95_110", "Collar 95/110", "SPY with a bought put 5% below and a sold call 10% above, rolled monthly.", "SPY_30D_95_110_COLLAR", _COLLAR),
    ("partial_covered_call", "Partial covered call", "SPY with a call 10% above sold on 40% of the shares, rolled monthly.", "PARTIAL_COVERED_CALL", _PARTIAL),
    ("put_spread_collar", "Put-spread collar", "SPY with a put spread (95/80) bought and a call 8% above sold, rolled monthly.", "SPY_PUT_SPREAD_COLLAR", _PUT_SPREAD_COLLAR),
    ("blank", "Blank", "SPY only. Add legs and conditions.", None, _BLANK),
]


def templates() -> list[dict]:
    out = []
    for tid, label, text, builtin, spec in _ALL:
        out.append({"id": tid, "label": label, "description": text, "builtin": builtin, "verified": builtin is not None,
                    "spec": validate(copy.deepcopy(spec))})
    return out


def by_builtin(key: str) -> dict:
    for t in templates():
        if t["builtin"] == key:
            return t["spec"]
    raise KeyError(key)
