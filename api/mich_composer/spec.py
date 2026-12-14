"""The strategy spec: a small, versioned JSON document that says what a composed options strategy does.

Pure standard library. The API validates, describes and previews specs with it; the worker validates again (it never
trusts the API) and compiles the result into a citronix strategy. Nothing here knows about citronix or prices.

`validate(spec)` returns the *normalised* spec (every default filled in, numbers tidied, keys in a fixed shape) or raises
`SpecError`, which carries every problem found as `[{field, message}]`, with `field` a path such as `legs[1].strike.pct_of_spot`.
Unknown keys are errors at every level: a typo must not silently turn into a default.

Documented in docs/composer-spec.md. Bump `SCHEMA_VERSION` (and keep reading the old one) before changing what a field means.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

SCHEMA_VERSION = 1

# ---- bounds (one place: the docs, the UI limits and the tests all quote these) ----------------------------------------
MAX_LEGS = 4
NAME_MAX = 60
PCT_OF_SPOT = (50.0, 200.0)
DELTA = (0.02, 0.95)
DTE = (7, 180)
PER_100 = (0.05, 5.0)
RISK_BUDGET_PCT = (0.1, 10.0)
SMA_DAYS = (5, 400)
IV_PCT = (5.0, 150.0)
TAKE_PROFIT_PCT = (1.0, 1000.0)   # of the premium for a sold option (so at most 100), of the cost for a bought one
STOP_LOSS_PCT = (1.0, 500.0)      # of the premium for a sold option, of the cost for a bought one (so at most 100)
SLIPPAGE = (0.0, 1.0)
SIDES = ("buy", "sell")
TYPES = ("put", "call")
SNAPS = ("nearest", "down", "up")
NO_QUOTE = ("skip", "use_last", "use_last_or_zero")
EXITS = ("expiry", "close_at_dte", "take_profit_pct", "stop_loss_pct")
ABOVE_BELOW = ("above", "below")
DEFAULT_SLIPPAGE = 0.05
DATA_FIRST = "2010-01-04"   # the options data this is backtested on
DATA_LAST = "2023-12-29"
MIN_RANGE_DAYS = 30
MAX_ERRORS = 12


class SpecError(ValueError):
    """Everything wrong with a spec. `errors` is [{field, message}]; str() is the first one, so a plain `except ValueError` still reads well."""

    def __init__(self, errors: list[dict]):
        self.errors = errors[:MAX_ERRORS]
        first = self.errors[0]
        super().__init__(f"{first['field']}: {first['message']}" if first["field"] else first["message"])


class _Errs:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, field: str, message: str) -> None:
        if len(self.items) < MAX_ERRORS + 1:
            self.items.append({"field": field, "message": message})

    def raise_if_any(self) -> None:
        if self.items:
            raise SpecError(self.items)


# ---- small helpers ----------------------------------------------------------------------------------------------------
def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tidy(v: float) -> int | float:
    """95.0 -> 95, 0.1500000001 -> 0.15: the same spec always has the same hash, however the client spelled its numbers."""
    f = round(float(v), 6)
    return int(f) if f == int(f) and abs(f) < 1e15 else f


def _number(e: _Errs, path: str, v: Any, lo: float, hi: float, unit: str = "") -> float | None:
    if not _is_num(v):
        e.add(path, "must be a number")
        return None
    if not (lo <= v <= hi):
        e.add(path, f"must be between {_fmt(lo)} and {_fmt(hi)}{unit}")
        return None
    return float(v)


def _whole(e: _Errs, path: str, v: Any, lo: int, hi: int, unit: str = "") -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v != int(v):
        e.add(path, "must be a whole number")
        return None
    if not (lo <= v <= hi):
        e.add(path, f"must be between {lo} and {hi}{unit}")
        return None
    return int(v)


def _fmt(x: float) -> str:
    return f"{x:g}"


def _only_keys(e: _Errs, path: str, obj: dict, allowed: set[str], required: set[str] = frozenset()) -> None:  # type: ignore[assignment]
    for k in obj:
        if k not in allowed:
            e.add(f"{path}.{k}" if path else str(k), f"unknown field (allowed: {', '.join(sorted(allowed))})")
    for k in sorted(required):
        if k not in obj:
            e.add(f"{path}.{k}" if path else k, "is required")


def _one_of(e: _Errs, path: str, v: Any, options: tuple[str, ...]) -> str | None:
    if not isinstance(v, str) or v not in options:
        e.add(path, f"must be one of: {', '.join(options)}")
        return None
    return v


# ---- the validator ------------------------------------------------------------------------------------------------------
def validate(spec: Any) -> dict:
    """The normalised spec, or SpecError. Never mutates its argument."""
    e = _Errs()
    if not isinstance(spec, dict):
        raise SpecError([{"field": "", "message": "the spec must be a JSON object"}])
    _only_keys(e, "", spec, {"version", "name", "core", "legs", "when", "execution"}, {"version", "core"})
    out: dict[str, Any] = {"version": SCHEMA_VERSION}
    v = spec.get("version")
    if "version" in spec and (isinstance(v, bool) or v != SCHEMA_VERSION):
        e.add("version", f"must be {SCHEMA_VERSION} (the only version there is)")

    name = spec.get("name", "")
    if not isinstance(name, str) or len(name) > NAME_MAX or any(ord(c) < 32 or ord(c) == 127 for c in name):
        e.add("name", f"must be text of at most {NAME_MAX} characters")
        name = ""
    out["name"] = name.strip()

    core_pct = _core(e, spec.get("core"), out)
    legs = _legs(e, spec.get("legs", []), out)
    _when(e, spec.get("when", {}), out)
    _execution(e, spec.get("execution", {}), out)
    if core_pct is not None and legs is not None:
        _cross_checks(e, core_pct, out["legs"])
    e.raise_if_any()
    return out


def _core(e: _Errs, core: Any, out: dict) -> float | None:
    if not isinstance(core, dict):
        e.add("core", "must be an object like {\"spy_pct\": 100}")
        return None
    _only_keys(e, "core", core, {"spy_pct"}, {"spy_pct"})
    pct = _number(e, "core.spy_pct", core.get("spy_pct"), 0, 100, " (percent of capital)") if "spy_pct" in core else None
    out["core"] = {"spy_pct": _tidy(pct) if pct is not None else 0}
    return pct


def _legs(e: _Errs, legs: Any, out: dict) -> list | None:
    if not isinstance(legs, list):
        e.add("legs", "must be a list")
        return None
    if len(legs) > MAX_LEGS:
        e.add("legs", f"at most {MAX_LEGS} legs")
        legs = legs[:MAX_LEGS]
    out["legs"] = [_leg(e, f"legs[{i}]", leg) for i, leg in enumerate(legs)]
    return out["legs"]


def _leg(e: _Errs, p: str, leg: Any) -> dict:
    if not isinstance(leg, dict):
        e.add(p, "must be an object")
        return {}
    _only_keys(e, p, leg, {"side", "type", "strike", "dte", "qty", "exit"}, {"side", "type", "strike", "dte", "qty"})
    res: dict[str, Any] = {}
    res["side"] = _one_of(e, f"{p}.side", leg.get("side"), SIDES) if "side" in leg else None
    res["type"] = _one_of(e, f"{p}.type", leg.get("type"), TYPES) if "type" in leg else None
    res["strike"] = _strike(e, f"{p}.strike", leg.get("strike")) if "strike" in leg else None
    dte = _whole(e, f"{p}.dte", leg.get("dte"), *DTE, " days") if "dte" in leg else None
    res["dte"] = dte
    res["qty"] = _qty(e, f"{p}.qty", leg.get("qty")) if "qty" in leg else None
    res["exit"] = _exit(e, f"{p}.exit", leg.get("exit", {"type": "expiry"}), dte, res["side"])
    return res


def _strike(e: _Errs, p: str, s: Any) -> dict | None:
    if not isinstance(s, dict):
        e.add(p, "must be an object: {\"pct_of_spot\": 95} or {\"delta\": 0.25}")
        return None
    keys = set(s) & {"pct_of_spot", "delta"}
    if len(keys) != 1:
        e.add(p, "give exactly one of pct_of_spot or delta")
        _only_keys(e, p, s, {"pct_of_spot", "delta", "snap"})
        return None
    if "pct_of_spot" in s:
        _only_keys(e, p, s, {"pct_of_spot", "snap"})
        v = _number(e, f"{p}.pct_of_spot", s["pct_of_spot"], *PCT_OF_SPOT, " (percent of today's SPY price)")
        snap = _one_of(e, f"{p}.snap", s.get("snap", "nearest"), SNAPS)
        return None if v is None or snap is None else {"pct_of_spot": _tidy(v), "snap": snap}
    _only_keys(e, p, s, {"delta"})
    v = _number(e, f"{p}.delta", s["delta"], *DELTA, " (absolute delta)")
    return None if v is None else {"delta": _tidy(v)}


def _qty(e: _Errs, p: str, q: Any) -> dict | None:
    if not isinstance(q, dict):
        e.add(p, "must be an object: {\"per_100_shares\": 1} or {\"risk_budget_pct\": 1}")
        return None
    keys = set(q) & {"per_100_shares", "risk_budget_pct"}
    _only_keys(e, p, q, {"per_100_shares", "risk_budget_pct"})
    if len(keys) != 1:
        e.add(p, "give exactly one of per_100_shares or risk_budget_pct")
        return None
    if "per_100_shares" in q:
        v = _number(e, f"{p}.per_100_shares", q["per_100_shares"], *PER_100, " (contracts per 100 shares held)")
        return None if v is None else {"per_100_shares": _tidy(v)}
    v = _number(e, f"{p}.risk_budget_pct", q["risk_budget_pct"], *RISK_BUDGET_PCT, " (percent of capital)")
    return None if v is None else {"risk_budget_pct": _tidy(v)}


def _exit(e: _Errs, p: str, x: Any, dte: int | None, side: str | None) -> dict | None:
    if not isinstance(x, dict):
        e.add(p, "must be an object like {\"type\": \"expiry\"}")
        return None
    kind = _one_of(e, f"{p}.type", x.get("type"), EXITS) if "type" in x else None
    if "type" not in x:
        e.add(f"{p}.type", "is required")
    if kind == "expiry":
        _only_keys(e, p, x, {"type"})
        return {"type": "expiry"}
    if kind == "close_at_dte":
        _only_keys(e, p, x, {"type", "dte"}, {"dte"})
        hi = (dte - 1) if dte else DTE[1] - 1
        v = _whole(e, f"{p}.dte", x.get("dte"), 1, max(1, hi), " days left (less than the leg's own days to expiry)") if "dte" in x else None
        return None if v is None else {"type": kind, "dte": v}
    if kind in ("take_profit_pct", "stop_loss_pct"):
        _only_keys(e, p, x, {"type", "pct"}, {"pct"})
        lo, hi = TAKE_PROFIT_PCT if kind == "take_profit_pct" else STOP_LOSS_PCT
        if kind == "take_profit_pct" and side == "sell":
            hi = 100.0   # a sold option cannot earn more than the whole premium
        if kind == "stop_loss_pct" and side == "buy":
            hi = 100.0   # a bought option cannot lose more than the whole cost
        v = _number(e, f"{p}.pct", x.get("pct"), lo, hi, " (percent)") if "pct" in x else None
        return None if v is None else {"type": kind, "pct": _tidy(v)}
    return None


def _when(e: _Errs, w: Any, out: dict) -> None:
    res: dict[str, Any] = {}
    if not isinstance(w, dict):
        e.add("when", "must be an object")
        out["when"] = {}
        return
    _only_keys(e, "when", w, {"spy_vs_sma", "iv"})
    if "spy_vs_sma" in w:
        s = w["spy_vs_sma"]
        if not isinstance(s, dict):
            e.add("when.spy_vs_sma", "must be an object: {\"side\": \"above\", \"days\": 50}")
        else:
            _only_keys(e, "when.spy_vs_sma", s, {"side", "days"}, {"side", "days"})
            side = _one_of(e, "when.spy_vs_sma.side", s.get("side"), ABOVE_BELOW) if "side" in s else None
            days = _whole(e, "when.spy_vs_sma.days", s.get("days"), *SMA_DAYS, " days") if "days" in s else None
            if side and days:
                res["spy_vs_sma"] = {"side": side, "days": days}
    if "iv" in w:
        s = w["iv"]
        if not isinstance(s, dict):
            e.add("when.iv", "must be an object: {\"side\": \"below\", \"pct\": 25}")
        else:
            _only_keys(e, "when.iv", s, {"side", "pct"}, {"side", "pct"})
            side = _one_of(e, "when.iv.side", s.get("side"), ABOVE_BELOW) if "side" in s else None
            pct = _number(e, "when.iv.pct", s.get("pct"), *IV_PCT, " (percent annualised volatility)") if "pct" in s else None
            if side and pct is not None:
                res["iv"] = {"side": side, "pct": _tidy(pct)}
    out["when"] = res


def _execution(e: _Errs, x: Any, out: dict) -> None:
    if not isinstance(x, dict):
        e.add("execution", "must be an object")
        out["execution"] = {"slippage": DEFAULT_SLIPPAGE, "no_quote": "skip"}
        return
    _only_keys(e, "execution", x, {"slippage", "no_quote"})
    sl = _number(e, "execution.slippage", x.get("slippage", DEFAULT_SLIPPAGE), *SLIPPAGE, " (share of the half bid-ask spread paid beyond the mid)")
    nq = _one_of(e, "execution.no_quote", x.get("no_quote", "skip"), NO_QUOTE)
    out["execution"] = {"slippage": _tidy(sl if sl is not None else DEFAULT_SLIPPAGE), "no_quote": nq or "skip"}


def _cross_checks(e: _Errs, core_pct: float, legs: list[dict]) -> None:
    """The rules that look at more than one field. Only runs when every leg parsed (a broken leg has already been reported)."""
    if any(not leg or any(leg.get(k) is None for k in ("side", "type", "strike", "dte", "qty", "exit")) for leg in legs):
        return
    if core_pct == 0 and not legs:
        e.add("core.spy_pct", "nothing to run: hold some SPY or add a leg")
    per100 = [(i, l) for i, l in enumerate(legs) if "per_100_shares" in l["qty"]]
    budget = [(i, l) for i, l in enumerate(legs) if "risk_budget_pct" in l["qty"]]
    if core_pct == 0:
        for i, _ in per100:
            e.add(f"legs[{i}].qty", "per-100-shares sizing needs SPY in the core (with no shares there is nothing to size against)")
    # no naked calls: paper level 3 does not allow them, and a backtest of one would be a fiction.
    short_calls = [(i, l) for i, l in per100 if l["side"] == "sell" and l["type"] == "call"]
    covered = sum(l["qty"]["per_100_shares"] for _, l in short_calls)
    if short_calls and covered > 1.0 + 1e-9:
        e.add(f"legs[{short_calls[-1][0]}].qty.per_100_shares",
              f"sold calls cover {_fmt(round(covered, 4))} contracts per 100 shares held; at most 1 (no uncovered short calls)")
    for i, l in budget:
        if l["side"] == "sell" and l["type"] == "call":
            longs = sum(1 for _, m in budget if m["side"] == "buy" and m["type"] == "call")
            shorts = sum(1 for _, m in budget if m["side"] == "sell" and m["type"] == "call")
            if longs < shorts:
                e.add(f"legs[{i}].qty", "a sold call sized by risk budget must be paired with a bought call (a call spread): risk would be unlimited")
            break
    # a sold put sized by shares needs a bought put of at least the same size (a spread), or it is a naked short put
    sp = sum(l["qty"]["per_100_shares"] for _, l in per100 if l["side"] == "sell" and l["type"] == "put")
    bp = sum(l["qty"]["per_100_shares"] for _, l in per100 if l["side"] == "buy" and l["type"] == "put")
    if sp > bp + 1e-9:
        idx = [i for i, l in per100 if l["side"] == "sell" and l["type"] == "put"][-1]
        e.add(f"legs[{idx}].qty.per_100_shares",
              f"sold puts ({_fmt(round(sp, 4))} per 100 shares) are bigger than bought puts ({_fmt(round(bp, 4))}): that is a naked short put; "
              "buy a put at least as large, or size the legs by risk budget")
    pcts = {l["qty"]["risk_budget_pct"] for _, l in budget}
    if len(pcts) > 1:
        e.add(f"legs[{budget[-1][0]}].qty.risk_budget_pct", "all legs sized by risk budget share one budget: use the same percent on each")
    seen: dict[tuple, int] = {}
    for i, l in enumerate(legs):
        s = l["strike"]
        ident = (l["type"], l["dte"], s.get("pct_of_spot"), s.get("delta"), s.get("snap"))
        key = (l["side"],) + ident
        opp = ("sell" if l["side"] == "buy" else "buy",) + ident
        if key in seen:
            e.add(f"legs[{i}]", f"the same as leg {seen[key]}: use one leg with a larger size")
        elif opp in seen:
            e.add(f"legs[{i}]", f"cancels leg {seen[opp]} (the same {l['type']} bought and sold)")
        seen.setdefault(key, i)


# ---- identity -----------------------------------------------------------------------------------------------------------
def canonical(spec: dict) -> str:
    """Stable JSON of a normalised spec (without its name: a rename does not change what it does)."""
    body = {k: v for k, v in spec.items() if k != "name"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def spec_hash(spec: dict) -> str:
    """Full sha256 hex of the normalised spec. Equal for equal behaviour whatever the spelling or name."""
    return hashlib.sha256(canonical(validate(spec)).encode()).hexdigest()


HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def check_dates(d_from: Any, d_to: Any) -> tuple[str, str]:
    """ISO dates inside the data window, at least MIN_RANGE_DAYS apart. -> (from, to) or SpecError naming `from` / `to`."""
    from datetime import date
    e = _Errs()
    parsed: dict[str, date] = {}
    for name, v in (("from", d_from), ("to", d_to)):
        try:
            if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise ValueError
            parsed[name] = date.fromisoformat(v)
        except ValueError:
            e.add(name, "must be a date like 2015-03-02")
            continue
        if not (date.fromisoformat(DATA_FIRST) <= parsed[name] <= date.fromisoformat(DATA_LAST)):
            e.add(name, f"must be between {DATA_FIRST} and {DATA_LAST} (the options data we have)")
    e.raise_if_any()
    if (parsed["to"] - parsed["from"]).days < MIN_RANGE_DAYS:
        e.add("to", f"must be at least {MIN_RANGE_DAYS} days after the start")
    e.raise_if_any()
    return d_from, d_to
