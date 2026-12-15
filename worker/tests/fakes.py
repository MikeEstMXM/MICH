from __future__ import annotations

import threading
import time

from mich_composer.templates import by_builtin


def core(cagr=0.09, dd=-0.2, frm="2012-01-03", to="2012-12-31"):
    port = {"end_value": 10_900.0, "cagr": cagr, "max_drawdown": {"depth": dd}}
    return {"amount": 10_000, "range": {"from": frm, "to": to, "sessions": 3},
            "series": {"dates": [frm, "2012-06-01", to], "portfolio": [10_000.0, 10_400.0, 10_900.0], "benchmark": [10_000.0, 10_300.0, 10_700.0],
                       "drawdown": [0.0, 0.0, 0.0], "benchmark_drawdown": [0.0, 0.0, 0.0]},
            "stats": {"portfolio": port, "benchmark": {**port, "cagr": 0.07}}}


class FakeRunner:
    """Stands in for RunnerHandle.run: records calls, can block, fail or time out."""

    def __init__(self, seconds=0.0):
        self.calls, self.seconds, self.gate, self.fail = [], seconds, None, None
        self.lock = threading.Lock()

    def __call__(self, spec, d_from, d_to, timeout):
        with self.lock:
            self.calls.append((spec.get("name") or spec["builtin"], d_from, d_to))   # a built-in's "spec" is {"builtin": key}
        if self.gate is not None:
            self.gate.wait(10)
        time.sleep(self.seconds)
        if self.fail:
            return {"ok": False, "error": self.fail, "seconds": 0.5}
        return {"ok": True, "core": core(frm=d_from, to=d_to), "seconds": self.seconds + 0.01}


def spec(name="x", pct=95):
    s = dict(by_builtin("SPY_30D_95_110_COLLAR"))
    s["legs"] = [dict(s["legs"][0], strike={"pct_of_spot": pct, "snap": "down"}), s["legs"][1]]
    return {**s, "name": name}


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False
