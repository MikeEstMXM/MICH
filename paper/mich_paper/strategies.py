"""citronix strategy classes as target generators.

Only the strategy classes are used (pinned vendored commit). Each run, a book's cash, shares and positions are loaded into a
fresh strategy instance, `on_step` runs against the live chain, and the *difference* in shares and option positions is the
book's request. Everything the strategy does to its own cash (modelled fills, interest, dividends) is ignored: the book's
cash only ever moves by real fills. Expiry, assignment and early exercise are not modelled by us either: they come from
Alpaca's account activities (lifecycle.py); positions that reach their expiry date are closed explicitly at the run.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

from .alpaca import is_option, parse_occ, to_compact, to_padded
from .market import UNDERLYING, Market, Quote

# key (as in the options section) -> (citronix class name, label)
CATALOG: dict[str, tuple[str, str]] = {
    "SPY_30D_95_110_COLLAR": ("SPYCollar95_110Strategy", "Collar 95/110"),
    "TREND_PUT_SPREAD": ("TrendPutSpreadStrategy", "Trend put spread"),
    "PARTIAL_COVERED_CALL": ("PartialCoveredCallStrategy", "Partial covered call"),
    "SPY_PUT_SPREAD_COLLAR": ("SPYPutSpreadCollarStrategy", "Put-spread collar"),
    "BULL_PUT_SPREAD": ("BullPutCreditSpreadStrategy", "Bull put spread"),
    "CONDITIONAL_BXMC": ("ConditionalBXMCStrategy", "Conditional covered call"),
    "CITRON_HMM_BXMC": ("CitronHMMBXMCStrategy", "Regime covered call"),
    "RISK_BUDGET_PUT_SPREAD": ("RiskBudgetedVariancePremiumStrategy", "Risk-budget put spread"),
    "DELTA_BUDGET_COLLAR": ("RiskBudgetedDeltaCollarStrategy", "Delta-budget collar"),
    "CITRON_HMM_COLLAR": ("CitronHMMCollarStrategy", "Regime collar"),
}

# the settings a person may set (same list as the options page); everything else keeps citronix's own value.
# (low, high) inclusive. Bools have no bounds.
BOUNDS: dict[str, tuple[float, float] | None] = {
    "target_dte": (20, 60), "sma_window": (5, 400), "risk_budget_pct": (0.001, 0.05), "use_delta_selection": None,
    "target_put_delta": (0.02, 0.5), "target_call_delta": (0.02, 0.5),
    "lookback": (120, 900),  # 900 + 40 warm-up sessions must fit the ~960 daily bars we fetch
    "refit_interval": (5, 252), "min_train_sessions": (20, 400), "entropy_window": (20, 250),
    "entropy_threshold": (0.1, 5.0), "entropy_persistence_days": (1, 20), "entropy_exit_hysteresis": (0.0, 3.0),
    "bernoulli_window": (10, 250), "bernoulli_z_threshold": (0.5, 5.0), "signal_lag": (0, 5),
}
STATE_KEYS = ("active_expiration", "base_shares", "pending_rebalance_shares", "reserved_collateral")


def citronix_commit() -> str:
    import options_backtester
    root = Path(options_backtester.__file__).resolve().parent.parent
    f = root / "COMMIT"
    return f.read_text().strip() if f.is_file() else "unknown"


def _module():
    from options_backtester.runner import historical_engine as he
    from options_backtester.strategies import citron_hmm_regime as hmm
    return he, hmm


def strategy_class(key: str):
    if key not in CATALOG:
        raise ValueError(f"unknown strategy {key!r}")
    he, hmm = _module()
    name = CATALOG[key][0]
    return getattr(he, name, None) or getattr(hmm, name)


def default_params(key: str) -> dict[str, Any]:
    """The settings exposed for a strategy with citronix's defaults (constructor + governor)."""
    _, hmm = _module()
    cls = strategy_class(key)
    out: dict[str, Any] = {}
    for n, p in inspect.signature(cls.__init__).parameters.items():
        if n in BOUNDS and p.default is not inspect.Parameter.empty:
            out[n] = p.default
    if "governor" in inspect.signature(cls.__init__).parameters:
        for n, p in inspect.signature(hmm.CitronRegimeGovernor.__init__).parameters.items():
            if n in BOUNDS and p.default is not inspect.Parameter.empty:
                out[n] = p.default
    return out


def normalise_settings(key: str, given: dict | None) -> dict[str, Any]:
    """Effective settings: defaults overridden by `given`. ValueError names the offending field."""
    base = default_params(key)
    given = given or {}
    if not isinstance(given, dict):
        raise ValueError("settings must be an object")
    out = dict(base)
    for k, v in given.items():
        if k not in base:
            raise ValueError(f"settings.{k}: not a setting of {key} (allowed: {', '.join(sorted(base)) or 'none'})")
        d = base[k]
        if isinstance(d, bool):
            if not isinstance(v, bool):
                raise ValueError(f"settings.{k}: must be true or false")
            out[k] = v
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"settings.{k}: must be a number")
        try:
            fv = float(v)
        except OverflowError:
            raise ValueError(f"settings.{k}: out of range") from None
        lo, hi = BOUNDS[k]  # type: ignore[misc]
        if fv != fv or fv in (float("inf"), float("-inf")) or not (lo <= fv <= hi):
            raise ValueError(f"settings.{k}: must be between {lo} and {hi}")
        if isinstance(d, int):
            if fv != int(fv):
                raise ValueError(f"settings.{k}: must be a whole number")
            v = int(fv)
        else:
            v = fv
        out[k] = v
    return out


def label_of(key: str) -> str:
    return CATALOG[key][1]


def build(key: str, settings: dict, governor_cache: dict | None = None):
    """A fresh strategy instance for these (effective) settings. HMM strategies share one governor per settings set."""
    _, hmm = _module()
    cls = strategy_class(key)
    sig = inspect.signature(cls.__init__).parameters
    kwargs = {k: v for k, v in settings.items() if k in sig}
    if "governor" in sig:
        gkw = {k: v for k, v in settings.items() if k in inspect.signature(hmm.CitronRegimeGovernor.__init__).parameters}
        ck = json.dumps(gkw, sort_keys=True)
        if governor_cache is not None and ck in governor_cache:
            kwargs["governor"] = governor_cache[ck]
        else:
            g = hmm.CitronRegimeGovernor(**gkw)
            if governor_cache is not None:
                governor_cache[ck] = g
            kwargs["governor"] = g
    return cls(**kwargs)


# ---- books as strategy input -----------------------------------------------------------------------------------------
@dataclass
class BookView:
    strategy: str
    settings: dict
    cash: float
    positions: dict[str, tuple[int, float]]   # compact symbol -> (qty, avg price); SPY shares included
    state: dict = field(default_factory=dict)
    id: int | None = None


@dataclass
class Plan:
    d_shares: int = 0
    d_options: dict[str, int] = field(default_factory=dict)   # compact symbol -> signed contracts to trade
    state: dict = field(default_factory=dict)                 # state to keep once the plan is booked
    opened: list[str] = field(default_factory=list)           # option symbols whose exposure grows
    notes: list[str] = field(default_factory=list)
    est_cash: float = 0.0
    ok: bool = True

    @property
    def empty(self) -> bool:
        return self.d_shares == 0 and not any(self.d_options.values())

    def as_json(self) -> dict:
        return {"d_shares": self.d_shares, "d_options": self.d_options, "state": self.state, "notes": self.notes}


def _state_from(strat) -> dict:
    out: dict[str, Any] = {}
    for k in STATE_KEYS:
        if not hasattr(strat, k):
            continue
        v = getattr(strat, k)
        out[k] = v.isoformat() if isinstance(v, date) else v
    return out


def _apply_state(strat, state: dict) -> None:
    for k in STATE_KEYS:
        if k not in state and k != "base_shares":
            continue
        v = state.get(k)
        if k == "active_expiration":
            v = date.fromisoformat(v) if v else None
        if k == "base_shares":
            v = int(v or 0)
        if hasattr(strat, k) or k in ("active_expiration", "base_shares"):
            setattr(strat, k, v)


def _price(symbol: str, qty: int, spot: float, quote_of: Callable[[str], Quote | None]) -> float | None:
    """Conservative price of trading `qty` (signed): buys at the ask, sells at the bid."""
    if not is_option(symbol):
        return spot * (1.001 if qty > 0 else 0.999)
    q = quote_of(symbol)
    if q is None:
        return None
    px = q.ask if qty > 0 else q.bid
    return px if px > 0 else (q.last or None)


def _run_once(view: BookView, cash_in: float, market: Market, today: date, governor_cache: dict) -> Plan:
    from options_backtester.runner.historical_engine import BacktestPosition
    strat = build(view.strategy, view.settings, governor_cache)
    strat.ledger.cash = float(cash_in)
    shares = view.positions.get(UNDERLYING, (0, 0.0))[0]
    if shares:
        strat.shares = shares
    _apply_state(strat, view.state)
    forced: dict[str, int] = {}
    for sym, (qty, avg) in view.positions.items():
        p = parse_occ(sym)
        if p is None:
            continue
        exp = date.fromisoformat(p["expiration"])
        if exp <= today:
            forced[sym] = -qty        # expiring today (or overdue): closed explicitly at this run, never modelled
            continue
        strat.positions[to_padded(sym)] = BacktestPosition(
            occ_symbol=to_padded(sym), strike=p["strike"], expiration_date=exp, option_type=p["type"], quantity=qty,
            entry_price=avg, entry_date=today)
    pre_shares = strat.shares
    pre = {to_compact(k): int(v.quantity) for k, v in strat.positions.items()}
    strat.on_step(session_date=today, spot=market.spot, data_store=market.data(), spots_history=market.spots(),
                  risk_free_rate=market.rate, dividend_yield=0.013)
    post = {to_compact(k): int(v.quantity) for k, v in strat.positions.items()}
    plan = Plan(d_shares=int(strat.shares) - int(pre_shares))
    for sym in set(pre) | set(post):
        d = post.get(sym, 0) - pre.get(sym, 0)
        if d:
            plan.d_options[sym] = d
    for sym, d in forced.items():
        plan.d_options[sym] = plan.d_options.get(sym, 0) + d
        if plan.d_options[sym] == 0:
            del plan.d_options[sym]
    held = {s: q for s, (q, _) in view.positions.items() if is_option(s)}
    plan.opened = sorted(s for s, d in plan.d_options.items() if abs(held.get(s, 0) + d) > abs(held.get(s, 0)))
    st = _state_from(strat)
    after_opts = {s: held.get(s, 0) + plan.d_options.get(s, 0) for s in set(held) | set(plan.d_options)}
    if not any(after_opts.values()):
        st["active_expiration"] = None  # no option held after this run: the strategy re-enters at the next one
    plan.state = st
    return plan


def plan_book(view: BookView, market: Market, today: date, quote_of: Callable[[str], Quote | None],
              governor_cache: dict, reserve: float, entry_reserve_pct: float = 0.0) -> Plan:
    """The book's request for this run. If the plan would take the book's cash below `reserve`, the strategy is shown
    less cash (so it buys fewer shares) until it fits; if it never fits, nothing is planned.

    A book that holds nothing yet keeps `entry_reserve_pct` of its cash out of the strategy's sight: citronix strategies spend
    everything on shares, and a collar's put costs more than its call pays, so without a cash cushion the book could open its
    first collar but never afford the next roll."""
    cash_in = view.cash * (1 - entry_reserve_pct) if not view.positions else view.cash
    for _ in range(8):
        plan = _run_once(view, cash_in, market, today, governor_cache)
        est = view.cash
        priced = True
        if plan.d_shares:
            est -= plan.d_shares * (_price(UNDERLYING, plan.d_shares, market.spot, quote_of) or 0)
        for sym, d in plan.d_options.items():
            px = _price(sym, d, market.spot, quote_of)
            if px is None:
                priced = False
                plan.notes.append(f"no quote for {sym}")
                break
            est -= d * 100 * px
        plan.est_cash = est
        if not priced:
            plan.ok = False
            return plan
        if plan.empty or est >= reserve:
            return plan
        cash_in = max(0.0, cash_in - (reserve - est))
        if cash_in <= 0:
            break
    plan = Plan(ok=False, notes=["not enough cash for the strategy's plan"], state=dict(view.state))
    return plan


def minimum_allocation(key: str, settings: dict, market: Market, quote_of: Callable[[str], Quote | None],
                       reserve: float, governor_cache: dict | None = None, ceiling: float = 5_000_000.0,
                       entry_reserve_pct: float = 0.0, price_drift: float = 0.03) -> dict:
    """Smallest cash at which this strategy opens at least one option leg at today's SPY price, found by running the
    strategy itself on a fresh book. Returns {amount, shares, legs} or {amount: None, reason}."""
    today = market.day
    cache = governor_cache if governor_cache is not None else {}
    # SPY can be higher by the time the first orders go out (a Start in the evening trades at the next 10:00): the amount must
    # still buy a whole block and open a leg if SPY is `price_drift` higher, or the book would buy shares and never hedge them
    higher = dataclasses.replace(market, spot=market.spot * (1 + price_drift))

    def trial(cash: float) -> Plan | None:
        try:
            p = plan_book(BookView(key, settings, cash, {}), market, today, quote_of, cache, reserve, entry_reserve_pct)
            q = plan_book(BookView(key, settings, cash, {}), higher, today, quote_of, cache, reserve, entry_reserve_pct)
        except Exception as e:  # a strategy that cannot run on today's chain has no minimum
            raise RuntimeError(f"{type(e).__name__}: {e}") from e
        return p if (p.ok and p.opened and q.ok and q.opened) else None

    lo, hi, cash = 0.0, None, 1000.0
    try:
        while cash <= ceiling:
            if trial(cash):
                hi = cash
                break
            lo, cash = cash, cash * 1.25
        if hi is None:
            # nothing found: either no leg ever opens, or (TREND_PUT_SPREAD) the strategy spends every dollar on shares and
            # opens its hedge only when the leftover cash happens to cover it, which no amount guarantees
            return {"amount": None, "reason": "no allocation reliably opens an option leg at today's price (the strategy buys shares with "
                                              "all its cash and opens its hedge only when what is left over happens to cover it)"}
        while hi - lo > 10:
            mid = (lo + hi) / 2
            if trial(mid):
                hi = mid
            else:
                lo = mid
        amount = float(int(hi) + (1 if hi > int(hi) else 0))
        p = trial(amount) or trial(amount + 10)
        if p is None:
            return {"amount": None, "reason": "not stable at the boundary"}
        return {"amount": amount, "shares": p.d_shares, "legs": sorted(p.d_options)}
    except RuntimeError as e:
        return {"amount": None, "reason": str(e)}
