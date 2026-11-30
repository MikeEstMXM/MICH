"""Result types returned by ``run_backtest``."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .metrics import Metrics
from .model import Event, Fill, RunConfig


@dataclass(slots=True)
class HoldingResult:
    security_id: str
    symbol: str
    name: str | None
    weight: float  # target weight the user asked for (fraction)
    shares_end: float
    end_value: float  # value of the remaining position at the last session (0 if sold or liquidated)
    bought: float  # money spent on buys, fees included
    sold: float  # money received from sells, fees deducted
    fees: float
    pnl: float  # sold + end_value - bought; the sum over holdings equals final equity - initial cash
    ret: float | None  # pnl / bought, None if never bought
    contribution: float  # pnl / initial cash (fraction of the starting capital)
    delisted: bool
    last_trade: date | None


@dataclass(slots=True)
class BacktestResult:
    strategy: str
    config: RunConfig
    dates: list[date]
    equity: list[float]
    drawdown: list[float]  # one per session, <= 0
    metrics: Metrics
    holdings: list[HoldingResult]
    events: list[Event]
    fills: list[Fill] = field(repr=False)
    fees_paid: float = 0.0
    traded_notional: float = 0.0

    @property
    def final_equity(self) -> float:
        return self.equity[-1]
