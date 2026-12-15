"""A spec in plain words: the sentence (patterns agreed with the design, ~/boss/projects/mich-options/design/composer/spec.md, section 7),
a short code line for lists, and the same facts as a list of settings for the results header.

Descriptive only: it says what the strategy does, never whether that is a good idea.
"""
from __future__ import annotations

from .spec import validate

MINUS = "\u2212"


def _n(x: float) -> str:
    return f"{x:g}"


def _where(leg: dict) -> str:
    s = leg["strike"]
    kind = leg["type"]
    if "delta" in s:
        return f"a {_n(s['delta'])}-delta {kind}"
    p = s["pct_of_spot"]
    if p == 100:
        return f"a {kind} at the money"
    return f"a {kind} {_n(round(abs(p - 100), 4))}% {'above' if p > 100 else 'below'}"


def _size(leg: dict) -> str:
    q = leg["qty"]
    if "risk_budget_pct" in q:
        return f" with {_n(q['risk_budget_pct'])}% of capital a year"
    r = q["per_100_shares"]
    if r == 1:
        return ""
    if r < 1:
        return f" on {_n(round(r * 100, 4))}% of the shares"
    return f" {_n(r)} times per 100 shares"


def _exit(leg: dict) -> str:
    x = leg["exit"]
    t = x["type"]
    if t == "close_at_dte":
        return f" and close it at {x['dte']} days left"
    if t == "take_profit_pct":
        return f" and take profit at {_n(x['pct'])}%"
    if t == "stop_loss_pct":
        return f" and close it at a {_n(x['pct'])}% loss"
    return ""


def _only_when(when: dict, symbol: str) -> str:
    parts = []
    s = when.get("vs_sma")
    if s:
        parts.append(f"{symbol} is {s['side']} its {s['days']}-day average")
    iv = when.get("iv")
    if iv:
        parts.append(f"implied volatility is {iv['side']} {_n(iv['pct'])}%")
    return ", only when " + " and ".join(parts) if parts else ""


def describe(spec: dict) -> str:
    """The sentence: `Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above, only when SPY is above its 50-day average. (QQQ in place of SPY for a QQQ strategy.)`"""
    s = validate(spec)
    pct, sym = s["core"]["pct"], s["underlying"]
    hold = f"Hold {sym}." if pct == 100 else "Hold cash." if pct == 0 else f"Hold {_n(pct)}% {sym}, the rest in cash."
    if not s["legs"]:
        return hold
    bits = [f"{l['side']} {_where(l)}{_size(l)}{_exit(l)}" for l in s["legs"]]
    listed = bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]
    return f"{hold} Every {s['dte']} days, {listed}{_only_when(s['when'], sym)}."


def code_line(spec: dict) -> str:
    """`QQQ \u00b7 +P95 \u2212C110 \u00b7 30d`: the short mono line under a name, always led by the strategy's index. `QQQ \u00b7 60% \u00b7 +P95 \u00b7 30d` when less than all of the
    capital is in shares; `QQQ` (or `QQQ \u00b7 60%`) with no legs. + buy, \u2212 sell, strike as % or \u0394.25, size as \u00d70.4 or ` 1.5%`, then ` \u00b7 if 1` per condition count."""
    s = validate(spec)
    pct, sym = s["core"]["pct"], s["underlying"]
    head = sym if pct == 100 else f"{sym} \u00b7 {_n(pct)}%"
    if not s["legs"]:
        return head
    parts = []
    for l in s["legs"]:
        k = l["strike"]
        strike = f"\u0394{_n(k['delta']).lstrip('0')}" if "delta" in k else _n(k["pct_of_spot"])
        q = l["qty"]
        size = f" {_n(q['risk_budget_pct'])}%" if "risk_budget_pct" in q else ("" if q["per_100_shares"] == 1 else f"\u00d7{_n(q['per_100_shares'])}")
        parts.append(f"{'+' if l['side'] == 'buy' else MINUS}{'P' if l['type'] == 'put' else 'C'}{strike}{size}")
    out = f"{head} \u00b7 " + " ".join(parts) + f" \u00b7 {s['dte']}d"
    n_cond = len(s["when"])
    return out + (f" \u00b7 if {n_cond}" if n_cond else "")


def _where_short(leg: dict) -> str:
    s = leg["strike"]
    if "delta" in s:
        return f"at about {_n(s['delta'])} delta"
    p = s["pct_of_spot"]
    return "at the money" if p == 100 else f"{_n(round(abs(p - 100), 4))}% {'above' if p > 100 else 'below'} spot"


def _size_short(leg: dict) -> str:
    q = leg["qty"]
    if "risk_budget_pct" in q:
        return f"{_n(q['risk_budget_pct'])}% of capital a year"
    r = q["per_100_shares"]
    return "one contract per 100 shares" if r == 1 else f"{_n(r)} contracts per 100 shares"


def params(spec: dict) -> list[dict]:
    """The `strategy.params` list of a result: [{key, label, value}] as the options page lists a built-in's settings."""
    s = validate(spec)
    out = [{"key": "core", "label": f"{s['underlying']} held", "value": f"{_n(s['core']['pct'])}%"}]
    if s["legs"]:
        out.append({"key": "dte", "label": "Days to expiry", "value": f"{s['dte']} days"})
    for i, l in enumerate(s["legs"], 1):
        v = f"{_where_short(l)}, {_size_short(l)}"
        x = _exit(l).replace(" and ", "", 1)
        if x:
            v += f", {x}"
        out.append({"key": f"leg{i}", "label": f"Leg {i}: {l['side']} {l['type']}", "value": v})
    w = _only_when(s["when"], s["underlying"]).removeprefix(", only when ")
    if w:
        out.append({"key": "when", "label": "Only when", "value": w})
    out.append({"key": "slippage", "label": "Slippage", "value": f"{_n(s['execution']['slippage'])} of the half spread"})
    return out
