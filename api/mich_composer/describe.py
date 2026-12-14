"""A spec in plain words: one sentence, and the same facts as a short list of settings for the results header.

Descriptive only: it says what the strategy does, never whether that is a good idea.
"""
from __future__ import annotations

from .spec import validate


def _n(x: float) -> str:
    return f"{x:g}"


def _strike_words(leg: dict) -> str:
    s = leg["strike"]
    if "delta" in s:
        return f"at about {_n(s['delta'])} delta"
    p = s["pct_of_spot"]
    if p == 100:
        return "at the money"
    return f"{_n(round(abs(p - 100), 4))}% {'above' if p > 100 else 'below'} spot"


def _qty_words(leg: dict) -> str:
    q = leg["qty"]
    if "risk_budget_pct" in q:
        return f"sized to risk {_n(q['risk_budget_pct'])}% of capital"
    r = q["per_100_shares"]
    if r == 1:
        return "one contract per 100 shares"
    return f"{_n(r)} contracts per 100 shares"


def _exit_words(leg: dict) -> str | None:
    x, sold = leg["exit"], leg["side"] == "sell"
    t = x["type"]
    if t == "expiry":
        return None
    if t == "close_at_dte":
        return f"{'bought back' if sold else 'sold'} when {x['dte']} days are left"
    pct = _n(x["pct"])
    if t == "take_profit_pct":
        return f"bought back once {pct}% of the premium is earned" if sold else f"sold once it is up {pct}%"
    return f"bought back once the loss reaches {pct}% of the premium" if sold else f"sold once it is down {pct}%"


def _leg_words(leg: dict) -> str:
    return f"{leg['side']} a {leg['dte']}-day {leg['type']} {_strike_words(leg)}"


def _when_words(when: dict) -> str | None:
    parts = []
    s = when.get("spy_vs_sma")
    if s:
        parts.append(f"SPY is {s['side']} its {s['days']}-day average")
    iv = when.get("iv")
    if iv:
        parts.append(f"implied volatility is {iv['side']} {_n(iv['pct'])}%")
    return " and ".join(parts) or None


def describe(spec: dict) -> str:
    """One plain sentence."""
    s = validate(spec)
    pct = s["core"]["spy_pct"]
    if pct == 100:
        core = "Hold 100% SPY"
    elif pct == 0:
        core = "Hold cash"
    else:
        core = f"Hold {_n(pct)}% SPY and {_n(100 - pct)}% cash"
    legs = s["legs"]
    if not legs:
        text = core
        w = _when_words(s["when"])
        return text + (f" when {w}" if w else "") + "."
    qtys = {_qty_words(l) for l in legs}
    shared = len(qtys) == 1
    bits = []
    for l in legs:
        b = _leg_words(l)
        if not shared:
            b += f" ({_qty_words(l)})"
        x = _exit_words(l)
        if x:
            b += f", {x}"
        bits.append(b)
    if len(bits) == 1:
        listed = bits[0]
    else:
        listed = ", ".join(bits[:-1]) + " and " + bits[-1]
    every = min(l["dte"] for l in legs)
    text = f"{core}, and about every {every} days {listed}"
    if shared:
        text += f", {next(iter(qtys))}"
    w = _when_words(s["when"])
    if w:
        text += f", but only when {w}"
    return text + "."


def params(spec: dict) -> list[dict]:
    """The `strategy.params` list of a result: [{key, label, value}] as the options page lists a built-in's settings."""
    s = validate(spec)
    out = [{"key": "core", "label": "SPY held", "value": f"{_n(s['core']['spy_pct'])}%"}]
    for i, l in enumerate(s["legs"], 1):
        v = f"{_strike_words(l)}, {l['dte']} days, {_qty_words(l)}"
        x = _exit_words(l)
        if x:
            v += f", {x}"
        out.append({"key": f"leg{i}", "label": f"Leg {i}: {l['side']} {l['type']}", "value": v})
    w = _when_words(s["when"])
    if w:
        out.append({"key": "when", "label": "Only when", "value": w})
    ex = s["execution"]
    out.append({"key": "slippage", "label": "Slippage", "value": f"{_n(ex['slippage'])} of the half spread"})
    return out
