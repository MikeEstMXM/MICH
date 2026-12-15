"""Preview of a spec without a backtest: payoff at expiry, what each leg resolves to today, and the smallest capital that can run it.

Pure standard library (Black-Scholes with `math.erf`). The backtest uses real quotes; the preview has none, so it prices every
option with one fixed, stated set of assumptions (`ASSUMPTIONS`). The *shape* of the curve (where it flattens, where it turns,
what the strikes are) is exact; the height of the curve by the size of the premiums is an estimate, and the response says so.
All legs share one expiry (the spec's `dte`), so "payoff at expiry" is one curve.
"""
from __future__ import annotations

import math

from .spec import validate

ASSUMPTIONS = {"model": "Black-Scholes", "volatility": 0.20, "rate": 0.04, "dividend_yield": 0.013,
               "note": "Premiums are estimated at 20% volatility; the backtest uses the real quotes."}   # SPY's: the default
# One fixed, stated set per symbol (QQQ is the more volatile and yields less). Round numbers, not fitted: the shape is exact, the height an estimate.
ASSUMPTIONS_BY = {
    "SPY": ASSUMPTIONS,
    "QQQ": {"model": "Black-Scholes", "volatility": 0.25, "rate": 0.04, "dividend_yield": 0.006,
            "note": "Premiums are estimated at 25% volatility; the backtest uses the real quotes."},
}


def assumptions(underlying: str = "SPY") -> dict:
    return ASSUMPTIONS_BY[underlying]


RANGE_PCT = 30      # the underlying's move shown: -30% .. +30%
STEP_PCT = 0.5
# Sizing guard, as the paper trader plans it (paper/mich_paper/config.py, strategies.minimum_allocation):
PRICE_DRIFT = 0.03       # the price may be 3% higher by the time the first orders go out: the block must still fit
ENTRY_RESERVE = 0.02     # a new book keeps 2% of its cash out of the strategy's sight (the cushion for later rolls)
CASH_RESERVE = 25.0      # a book never plans below this
MAX_BLOCKS = 5000
STRIKE_GRID = 1.0        # whole dollars: the real chains list 0.5 to 10 dollar steps depending on the year, so a strike here is 'about'
DEBIT_LIMIT = 0.05       # the compiler skips a cycle that costs more than the cash at hand plus 5% of the account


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


def strike_of(leg: dict, S0: float, dte: int, a: dict = ASSUMPTIONS) -> float:
    """The strike this leg would pick at spot S0, on the listed grid (whole dollars; snap down/up/nearest as the backtest does)."""
    s = leg["strike"]
    if "pct_of_spot" in s:
        target = S0 * s["pct_of_spot"] / 100.0
        snap = s["snap"]
        k = math.floor(target + 1e-4) if snap == "down" else math.ceil(target - 1e-4) if snap == "up" else round(target)
        return float(k) * STRIKE_GRID
    target, T = s["delta"], dte / 365.0
    lo, hi = 0.2 * S0, 5.0 * S0
    for _ in range(80):   # |delta| falls with the strike for a call and rises for a put
        mid = 0.5 * (lo + hi)
        d = bs_abs_delta(leg["type"], S0, mid, T, a["volatility"], a["rate"], a["dividend_yield"])
        if (d > target) == (leg["type"] == "call"):
            lo = mid
        else:
            hi = mid
    return float(round(0.5 * (lo + hi)))


def _legs_priced(s: dict, S0: float) -> list[dict]:
    T = s["dte"] / 365.0
    a = assumptions(s["underlying"])
    v, r, q = a["volatility"], a["rate"], a["dividend_yield"]
    out = []
    for l in s["legs"]:
        K = strike_of(l, S0, s["dte"], a)
        out.append({**l, "K": K, "prem": bs_price(l["type"], S0, K, T, v, r, q), "delta": bs_abs_delta(l["type"], S0, K, T, v, r, q)})
    return out


def _leg_pnl(l: dict, S: float) -> float:
    """Signed per-share P&L of one leg at expiry, net of its estimated premium (+ for buy, - for sell)."""
    v = max(0.0, S - l["K"]) if l["type"] == "call" else max(0.0, l["K"] - S)
    return (1 if l["side"] == "buy" else -1) * (v - l["prem"])


def _budget_frac(l: dict, dte: int) -> float:
    """Share of capital a budget-sized leg spends on premium in one cycle: its yearly budget times the cycle's share of a year."""
    return l["qty"]["risk_budget_pct"] / 100.0 * dte / 365.0


def payoff(spec: dict, spot: float) -> dict:
    """P&L as a fraction of capital over moves of the underlying of -30%..+30% (0.5% steps) at the shared expiry."""
    s = validate(spec)
    S0 = float(spot)
    f = s["core"]["pct"] / 100.0
    legs = _legs_priced(s, S0)
    notes: list[str] = []
    if any(l["exit"]["type"] != "expiry" for l in legs):
        notes.append("The curve holds every leg to expiry; early exits are not drawn.")
    if s["when"]:
        notes.append("The curve is the payoff while the entry conditions hold.")
    curve, ref = [], []
    n = int(round(2 * RANGE_PCT / STEP_PCT))
    for k in range(n + 1):
        m = -RANGE_PCT + k * STEP_PCT
        S = S0 * (1 + m / 100.0)
        pnl = f * (S / S0 - 1.0)
        for l in legs:
            if "per_100_shares" in l["qty"]:
                pnl += (f / S0) * l["qty"]["per_100_shares"] * _leg_pnl(l, S)
            elif l["prem"] > 1e-6:   # sized by premium spend: units of the option per dollar of capital
                pnl += _budget_frac(l, s["dte"]) / l["prem"] * _leg_pnl(l, S)
        curve.append({"move": round(m / 100.0, 4), "pnl": round(pnl, 5)})
        ref.append({"move": round(m / 100.0, 4), "pnl": round(m / 100.0, 5)})
    return {"curve": curve, "reference": ref, "notes": notes}


def legs_today(spec: dict, spot: float) -> list[dict]:
    """What each leg resolves to at `spot`: strike (dollars and % of spot), estimated premium (dollars a share and % of spot), delta."""
    s = validate(spec)
    out = []
    for i, l in enumerate(_legs_priced(s, float(spot))):
        out.append({"leg": i, "side": l["side"], "type": l["type"], "strike": round(l["K"], 2), "strike_pct": round(100.0 * l["K"] / spot, 3),
                    "premium": round(l["prem"], 3), "premium_pct": round(100.0 * l["prem"] / spot, 4), "delta": round(l["delta"], 3)})
    return out


def facts(spec: dict, spot: float = 100.0) -> list[dict]:
    """Things worth knowing that do not stop a run."""
    s = validate(spec)
    out = []
    if s["when"] and not s["legs"]:
        out.append({"leg": None, "text": "No legs to switch", "blocking": False})
    legs = _legs_priced(s, float(spot))
    for i, a in enumerate(legs):
        for j in range(i):
            b = legs[j]
            if a["type"] == b["type"] and a["K"] == b["K"]:
                out.append({"leg": i, "text": f"Same contract as leg {j + 1} today: that cycle would not trade", "blocking": False})
    f = s["core"]["pct"] / 100.0
    cost = 0.0   # net premium paid in one cycle, as a fraction of capital (negative = a credit)
    for l in legs:
        sgn = 1 if l["side"] == "buy" else -1
        if "per_100_shares" in l["qty"]:
            cost += sgn * (f / float(spot)) * l["qty"]["per_100_shares"] * l["prem"]
        else:
            cost += _budget_frac(l, s["dte"])
    if cost > DEBIT_LIMIT:
        out.append({"leg": None, "text": f"Costs about {100 * cost:.1f}% of capital a cycle; a cycle over {100 * DEBIT_LIMIT:g}% of the account is not traded",
                    "blocking": False})
    return out


def min_capital(spec: dict, spot: float) -> dict:
    """The smallest capital at which the strategy would open every one of its legs at `spot`.

    Same guard as the paper trader: whole 100-share blocks, the price allowed to be 3% higher at the fill, 2% of the cash kept back as a
    cushion, 25 dollars never spent. A leg sized per 100 shares rounds to whole contracts (as the backtest does), so a 0.4 call overlay
    needs two blocks before it rounds to one contract; a leg sized by budget needs enough yearly budget for one contract a cycle.
    Estimate: the paper trader's own minimum (from live quotes) is the one that decides a Start.
    """
    s = validate(spec)
    f = s["core"]["pct"] / 100.0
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
    for l in budget:   # one contract costs prem * 100; the cycle's budget is capital * budget_frac
        if l["prem"] <= 1e-6:
            continue
        need_cash = max(need_cash, l["prem"] * 100.0 / _budget_frac(l, s["dte"]))
    if need_cash <= 0:
        return {**out, "amount": None, "reason": f"nothing to size: the strategy holds no {s['underlying']} and has no legs"}
    amount = need_cash / (1 - ENTRY_RESERVE) + CASH_RESERVE
    out.update({"amount": float(math.ceil(amount / 100.0) * 100), "shares": blocks * 100,
                "basis": f"whole 100-share blocks, {s['underlying']} up to 3% higher, 2% cash cushion; an estimate"})
    return out
