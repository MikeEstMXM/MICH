"""The correctness gate: a built-in strategy and its spec, run through the same engine on the same data, compared the way results are
published (MICH's own metrics on the NAV curve)."""
from __future__ import annotations

import contextlib
import dataclasses
from datetime import date

from mich_composer.shape import AMOUNT, convert_core
from mich_composer.templates import by_builtin
from mich_worker.compiler import compile_spec
from mich_worker.underlying import SymbolBuyHold, SymbolMixin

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


# ---- Gate B: the same collar on QQQ, through the composer and through citronix's own collar ---------------------------------------
# citronix's `strategies/collar.py` (the one that takes a symbol) only writes orders with made-up OCC ids and `round(spot * 0.95, 1)` strikes: it is
# not a strategy the backtest engine can run. The collar citronix does run is `SPYCollar95_110Strategy`; its `on_step` (strike choice, fills, fees,
# cash, dividends by name) is used here untouched, with only the three places that say "SPY" pointed at the symbol:
#   shares and early assignment: SymbolMixin (the same mixin the composer's strategies use),
#   expiry settlement: the built-in's `_settle_expirations` with the symbol for "SPY",
#   dividends (read inline in `on_step` as get_dividend("SPY", day)): the name "SPY" holds the symbol's table for the length of the run.
# What it proves: the composer's compiled collar equals citronix's collar logic on that symbol's data; it does not (and cannot) prove the data.
def reference_collar(symbol: str):
    def settle(self, session_date, spot):
        from options_backtester.ledger.lifecycle import OptionLifecycleManager, SettlementMode
        from options_backtester.ledger.portfolio import OptionPosition
        conv = {o: OptionPosition(option_id=o, symbol=o, strike=p.strike, expiration=p.expiration_date, option_type=p.option_type, quantity=p.quantity,
                                  average_open_price=getattr(p, "entry_price", 0.0)) for o, p in self.positions.items()}
        _, delta, _ = OptionLifecycleManager(settlement_mode=SettlementMode.CASH_PAYOFF).process_expirations(conv, session_date, {symbol: spot})
        self.cash += delta
        self.positions.clear()
    from options_backtester.runner import historical_engine as he
    return type(f"Reference{symbol}Collar", (SymbolMixin, he.SPYCollar95_110Strategy), {"SYMBOL": symbol, "_settle_expirations": settle})


@contextlib.contextmanager
def spy_name_holds(symbol: str):
    from options_backtester.instruments.master import InstrumentMaster
    if symbol == "SPY":
        yield
        return
    old = InstrumentMaster.get_instrument("SPY")
    InstrumentMaster._registry["SPY"] = dataclasses.replace(old, dividend_schedule=dict(InstrumentMaster.get_instrument(symbol).dividend_schedule))
    try:
        yield
    finally:
        InstrumentMaster._registry["SPY"] = old


def compare_collar(store, symbol: str, start: str, end: str) -> dict:
    """The collar 95/110 template for `symbol` (composer) against citronix's collar logic on `symbol`, on the same store. Same keys as `compare`."""
    from options_backtester.runner import historical_engine as he
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=100_000.0, risk_free_rate=0.045)
    composed = compile_spec({**by_builtin("SPY_30D_95_110_COLLAR"), "underlying": symbol})()
    a = eng.run_strategy(composed, start, end)
    ref = reference_collar(symbol)()
    with spy_name_holds(symbol):
        b = eng.run_strategy(ref, start, end)
    bench = eng.run_strategy(SymbolBuyHold(symbol), start, end)
    ca, cb = convert_core(a, bench, f"{symbol} composed"), convert_core(b, bench, f"{symbol} citronix")
    na, nb = [p["nav"] for p in a["equity_curve"]], [p["nav"] for p in b["equity_curve"]]
    sa, sb = ca["stats"]["portfolio"], cb["stats"]["portfolio"]
    return {"symbol": symbol, "from": a["start_date"], "to": a["end_date"], "sessions": len(na),
            "composed": {"cagr": sa["cagr"], "max_dd": sa["max_drawdown"]["depth"], "end": sa["end_value"]},
            "citronix": {"cagr": sb["cagr"], "max_dd": sb["max_drawdown"]["depth"], "end": sb["end_value"]},
            "benchmark": {"cagr": ca["stats"]["benchmark"]["cagr"], "end": ca["stats"]["benchmark"]["end_value"]},
            "max_nav_diff": max(abs(x - y) for x, y in zip(na, nb)), "identical_nav": na == nb,
            "positions_equal": [p["positions_count"] for p in a["equity_curve"]] == [p["positions_count"] for p in b["equity_curve"]],
            "traded": any(p["positions_count"] for p in a["equity_curve"]),
            "early_assignments": (len(composed.early_assignment_events), len(ref.early_assignment_events))}
