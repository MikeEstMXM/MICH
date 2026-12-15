"""The shape of an options result (what /api/options/result serves), shared by the host pre-run script and the composer worker.

A citronix run (daily NAV from a 100,000 start) becomes a MICH-shaped result: dates, portfolio and benchmark in dollars starting at
`AMOUNT`, drawdowns, and stats computed by MICH's own `mich_engine.metrics` (not citronix's). Pure: no citronix import.
"""
from __future__ import annotations

import math
from datetime import date

from mich_engine.metrics import Metrics, compute_metrics, drawdown_series

SCHEMA = 1
AMOUNT = 10_000  # every series starts here, like MICH's default "amount"
BENCHMARK = {"key": "SPY_BUY_HOLD", "label": "SPY buy and hold"}
SHORT_YEAR_MIN = 0.95  # a calendar-year period (2020, 2022 are ~0.997 y) still gets a CAGR; MICH itself blanks anything under 1 y


def _f(x: float | None, nd: int = 6) -> float | None:
    return None if x is None else round(x, nd)


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def stats_dict(m: Metrics, end_value: float) -> dict:
    """The keys, rounding and meaning of `stats` in /api/backtest (mich_api/service.py), plus `cagr_under_year`."""
    dd = m.max_drawdown
    cagr, short = m.cagr, False
    if cagr is None and m.years >= SHORT_YEAR_MIN and end_value > 0:
        # MICH's own rule blanks CAGR under one year. A calendar-year period is ~0.997 y: annualise it the same way
        # (end / start) ** (1 / years) - 1 and say so, so the page shows the number instead of a dash.
        cagr, short = (end_value / AMOUNT) ** (1.0 / m.years) - 1.0, True
    return {
        "end_value": round(end_value, 2), "total_return": _f(m.total_return), "cagr": _f(cagr), "cagr_under_year": short,
        "years": round(m.years, 4), "volatility": _f(m.volatility), "sharpe": _f(m.sharpe),
        "max_drawdown": {"depth": _f(dd.depth), "peak_date": _iso(dd.peak_date), "trough_date": _iso(dd.trough_date),
                         "recovery_date": _iso(dd.recovery_date), "sessions_to_trough": dd.sessions_peak_to_trough,
                         "sessions_to_recovery": dd.sessions_trough_to_recovery},
    }


def _curve(run: dict) -> tuple[list[date], list[float]]:
    """Dates and NAV scaled so the run starts at AMOUNT (citronix starts at 100,000)."""
    scale = AMOUNT / run["initial_capital"]
    pts = run["equity_curve"]
    return [date.fromisoformat(p["date"]) for p in pts], [p["nav"] * scale for p in pts]


def convert_core(run: dict, bench_run: dict, ident: str = "run") -> dict:
    """The part of a result that depends only on the runs: amount, range, series, stats. `ident` names the run in error messages."""
    dates, eq = _curve(run)
    bdates, beq = _curve(bench_run)
    if dates != bdates:
        raise ValueError(f"{ident}: the strategy and the benchmark do not cover the same sessions")
    if len(dates) < 2:
        raise ValueError(f"{ident}: fewer than two sessions")
    if any(not (0 < v < math.inf) for v in eq) or any(not (0 < v < math.inf) for v in beq):
        raise ValueError(f"{ident}: a non-positive or non-finite NAV")
    m, bm = compute_metrics(dates, eq, AMOUNT), compute_metrics(dates, beq, AMOUNT)
    return {
        "amount": AMOUNT,
        "range": {"from": _iso(dates[0]), "to": _iso(dates[-1]), "sessions": len(dates)},
        "series": {
            "dates": [d.isoformat() for d in dates],
            "portfolio": [round(x, 2) for x in eq],
            "benchmark": [round(x, 2) for x in beq],
            "drawdown": [round(x, 5) for x in drawdown_series(eq, AMOUNT)],
            "benchmark_drawdown": [round(x, 5) for x in drawdown_series(beq, AMOUNT)],
        },
        "stats": {"portfolio": stats_dict(m, eq[-1]), "benchmark": stats_dict(bm, beq[-1])},
    }


def benchmark_of(underlying: str = "SPY") -> dict:
    """The benchmark is always buy and hold of the strategy's own symbol."""
    return dict(BENCHMARK) if underlying == "SPY" else {"key": f"{underlying}_BUY_HOLD", "label": f"{underlying} buy and hold"}


def wrap(strategy: dict, period: dict, core: dict, underlying: str = "SPY") -> dict:
    """A full result: the header (schema, strategy, benchmark, period) in front of `core`. Key order is part of the file format."""
    return {
        "schema": SCHEMA,
        "strategy": {k: strategy[k] for k in ("key", "label", "description", "params")},
        "benchmark": benchmark_of(underlying),
        "period": {k: period[k] for k in ("id", "label")},
        **core,
    }


def convert(strategy: dict, period: dict, run: dict, bench_run: dict) -> dict:
    """One citronix run (+ the benchmark run of the same period) -> a MICH-shaped result.

    `strategy` is the manifest entry (key, label, description, params), `period` the manifest period entry.
    """
    return wrap(strategy, period, convert_core(run, bench_run, f"{strategy['key']} {period['id']}"))
