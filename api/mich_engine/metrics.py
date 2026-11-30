"""Performance metrics from a daily equity curve. Pure functions, standard library only.

Conventions (also printed under the results in the app):
* Daily returns are close-to-close changes of the equity curve; 252 sessions per year.
* Volatility = sample standard deviation of daily returns x sqrt(252).
* Sharpe = mean daily return / standard deviation x sqrt(252). The risk-free rate is 0%.
* CAGR uses calendar years between the first and last session (365.25 days) and is None for runs under one year
  (``years`` is returned too).
* Volatility and Sharpe use the daily returns of [starting capital, equity of session 1, 2, ...], so they cover the same
  span as total return.
* Drawdown is measured against the highest value reached so far, counting the starting capital as the first peak.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from datetime import date

TRADING_DAYS = 252


@dataclass(slots=True)
class Drawdown:
    depth: float  # <= 0, e.g. -0.436
    peak_date: date
    trough_date: date
    recovery_date: date | None  # first session back at the old peak, None if never
    sessions_peak_to_trough: int
    sessions_trough_to_recovery: int | None


@dataclass(slots=True)
class Metrics:
    total_return: float
    cagr: float | None
    years: float
    volatility: float | None
    sharpe: float | None
    max_drawdown: Drawdown

    def to_dict(self) -> dict:
        return asdict(self)


def daily_returns(equity: list[float]) -> list[float]:
    return [b / a - 1.0 for a, b in zip(equity, equity[1:]) if a > 0]


def drawdown_series(equity: list[float], initial: float) -> list[float]:
    peak = initial
    out = []
    for e in equity:
        if e > peak:
            peak = e
        out.append(e / peak - 1.0 if peak > 0 else 0.0)
    return out


def max_drawdown(dates: list[date], equity: list[float], initial: float) -> Drawdown:
    peak, peak_i = initial, 0  # the starting capital counts as a peak "at" the first session
    worst, worst_peak, worst_peak_i, worst_i = 0.0, initial, 0, 0
    for i, e in enumerate(equity):
        if e > peak:
            peak, peak_i = e, i
        dd = e / peak - 1.0 if peak > 0 else 0.0
        if dd < worst:
            worst, worst_peak, worst_peak_i, worst_i = dd, peak, peak_i, i
    recovery_i = None
    if worst < 0:
        for j in range(worst_i + 1, len(equity)):
            if equity[j] >= worst_peak:
                recovery_i = j
                break
    return Drawdown(
        depth=worst,
        peak_date=dates[worst_peak_i],
        trough_date=dates[worst_i],
        recovery_date=dates[recovery_i] if recovery_i is not None else None,
        sessions_peak_to_trough=worst_i - worst_peak_i,
        sessions_trough_to_recovery=(recovery_i - worst_i) if recovery_i is not None else None,
    )


def compute_metrics(dates: list[date], equity: list[float], initial: float) -> Metrics:
    total = equity[-1] / initial - 1.0
    years = (dates[-1] - dates[0]).days / 365.25
    cagr = None
    if years >= 1 and equity[-1] > 0:  # annualising a shorter run only produces silly numbers
        try:
            cagr = (equity[-1] / initial) ** (1.0 / years) - 1.0
        except OverflowError:
            cagr = None
    rets = daily_returns([initial] + equity)  # from the starting capital, so the first session's move is counted
    vol = sharpe = None
    if len(rets) >= 2:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        sd = math.sqrt(var)
        vol = sd * math.sqrt(TRADING_DAYS)
        if sd > 1e-12:
            sharpe = mean / sd * math.sqrt(TRADING_DAYS)
    return Metrics(total, cagr, years, vol, sharpe, max_drawdown(dates, equity, initial))
