"""The Strategy interface: parameters, the registry, and a strategy written from scratch."""
import time
from datetime import date

import pytest

from mich_engine import (BacktestAborted, Order, Param, ParamError, RunConfig, Strategy, get_strategy, register,
                         run_backtest)
from mich_engine.strategy import REGISTRY, RESERVED_PARAM_NAMES
from .helpers import market, security, weekdays


def test_builtin_strategies_describe_themselves():
    d = {k: c.describe() for k, c in REGISTRY.items()}
    assert d["hold"]["params"] == []
    freq = d["rebal"]["params"][0]
    assert freq["name"] == "freq" and [c["value"] for c in freq["choices"]] == ["M", "Q"] and freq["default"] == "M"


def test_parameter_validation():
    rebal = get_strategy("rebal")
    assert rebal.build({"A": 1}, {}).freq == "M"  # default
    assert rebal.build({"A": 1}, {"freq": "Q"}).freq == "Q"
    for bad in ({"freq": "W"}, {"nope": "1"}):
        with pytest.raises(ParamError):
            rebal.build({"A": 1}, bad)
    with pytest.raises(ParamError):
        get_strategy("nope")
    assert Param.int("n", "N", 5, 1, 10).parse("7") == 7
    for raw in ("0", "11", "x", "nan", "1.5"):
        with pytest.raises(ParamError):
            Param.int("n", "N", 5, 1, 10).parse(raw)
    with pytest.raises(ParamError):
        Param.float("f", "F", 1.0, 0.0, 2.0).parse("inf")


def test_registry_rejects_clashes():
    with pytest.raises(ValueError):
        register(type("Dup", (Strategy,), {"key": "hold", "label": "x"}))
    with pytest.raises(ValueError):
        register(type("Bad", (Strategy,), {"key": "bad", "label": "x", "params": (Param.int("fee", "Fee", 1, 0, 9),)}))
    assert "bad" not in REGISTRY and "fee" in RESERVED_PARAM_NAMES


def test_a_new_strategy_in_a_few_lines_and_no_lookahead():
    """Momentum-ish: hold A while its close is above its n-day average. Also proves the context cannot see the future."""
    seen = []

    @register
    class AboveAverage(Strategy):
        key, label = "test_above_avg", "Above average"
        params = (Param.int("n", "Days", 3, 2, 50),)

        def on_day(self, ctx):
            h = ctx.history("A", self.n)
            seen.append((ctx.index, len(ctx.history("A", 1000))))
            if len(h) < self.n or None in h:
                return []
            return [Order.target_weight("A", 1.0 if h[-1] > sum(h) / len(h) else 0.0)]

    try:
        s = weekdays(date(2024, 3, 4), 8)
        a = security("A", s, [10, 11, 12, 13, 12, 11, 10, 9])
        strat = get_strategy("test_above_avg").build({"A": 1.0}, {"n": "3"})
        r = run_backtest(market(s, a), strat, RunConfig(1_000, "close", 0, 0))
        assert all(n == i + 1 for i, n in seen)  # history at session i has exactly i+1 closes
        # Rising 10,11,12: 12 > avg 11 -> buy at the close of session 2 (12). Session 4 (12 vs avg 12.33) -> sell at 12.
        assert [(f.date, round(f.price, 6), f.shares > 0) for f in r.fills] == [(s[2], 12.0, True), (s[4], 12.0, False)]
        assert r.equity[-1] == pytest.approx(1_000)
    finally:
        REGISTRY.pop("test_above_avg")


def test_deadline_aborts_the_run():
    s = weekdays(date(2024, 3, 4), 200)
    a = security("A", s, [100.0] * 200)
    with pytest.raises(BacktestAborted):
        run_backtest(market(s, a), get_strategy("hold").build({"A": 1.0}, {}), deadline=time.monotonic() - 1)


def test_engine_has_no_web_or_data_imports():
    import mich_engine, pathlib, re
    banned = re.compile(r"^\s*(import|from)\s+(fastapi|duckdb|starlette|uvicorn|mich_api|pandas|numpy)\b", re.M)
    for p in pathlib.Path(mich_engine.__file__).parent.rglob("*.py"):
        assert not banned.search(p.read_text()), p
