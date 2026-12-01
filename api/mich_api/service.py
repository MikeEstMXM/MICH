"""Turns a validated request into engine inputs, runs it, and shapes the JSON answer.

Everything user-supplied is validated here (and rejected with a 422 that names the field) before any file is touched.
"""
from __future__ import annotations

import calendar as _cal
import math
import re
import time
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from threading import BoundedSemaphore, Lock
from typing import Mapping

from mich_engine import (BacktestAborted, MarketData, ParamError, RunConfig, REGISTRY, get_strategy, run_backtest)
from mich_engine.result import BacktestResult
from mich_engine.strategy import RESERVED_PARAM_NAMES

from .catalog import Catalog, Security
from .config import Settings
from .errors import ApiError, bad
from .indexes import IndexData
from .ratelimit import RateLimiter
from .store import BarStore

PERIODS = ("1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "Max")
ID_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}(@[0-9]{4}-[0-9]{2}-[0-9]{2})?", re.ASCII)
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
UNIVERSE_RE = re.compile(r"[a-z0-9]{1,16}", re.ASCII)
NUM_RE = re.compile(r"-?[0-9]{1,12}(\.[0-9]{1,8})?", re.ASCII)
MIN_AMOUNT, MAX_AMOUNT = 100.0, 100_000_000.0
MAX_BPS = 500.0
MAX_QUERY_LEN = 4096
CORE_PARAMS = RESERVED_PARAM_NAMES


# -- parsing helpers -----------------------------------------------------------------------------------------------

def _num(field: str, raw: str, lo: float, hi: float) -> float:
    if not NUM_RE.fullmatch(raw):
        raise bad("invalid_number", f"{field} must be a plain number", field)
    v = float(raw)
    if not (lo <= v <= hi):
        raise bad("out_of_range", f"{field} must be between {lo:g} and {hi:g}", field)
    return v


def _date(field: str, raw: str) -> date:
    if not DATE_RE.fullmatch(raw):
        raise bad("invalid_date", f"{field} must be YYYY-MM-DD", field)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise bad("invalid_date", f"{field} is not a real date", field) from None


def _months_back(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return date(y, m + 1, min(d.day, _cal.monthrange(y, m + 1)[1]))


def resolve_range(cat: Catalog, start: str | None, end: str | None, period: str | None) -> tuple[date, date, int, int]:
    """-> (first session, last session, index of first, index of last). Dates snap inward to real sessions."""
    sessions = cat.sessions
    last = cat.last_session
    if start is None and end is None:
        if period is None:
            raise bad("missing_period", "give from and to, or p (1M, 3M, 6M, YTD, 1Y, 3Y, 5Y, Max)", "p")
        if period not in PERIODS:
            raise bad("invalid_period", f"p must be one of {', '.join(PERIODS)}", "p")
        lo = {"1M": lambda: _months_back(last, 1), "3M": lambda: _months_back(last, 3),
              "6M": lambda: _months_back(last, 6), "YTD": lambda: date(last.year, 1, 1),
              "1Y": lambda: _months_back(last, 12), "3Y": lambda: _months_back(last, 36),
              "5Y": lambda: _months_back(last, 60), "Max": lambda: cat.first_session}[period]()
        d0, d1 = max(lo, cat.first_session), last
    else:
        if start is None or end is None:
            raise bad("missing_period", "give both from and to", "from" if start is None else "to")
        d0, d1 = _date("from", start), _date("to", end)
        if d0 < cat.first_session or d0 > last:
            raise bad("date_out_of_range", f"from must be between {cat.first_session} and {last}", "from")
        if d1 < cat.first_session or d1 > last:
            raise bad("date_out_of_range", f"to must be between {cat.first_session} and {last}", "to")
    i0, i1 = bisect_left(sessions, d0), bisect_right(sessions, d1) - 1
    if i1 - i0 + 1 < 2:
        raise bad("range_too_short", "the period must cover at least 2 trading sessions", "to")
    return sessions[i0], sessions[i1], i0, i1


@dataclass(frozen=True)
class RunRequest:
    holdings: tuple[tuple[str, float], ...]  # (id as given, weight in percent)
    start: str | None
    end: str | None
    period: str | None
    amount: float
    strategy: str
    strategy_params: tuple[tuple[str, str], ...]
    benchmark: str
    fee_bps: float
    slippage_bps: float
    fill: str
    universe: str | None = None  # index id: only members of it (on the day) can be bought


def parse_run(query: list[tuple[str, str]], settings: Settings) -> RunRequest:
    seen: dict[str, str] = {}
    for k, v in query:
        if k in seen:
            raise bad("duplicate_parameter", f"'{k}' given more than once", k)
        seen[k] = v
    strategy = seen.get("s", "hold")
    try:
        strat_cls = get_strategy(strategy)
    except ParamError as e:
        raise bad("invalid_strategy", str(e), "s") from None
    allowed = CORE_PARAMS | {p.name for p in strat_cls.params}
    for k in seen:
        if k not in allowed:
            raise bad("unknown_parameter", f"unknown parameter '{k}'", k)
    if len(seen.get("h", "")) > 2500:
        raise bad("too_long", "h is too long", "h")

    holdings = []
    raw_h = seen.get("h", "")
    if not raw_h:
        raise bad("missing_holdings", "h is required: SYMBOL:weight pairs, comma separated, weights in percent", "h")
    parts = raw_h.split(",")
    if len(parts) > settings.max_holdings:
        raise bad("too_many_holdings", f"at most {settings.max_holdings} holdings per run", "h")
    for part in parts:
        sid, _, w = part.partition(":")
        sid = sid.strip().upper() if "@" not in sid and sid.isascii() else sid.strip()
        if not ID_RE.fullmatch(sid):
            raise bad("invalid_symbol", f"'{part[:24]}' is not a valid symbol", "h")
        if not w:
            raise bad("missing_weight", f"{sid} needs a weight, e.g. {sid}:25", "h")
        holdings.append((sid, _num("weight", w, 0.0, 100.0)))
    if any(w <= 0 for _, w in holdings):
        raise bad("invalid_weight", "weights must be above 0", "h")
    if abs(sum(w for _, w in holdings) - 100.0) > 0.05:
        raise bad("weights_total", f"weights must add up to 100% (they add up to {sum(w for _, w in holdings):.2f}%)", "h")
    if len({sid for sid, _ in holdings}) != len(holdings):
        raise bad("duplicate_holding", "each symbol can appear once", "h")

    bench = seen.get("b", "QQQ").strip()
    bench = bench.upper() if "@" not in bench and bench.isascii() else bench
    if not ID_RE.fullmatch(bench):
        raise bad("invalid_symbol", "b is not a valid symbol", "b")
    fill = seen.get("fill", "open")
    if fill not in ("open", "close"):
        raise bad("invalid_fill", "fill must be 'open' or 'close'", "fill")
    universe = seen.get("u")
    if universe is not None and not UNIVERSE_RE.fullmatch(universe):
        raise bad("invalid_universe", "u is not a valid index id", "u")
    period = seen.get("p")
    if period is not None and period not in PERIODS:
        raise bad("invalid_period", f"p must be one of {', '.join(PERIODS)}", "p")
    return RunRequest(
        holdings=tuple(holdings), start=seen.get("from"), end=seen.get("to"), period=period,
        amount=_num("a", seen.get("a", "10000"), MIN_AMOUNT, MAX_AMOUNT), strategy=strategy,
        strategy_params=tuple(sorted((p.name, seen[p.name]) for p in strat_cls.params if p.name in seen)),
        benchmark=bench, fee_bps=_num("fee", seen.get("fee", "0"), 0, MAX_BPS),
        slippage_bps=_num("slip", seen.get("slip", "5"), 0, MAX_BPS), fill=fill, universe=universe)


# -- the service -----------------------------------------------------------------------------------------------------

class SimService:
    def __init__(self, settings: Settings, catalog: Catalog, store: BarStore, data_version: str, indexes: IndexData | None = None):
        self.s, self.cat, self.store, self.version = settings, catalog, store, data_version
        self.indexes = indexes or IndexData()
        self._cache: OrderedDict[tuple, dict] = OrderedDict()
        self._cache_lock = Lock()
        self.slots = BoundedSemaphore(settings.max_concurrent_runs)  # runs computing at once
        self.global_limiter = RateLimiter(settings.global_run_burst, settings.global_run_per_min)  # runs started, all visitors

    # id resolution: "AAPL" is fine if the ticker only ever had one life, or only one life overlaps the period.
    def resolve(self, raw: str, field: str, d0: date, d1: date) -> Security:
        sec = self.cat.securities.get(raw)
        if sec is not None:
            return sec
        if "@" in raw:
            raise bad("unknown_symbol", f"{raw} is not in the data", field)
        ids = self.cat.by_symbol.get(raw)
        if not ids:
            raise bad("unknown_symbol", f"{raw} is not in the data", field)
        overlapping = [i for i in ids if self.cat.securities[i].first_trade <= d1 and self.cat.securities[i].last_trade >= d0]
        if len(overlapping) == 1:
            return self.cat.securities[overlapping[0]]
        if not overlapping:
            raise bad("holding_out_of_range", f"{raw} did not trade in this period", field, symbol=raw)
        raise bad("ambiguous_symbol",
                  f"{raw} belonged to different companies in this period; pick one: {', '.join(overlapping)}",
                  field, symbol=raw, options=overlapping)

    def _check_window(self, sec: Security, d0: date, d1: date, field: str) -> None:
        if sec.bad_prices:
            raise bad("bad_data", f"{sec.symbol} has unusable adjusted prices in the data and cannot be simulated", field,
                      symbol=sec.symbol)
        if sec.last_trade < d0:
            raise bad("holding_out_of_range",
                      f"{sec.symbol} stopped trading on {sec.last_trade}, before this period starts", field,
                      symbol=sec.symbol, last_trade=sec.last_trade.isoformat())
        if sec.first_trade > d1:
            raise bad("holding_out_of_range",
                      f"{sec.symbol} only starts trading on {sec.first_trade}, after this period ends", field,
                      symbol=sec.symbol, first_trade=sec.first_trade.isoformat())

    def run(self, req: RunRequest, t0: float | None = None) -> dict:
        t0 = time.monotonic() if t0 is None else t0  # the clock starts when the request arrived, queueing included
        deadline = t0 + self.s.compute_timeout_s
        strat_cls = get_strategy(req.strategy)
        if req.fill == "close" and not strat_cls.allows_close_fill:
            raise bad("fill_not_allowed", f"{strat_cls.label} reacts to prices, so it must fill at the next open "
                      "(filling at the close that produced the signal would be look-ahead)", "fill")
        if req.universe is not None and req.universe not in self.indexes.ids:
            have = ", ".join(self.indexes.ids) or "none loaded"
            raise bad("invalid_universe", f"u must be one of: {have}", "u")
        d0, d1, i0, i1 = resolve_range(self.cat, req.start, req.end, req.period)

        picked: list[tuple[Security, float]] = []
        for raw, w in req.holdings:
            sec = self.resolve(raw, "h", d0, d1)
            self._check_window(sec, d0, d1, "h")
            picked.append((sec, w))
        if len({s.id for s, _ in picked}) != len(picked):
            raise bad("duplicate_holding", "each symbol can appear once", "h")
        bench = self.resolve(req.benchmark, "b", d0, d1)
        self._check_window(bench, d0, d1, "b")
        if bench.first_trade > d0:
            raise bad("benchmark_starts_late",
                      f"{bench.symbol} only has data from {bench.first_trade}; pick another benchmark or a later start", "b",
                      symbol=bench.symbol, first_trade=bench.first_trade.isoformat())

        key = (self.version, tuple(sorted((s.id, w) for s, w in picked)), d0, d1, bench.id, req.amount, req.strategy,
               req.strategy_params, req.fee_bps, req.slippage_bps, req.fill, req.universe)
        params = self._params(req, d0, d1, picked, bench)
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return {**hit, "params": params}  # same numbers, but echo what *this* request asked for

        wait = self.global_limiter.check("all")  # whole-site cap on fresh computations
        if wait:
            raise ApiError(503, "busy", "The simulator is busy. Try again in a few seconds.", headers={"Retry-After": str(wait)},
                           extra={"retry_after": wait})
        if not self.slots.acquire(timeout=self.s.busy_wait_s):
            raise ApiError(503, "busy", "The simulator is busy. Try again in a few seconds.", headers={"Retry-After": "5"},
                           extra={"retry_after": 5})
        try:
            out = self._compute(req, d0, d1, i0, i1, picked, bench, params, deadline, t0)
        finally:
            self.slots.release()
        with self._cache_lock:
            self._cache[key] = out
            while len(self._cache) > self.s.result_cache_size:
                self._cache.popitem(last=False)
        return out

    def _compute(self, req, d0, d1, i0, i1, picked, bench, params, deadline, t0) -> dict:
        total_w = sum(w for _, w in picked)
        weights = {s.id: w / total_w for s, w in picked}
        try:
            strategy = get_strategy(req.strategy).build(weights, dict(req.strategy_params))
        except ParamError as e:
            raise bad("invalid_strategy_param", str(e), e.name) from None

        need = {s.id: s for s, _ in picked}
        need.setdefault(bench.id, bench)
        data, broken = self.store.load(list(need.values()), d0, d1)
        if broken:
            sym = next(iter(broken))
            raise bad("bad_data", f"{data[sym].symbol} has unusable adjusted prices in this period", "h", symbol=data[sym].symbol)
        sessions = self.cat.sessions[i0:i1 + 1]
        cfg = RunConfig(initial_cash=req.amount, fill="next_open" if req.fill == "open" else "close",
                        fee_bps=req.fee_bps, slippage_bps=req.slippage_bps, members_only=req.universe)
        ref_cfg = RunConfig(initial_cash=req.amount, fill=cfg.fill, fee_bps=req.fee_bps, slippage_bps=req.slippage_bps)  # benchmark: never limited
        tags = ({req.universe: {s.id: self.indexes.for_security(req.universe, s) for s, _ in picked}} if req.universe else {})
        try:
            main = run_backtest(MarketData(sessions, {s.id: data[s.id] for s, _ in picked}, tags), strategy, cfg, deadline)
            bench_strategy = get_strategy("hold").build({bench.id: 1.0}, {})
            ref = run_backtest(MarketData(sessions, {bench.id: data[bench.id]}), bench_strategy, ref_cfg, deadline)
        except BacktestAborted:
            raise ApiError(504, "timeout", "That run took too long. Try fewer holdings or a shorter period.") from None
        except ValueError:  # the engine refused the prices (non-finite or not positive)
            raise bad("bad_data", "The price data for this run is unusable.", "h") from None
        out = self._shape(req, d0, d1, picked, bench, main, ref, params)
        out["meta"]["elapsed_ms"] = round((time.monotonic() - t0) * 1000)
        return out

    def _params(self, req, d0, d1, picked, bench) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {
            "holdings": [{"id": s.id, "symbol": s.symbol, "weight": w} for s, w in picked],
            "from": iso(d0), "to": iso(d1), "period": req.period if req.start is None else None, "amount": req.amount,
            "strategy": {"key": req.strategy, "params": dict(req.strategy_params)},
            "benchmark": bench.id, "fee_bps": req.fee_bps, "slippage_bps": req.slippage_bps, "fill": req.fill,
            "universe": req.universe}

    def _member_sessions(self, index_id: str, sec: Security, d0: date, d1: date) -> int:
        """Sessions of the run in which this security was a member of the index."""
        sessions, n = self.cat.sessions, 0
        for lo, hi in self.indexes.for_security(index_id, sec):
            n += max(0, bisect_right(sessions, min(hi, d1)) - bisect_left(sessions, max(lo, d0)))
        return n

    # -- output ----------------------------------------------------------------------------------------------------
    def _shape(self, req, d0, d1, picked, bench, main: BacktestResult, ref: BacktestResult, params: dict) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        sec_by_id = {s.id: s for s, _ in picked}

        def stats(r: BacktestResult) -> dict:
            m = r.metrics
            dd = m.max_drawdown
            return {
                "end_value": round(r.final_equity, 2), "total_return": _f(m.total_return), "cagr": _f(m.cagr),
                "years": round(m.years, 4), "volatility": _f(m.volatility), "sharpe": _f(m.sharpe),
                "max_drawdown": {"depth": _f(dd.depth), "peak_date": iso(dd.peak_date), "trough_date": iso(dd.trough_date),
                                 "recovery_date": iso(dd.recovery_date), "sessions_to_trough": dd.sessions_peak_to_trough,
                                 "sessions_to_recovery": dd.sessions_trough_to_recovery},
            }

        def event(e, label_of) -> dict:
            sec = label_of.get(e.security_id)
            d = {"kind": e.kind, "date": iso(e.date), "id": e.security_id, "symbol": sec.symbol if sec else None,
                 "name": sec.name if sec else None}
            for k, v in e.data.items():
                d[k] = iso(v) if isinstance(v, date) else (round(v, 4) if isinstance(v, float) else v)
            return d

        holdings = []
        for h in main.holdings:
            sec = sec_by_id[h.security_id]
            holdings.append({
                "id": h.security_id, "symbol": h.symbol, "name": h.name, "weight": round(h.weight * 100, 4),
                "end_value": round(h.end_value, 2), "pnl": round(h.pnl, 2), "return": _f(h.ret),
                "contribution_pp": round(h.contribution * 100, 4), "fees": round(h.fees, 2),
                "delisted": h.delisted, "last_trade": iso(sec.last_trade) if h.delisted else None,
                "delist_date": iso(sec.delist_date) if h.delisted else None,
                "first_trade": iso(sec.first_trade), "starts_later": sec.first_trade > d0,
                **({"index_sessions": self._member_sessions(req.universe, sec, d0, d1)} if req.universe else {}),
            })
        bench_sec = {bench.id: bench}
        return {
            "params": params,
            "range": {"from": iso(d0), "to": iso(d1), "sessions": len(main.dates)},
            "series": {"dates": [iso(d) for d in main.dates], "portfolio": [round(x, 2) for x in main.equity],
                       "benchmark": [round(x, 2) for x in ref.equity],
                       "drawdown": [round(x, 5) for x in main.drawdown],
                       "benchmark_drawdown": [round(x, 5) for x in ref.drawdown]},
            "stats": {"portfolio": stats(main), "benchmark": stats(ref)},
            "benchmark": {"id": bench.id, "symbol": bench.symbol, "name": bench.name},
            "holdings": holdings,
            "events": [event(e, sec_by_id) for e in main.events],
            "benchmark_events": [event(e, bench_sec) for e in ref.events],
            "costs": {"fees_paid": round(main.fees_paid, 2), "traded": round(main.traded_notional, 2),
                      "trades": len(main.fills)},
            "assumptions": assumptions(req, self.indexes.label(req.universe) if req.universe else None),
            "meta": {"data_version": self.version, "last_session": iso(self.cat.last_session)},
        }


def _f(x: float | None, nd: int = 6) -> float | None:
    return None if x is None or not math.isfinite(x) else round(x, nd)


def assumptions(req: RunRequest, index_label: str | None = None) -> list[str]:
    fill = ("Orders fill at the next session's open (the first purchase at the first session's open)."
            if req.fill == "open" else "Orders fill at the same session's close.")
    return [
        "Prices are adjusted for splits and dividends, so returns are total returns with dividends reinvested.",
        fill,
        f"Costs: {req.fee_bps:g} bps fee and {req.slippage_bps:g} bps slippage on every trade.",
        "Delisted stocks are sold at their last trading price; the cash is not reinvested until the next rebalance, if any.",
        "Missing sessions carry the last price forward and are flagged.",
        "Sharpe ratio uses a 0% risk-free rate and 252 sessions a year. Fractional shares, no leverage, no shorting.",
    ] + ([f"Limited to {index_label} members: a stock is only bought on days it is in the index (membership as it was that day, "
          "from community-maintained sources). A purchase on any other day is skipped and listed under events, sales are never "
          "blocked, and a holding that leaves the index is kept. The benchmark is not limited."] if index_label else [])


def strategies_list() -> list[dict]:
    return [c.describe() for c in REGISTRY.values()]
