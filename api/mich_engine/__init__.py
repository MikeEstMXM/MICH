"""MICH Sim engine: a daily backtester. Pure Python, standard library only, no knowledge of the web layer or the data files.

    from mich_engine import run_backtest, RunConfig, MarketData, SecurityData, Bar, get_strategy
"""
from . import strategies  # noqa: F401  (registers the built-in strategies)
from .metrics import Drawdown, Metrics, compute_metrics
from .model import (BacktestAborted, Bar, Event, Fill, MarketData, Order, RunConfig, SecurityData, Status)
from .result import BacktestResult, HoldingResult
from .simulate import run_backtest
from .strategy import REGISTRY, DayContext, Param, ParamError, Strategy, get_strategy, register

__all__ = [
    "BacktestAborted", "BacktestResult", "Bar", "DayContext", "Drawdown", "Event", "Fill", "HoldingResult",
    "MarketData", "Metrics", "Order", "Param", "ParamError", "REGISTRY", "RunConfig", "SecurityData", "Status",
    "Strategy", "compute_metrics", "get_strategy", "register", "run_backtest",
]
