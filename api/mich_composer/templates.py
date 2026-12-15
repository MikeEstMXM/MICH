"""Starting points for the composer: the three built-in strategies written as specs (each one is checked against the built-in in
`worker/tests/test_gate.py`: same CAGR and max drawdown over 2010-2023), and a blank spec."""
from __future__ import annotations

import copy

from .spec import validate

_COLLAR = {
    "version": 2, "underlying": "SPY", "name": "Collar 95/110", "core": {"pct": 100}, "dte": 30,
    "legs": [
        {"side": "buy", "type": "put", "strike": {"pct_of_spot": 95, "snap": "down"}, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "call", "strike": {"pct_of_spot": 110, "snap": "up"}, "qty": {"per_100_shares": 1}},
    ],
    "when": {}, "execution": {"slippage": 0, "no_quote": "use_last"},
}
_PARTIAL = {
    "version": 2, "underlying": "SPY", "name": "Partial covered call", "core": {"pct": 100}, "dte": 30,
    "legs": [{"side": "sell", "type": "call", "strike": {"pct_of_spot": 110}, "qty": {"per_100_shares": 0.4}}],
    "when": {}, "execution": {"slippage": 0.05, "no_quote": "skip"},
}
_PUT_SPREAD_COLLAR = {
    "version": 2, "underlying": "SPY", "name": "Put-spread collar", "core": {"pct": 100}, "dte": 30,
    "legs": [
        {"side": "buy", "type": "put", "strike": {"pct_of_spot": 95}, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "put", "strike": {"pct_of_spot": 80}, "qty": {"per_100_shares": 1}},
        {"side": "sell", "type": "call", "strike": {"pct_of_spot": 108}, "qty": {"per_100_shares": 1}},
    ],
    "when": {}, "execution": {"slippage": 0.05, "no_quote": "use_last_or_zero"},
}
_BLANK = {"version": 2, "underlying": "SPY", "name": "", "core": {"pct": 100}, "dte": 30, "legs": [], "when": {}, "execution": {"slippage": 0.05, "no_quote": "skip"}}

# id, label, one line, built-in it reproduces (None for blank), spec
_ALL = [
    ("collar", "Collar 95/110", "SPY with a bought put 5% below and a sold call 10% above, rolled monthly.", "SPY_30D_95_110_COLLAR", _COLLAR),
    ("cc", "Partial covered call", "SPY with a call 10% above sold on 40% of the shares, rolled monthly.", "PARTIAL_COVERED_CALL", _PARTIAL),
    ("psc", "Put-spread collar", "SPY with a put spread (95/80) bought and a call 8% above sold, rolled monthly.", "SPY_PUT_SPREAD_COLLAR", _PUT_SPREAD_COLLAR),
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
