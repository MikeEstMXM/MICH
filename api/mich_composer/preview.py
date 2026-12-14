"""Preview of a spec without a backtest: payoff at expiry, and the smallest capital that can run it at today's SPY price.

Pure standard library (Black-Scholes with `math.erf`). The backtest uses real quotes; the preview has none, so it prices every
option with one fixed, stated set of assumptions (`ASSUMPTIONS`). The *shape* of the curve (where it flattens, where it turns,
what the strikes are) is exact; the height of the curve by the size of the premiums is an estimate, and the response says so.
"""
from __future__ import annotations

import math

from .spec import validate

ASSUMPTIONS = {"model": "Black-Scholes", "volatility": 0.20, "rate": 0.04, "dividend_yield": 0.013,
               "note": "Premiums are estimated at 20% volatility; the backtest uses the real quotes."}
RANGE_PCT = 30      # SPY move shown: -30% .. +30%
STEP_PCT = 1
# Sizing guard, as the paper trader plans it (paper/mich_paper/config.py, strategies.minimum_allocation):
PRICE_DRIFT = 0.03       # SPY may be 3% higher by the time the first orders go out: the block must still fit
ENTRY_RESERVE = 0.02     # a new book keeps 2% of its cash out of the strategy's sight (the cushion for later rolls)
CASH_RESERVE = 25.0      # a book never plans below this
MAX_BLOCKS = 5000


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(kind: str, S: float, K: float, T: float, vol: float = ASSUMPTIONS["volatility"], r: float = ASSUMPTIONS["rate"],
             q: float = ASSUMPTIONS["dividend_yield"]) -> float:
    """European Black-Scholes; at or past expiry the intrinsic value."""
    if T <= 0 or vol <= 0:
        return max(0.0, S - K) if kind == "call" else max(0.0, K - S)
    sd = vol * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * vol * vol) * T) / sd
    d2 = d1 - sd
    if kind == "call":
        return S * math.exp(-q * T) * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * math.exp(-q * T) * _ncdf(-d1)


def bs_abs_delta(kind: str, S: float, K: float, T: float, vol: float = ASSUMPTIONS["volatility"], r: float = ASSUMPTIONS["rate"],
                 q: float = ASSUMPTIONS["dividend_yield"]) -> float:
    sd = vol * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * vol * vol) * T) / sd
    return math.exp(-q * T) * (_ncdf(d1) if kind == "call" else _ncdf(-d1))


def strike_of(leg: dict, S0: float) -> float:
    """The strike this leg would pick at spot S0 (without the listed-strike grid)."""
    s = leg["strike"]
    if "pct_of_spot" in s:
        return S0 * s["pct_of_spot"] / 100.0
    target, T = s["delta"], leg["dte"] / 365.0
    lo, hi = 0.2 * S0, 5.0 * S0
    for _ in range(80):   # |delta| falls with the strike for a call and rises for a put
        mid = 0.5 * (lo + hi)
        d = bs_abs_delta(leg["type"], S0, mid, T)
        if (d > target) == (leg["type"] == "call"):
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _legs_priced(s: dict, S0: float) -> list[dict]:
    out = []
    for l in s["legs"]:
        K = strike_of(l, S0)
        out.append({**l, "K": K, "prem": bs_price(l["type"], S0, K, l["dte"] / 365.0)})
    return out


def _leg_pnl(l: dict, S: float, t_ref: float) -> float:
    """Signed per-share P&L of one leg at the reference date, net of its estimated premium (+ for buy, - for sell)."""
    rem = l["dte"] / 365.0 - t_ref
    v = bs_price(l["type"], S, l["K"], rem)
    return (1 if l["side"] == "buy" else -1) * (v - l["prem"])


def _group_max_loss(group: list[dict], S0: float, t_ref: float) -> float:
    """Worst loss per one unit of a risk-budget group at the reference date, scanned over spot 0 .. 10x."""
    worst = 0.0
    for i in range(0, 401):
        S = S0 * (i / 40.0) if i else 0.0001
        worst = min(worst, sum(_leg_pnl(l, S, t_ref) for l in group))
    return -worst


def payoff(spec: dict, spot: float) -> dict:
    """P&L as a percentage of capital over SPY moves of -30%..+30%, at the earliest expiry among the legs."""
    s = validate(spec)
    S0 = float(spot)
    f = s["core"]["spy_pct"] / 100.0
    legs = _legs_priced(s, S0)
    t_ref = min((l["dte"] for l in legs), default=30) / 365.0
    per100 = [l for l in legs if "per_100_shares" in l["qty"]]
    budget = [l for l in legs if "risk_budget_pct" in l["qty"]]
    notes: list[str] = []
    units_budget = 0.0
    if budget:
        loss = _group_max_loss(budget, S0, t_ref)
        if loss > 1e-9:
            units_budget = budget[0]["qty"]["risk_budget_pct"] / 100.0 / loss
        else:
            notes.append("The legs sized by risk budget have no loss at expiry at these prices, so no size can be worked out.")
    if any(l["exit"]["type"] != "expiry" for l in legs):
        notes.append("The curve holds every leg to expiry; early exits are not drawn.")
    if s["when"]:
        notes.append("The curve is the payoff while the entry conditions hold.")
    pts, ref = [], []
    for m in range(-RANGE_PCT, RANGE_PCT + 1, STEP_PCT):
        S = S0 * (1 + m / 100.0)
        pnl = f * (S / S0 - 1.0)
        for l in per100:
            pnl += (f / S0) * l["qty"]["per_100_shares"] * _leg_pnl(l, S, t_ref)
        if budget:
            pnl += units_budget * sum(_leg_pnl(l, S, t_ref) for l in budget)
        pts.append({"move_pct": m, "pnl_pct": round(100 * pnl, 3)})
        ref.append({"move_pct": m, "pnl_pct": float(m)})
    strikes = [{"leg": i + 1, "strike": round(l["K"], 2), "premium_est": round(l["prem"], 2)} for i, l in enumerate(legs)]
    return {"points": pts, "reference": ref, "reference_label": "SPY buy and hold", "spot": round(S0, 2),
            "basis": "P&L as % of capital at the first expiry, net of estimated premiums", "legs": strikes,
            "assumptions": ASSUMPTIONS, "notes": notes}


def min_capital(spec: dict, spot: float) -> dict:
    """The smallest capital at which the strategy would open every one of its legs at `spot`.

    Same guard as the paper trader: whole 100-share blocks, SPY allowed to be 3% higher at the fill, 2% of the cash kept back as a
    cushion, 25 dollars never spent. A leg sized per 100 shares rounds to whole contracts (as the backtest does), so a 0.4 call overlay
    needs two blocks before it rounds to one contract. Estimate: the paper trader's own minimum (from live quotes) is the one
    that decides a Start.
    """
    s = validate(spec)
    f = s["core"]["spy_pct"] / 100.0
    legs = _legs_priced(s, float(spot))
    per100 = [l for l in legs if "per_100_shares" in l["qty"]]
    budget = [l for l in legs if "risk_budget_pct" in l["qty"]]
    out: dict = {"spot": round(float(spot), 2), "drift": PRICE_DRIFT, "reserve": ENTRY_RESERVE}
    need_cash = 0.0
    blocks = 0
    if f > 0:
        blocks = 1
        while per100 and any(int(round(blocks * l["qty"]["per_100_shares"])) < 1 for l in per100):
            blocks += 1
            if blocks > MAX_BLOCKS:
                return {**out, "amount": None, "reason": "no realistic amount opens every leg at these sizes"}
        need_cash = blocks * 100 * spot * (1 + PRICE_DRIFT) / f
    if budget:
        S0 = float(spot)
        loss = _group_max_loss(budget, S0, min(l["dte"] for l in legs) / 365.0)
        if loss <= 1e-9:
            return {**out, "amount": None, "reason": "the legs sized by risk budget have no loss at expiry at these prices, so no size can be worked out"}
        need_cash = max(need_cash, loss * 100.0 / (budget[0]["qty"]["risk_budget_pct"] / 100.0))
    if need_cash <= 0:
        return {**out, "amount": None, "reason": "nothing to size: the strategy holds no SPY and has no legs"}
    amount = need_cash / (1 - ENTRY_RESERVE) + CASH_RESERVE
    out.update({"amount": float(math.ceil(amount / 100.0) * 100), "shares": blocks * 100,
                "basis": "whole 100-share blocks, SPY up to 3% higher, 2% cash cushion; an estimate"})
    return out
