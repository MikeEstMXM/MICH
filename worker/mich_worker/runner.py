"""The process that actually runs backtests.

It is a separate, long-lived child process of the worker: it builds citronix's data store once (about 6 s), then runs jobs one at a
time on request. The worker's parent talks to it over a pipe and kills it when a job exceeds its timeout (a Python thread cannot be
interrupted, a process can), then starts a fresh one. The parent never imports citronix.

`run_core` is the whole job: spec + dates -> the strategy run and the benchmark run (buy and hold of the spec's own symbol) through citronix's
own engine (the settings of `scripts/run_options.py`: 100,000 start, 4.5% cash rate), converted by MICH's own `mich_composer.shape` into the
result shape. One data store per symbol (`symbols.build_stores`); the spec's `underlying` picks the store.
"""
from __future__ import annotations

import time
from typing import Any

ENGINE = {"initial_capital": 100_000.0, "risk_free_rate": 0.045}   # what citronix's CLI and scripts/run_options.py pass


def build_stores() -> tuple[dict, dict]:
    from mich_worker.symbols import build_stores as build
    return build()


class Core:
    """Runs jobs against the data stores, one per symbol. Keeps the benchmark run of each (symbol, period): it does not depend on the spec."""

    def __init__(self, stores, problems: dict | None = None) -> None:
        self.stores = stores
        self.problems = problems or {}   # {symbol: why its data is not served}
        self._bench: dict[tuple[str, str, str], dict] = {}

    def _engine(self, symbol: str):
        from options_backtester.runner import historical_engine as he
        return he.HistoricalBacktestEngine(data_store=self.stores[symbol], **ENGINE)

    def info(self) -> dict:
        from mich_worker.symbols import describe
        syms = describe(self.stores)
        spy = self.stores["SPY"]   # the top-level keys are SPY's, as before there were symbols
        return {"first": spy.start_date.isoformat(), "last": spy.end_date.isoformat(), "sessions": spy.total_sessions, "symbols": syms, "problems": self.problems}

    def run_builtin(self, key: str, d_from: str, d_to: str) -> dict:
        """One of the ten built-in strategies (citronix's class, default parameters) and SPY buy and hold over the window, exactly as `scripts/run_options.py`
        runs them over the standard periods: one engine for both, citronix's own benchmark class."""
        from mich_composer.builtins import BENCHMARK_CLASS, CLASS_OF
        from mich_composer.shape import convert_core
        from options_backtester.runner import historical_engine as he
        from options_backtester.strategies import citron_hmm_regime as hmm
        classes = {**{n: getattr(he, n) for n in dir(he) if n.endswith("Strategy")}, **{n: getattr(hmm, n) for n in dir(hmm) if n.endswith("Strategy")}}
        eng = self._engine("SPY")
        run = eng.run_strategy(classes[CLASS_OF[key]](), d_from, d_to)
        bench = eng.run_strategy(classes[BENCHMARK_CLASS](), d_from, d_to)
        return convert_core(run, bench, f"{key} {d_from}..{d_to}")

    def run_core(self, spec: dict, d_from: str, d_to: str) -> dict:
        if set(spec) == {"builtin"}:
            return self.run_builtin(spec["builtin"], d_from, d_to)
        from mich_composer.shape import convert_core
        from mich_composer.spec import validate
        from mich_worker.compiler import compile_spec
        from mich_worker.underlying import SymbolBuyHold
        sym = validate(spec)["underlying"]
        if sym not in self.stores:
            raise RuntimeError(f"there is no {sym} options data on this worker")
        cls = compile_spec(spec)
        eng = self._engine(sym)
        run = eng.run_strategy(cls(), d_from, d_to)
        key = (sym, d_from, d_to)
        if key not in self._bench:
            self._bench[key] = self._engine(sym).run_strategy(SymbolBuyHold(sym), d_from, d_to)
        bench = self._bench[key]
        return convert_core(run, bench, f"{cls.__name__} {d_from}..{d_to}")


def child_main(conn, env: dict[str, str]) -> None:   # pragma: no cover  (runs in the child process; tests drive it through RunnerHandle)
    import os
    import sys
    import traceback
    os.environ.update(env)
    sys.dont_write_bytecode = True
    try:
        core = Core(*build_stores())
        conn.send({"ready": True, **core.info()})
    except BaseException as e:  # noqa: BLE001
        conn.send({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            return
        if msg is None:
            return
        t = time.time()
        try:
            out = core.run_core(msg["spec"], msg["from"], msg["to"])
            conn.send({"ok": True, "core": out, "seconds": round(time.time() - t, 2)})
        except BaseException as e:  # noqa: BLE001
            traceback.print_exc()
            conn.send({"ok": False, "error": f"{type(e).__name__}: {e}"[:500], "seconds": round(time.time() - t, 2)})


class RunnerHandle:
    """The parent's view of the child: start it, send a job, wait with a timeout, replace it when it dies or is killed."""

    def __init__(self, env: dict[str, str], start_timeout: float = 300.0) -> None:
        import multiprocessing
        self._ctx = multiprocessing.get_context("spawn")
        self.env, self.start_timeout = env, start_timeout
        self.proc = None
        self.conn = None
        self.info: dict[str, Any] = {}
        self.symbols: dict[str, dict] = {}   # {symbol: {first, last, sessions}} as last reported; kept while the child restarts, so a run is not refused in between
        self.error: str | None = None

    def bounds(self) -> dict[str, tuple[str, str]]:
        """{symbol: (first, last)} the child reported (empty until its first start)."""
        return {s: (v["first"], v["last"]) for s, v in self.symbols.items()}

    def alive(self) -> bool:
        proc = self.proc   # another thread may be replacing it
        return proc is not None and proc.is_alive()

    def start(self) -> None:
        self.stop()
        parent, child = self._ctx.Pipe()
        self.proc = self._ctx.Process(target=child_main, args=(child, self.env), daemon=True)
        self.proc.start()
        child.close()
        self.conn = parent
        self.info, self.error = {}, None
        if not parent.poll(self.start_timeout):
            self.error = "the runner did not start in time"
            self.stop()
            return
        try:
            msg = parent.recv()
        except (EOFError, OSError):
            self.error = "the runner exited while starting"
            self.stop()
            return
        if msg.get("ready"):
            self.info = {k: v for k, v in msg.items() if k != "ready"}
            self.symbols = self.info.get("symbols", self.symbols)
        else:
            self.error = msg.get("error", "the runner failed to start")
            self.stop()

    def stop(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
        if self.proc is not None and self.proc.is_alive():
            self.proc.kill()   # only the child this handle started, by its own process object
            self.proc.join(5)
        self.proc, self.conn = None, None

    def run(self, spec: dict, d_from: str, d_to: str, timeout: float) -> dict:
        """-> {ok, core|error, seconds}. A timeout kills the child (and the next job starts a new one)."""
        if not self.alive():
            self.start()
        if not self.alive() or self.conn is None:
            return {"ok": False, "error": self.error or "the runner is not available", "seconds": 0.0}
        try:
            self.conn.send({"spec": spec, "from": d_from, "to": d_to})
            if not self.conn.poll(timeout):
                self.stop()
                return {"ok": False, "error": f"timed out after {int(timeout)} s", "seconds": float(timeout), "timeout": True}
            return self.conn.recv()
        except (EOFError, OSError, BrokenPipeError):
            self.stop()
            return {"ok": False, "error": "the runner stopped unexpectedly", "seconds": 0.0}
