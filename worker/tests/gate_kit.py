"""The correctness gate: a built-in strategy and its spec, run through the same engine on the same data, compared the way results are
published (MICH's own metrics on the NAV curve)."""
from __future__ import annotations

from datetime import date

from mich_composer.shape import AMOUNT, convert_core
from mich_composer.templates import by_builtin
from mich_worker.compiler import compile_spec

PERIODS = [("2010-2023", "2010-01-01", "2023-12-31"), ("2010-2015", "2010-01-01", "2015-12-31"), ("2016-2023", "2016-01-01", "2023-12-31"),
           ("2020", "2020-01-01", "2020-12-31"), ("2022", "2022-01-01", "2022-12-31")]
BUILTINS = ["SPY_30D_95_110_COLLAR", "PARTIAL_COVERED_CALL", "SPY_PUT_SPREAD_COLLAR"]


def builtin_class(key: str):
    from options_backtester.runner import historical_engine as he
    return {"SPY_30D_95_110_COLLAR": he.SPYCollar95_110Strategy, "PARTIAL_COVERED_CALL": he.PartialCoveredCallStrategy,
            "SPY_PUT_SPREAD_COLLAR": he.SPYPutSpreadCollarStrategy}[key]


def compare(store, key: str, start: str, end: str) -> dict:
    from options_backtester.runner import historical_engine as he
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=100_000.0, risk_free_rate=0.045)
    a = eng.run_strategy(builtin_class(key)(), start, end)
    composed = compile_spec(by_builtin(key))()
    b = eng.run_strategy(composed, start, end)
    bench = eng.run_strategy(he.SPYBuyHoldStrategy(), start, end)
    ca, cb = convert_core(a, bench, key), convert_core(b, bench, key)
    na, nb = [p["nav"] for p in a["equity_curve"]], [p["nav"] for p in b["equity_curve"]]
    sa, sb = ca["stats"]["portfolio"], cb["stats"]["portfolio"]
    return {"key": key, "from": a["start_date"], "to": a["end_date"], "sessions": len(na),
            "builtin": {"cagr": sa["cagr"], "max_dd": sa["max_drawdown"]["depth"], "end": sa["end_value"]},
            "composed": {"cagr": sb["cagr"], "max_dd": sb["max_drawdown"]["depth"], "end": sb["end_value"]},
            "max_nav_diff": max(abs(x - y) for x, y in zip(na, nb)), "identical_nav": na == nb,
            "positions_equal": [p["positions_count"] for p in a["equity_curve"]] == [p["positions_count"] for p in b["equity_curve"]],
            "early_assignments": len(composed.early_assignment_events)}
