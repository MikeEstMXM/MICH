"""A REAL worker server (mich_worker's queue, cache and HTTP) whose runner is a fake returning a synthetic result: no citronix or data needed.

Shared by the composer API tests and the shared-examples kit. The Docker test image for the API has no worker/, so `AVAILABLE` is False there."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

WORKER = Path(__file__).resolve().parents[2] / "worker"
AVAILABLE = (WORKER / "mich_worker").is_dir()
if AVAILABLE:
    sys.path.insert(0, str(WORKER))
    from mich_worker.cache import Cache
    from mich_worker.jobs import Jobs
    from mich_worker.server import make_server


def core(frm, to, drift=0.0003, days_of=None):
    """A real conversion (MICH's own metrics) of a synthetic NAV, 260 sessions from `frm` (or the days `days_of(frm, to)` gives), so the stats have every key a result has."""
    from datetime import date
    from mich_composer.shape import convert_core
    from .options_kit import fake_run, sessions
    days = days_of(frm, to) if days_of else sessions(date.fromisoformat(frm), 260)
    return convert_core(fake_run("X", days, drift), fake_run("SPY_BUY_HOLD", days, 0.0004), "fake")


class FakeRunner:
    def __init__(self):
        self.calls, self.gate, self.fail, self.lock = [], None, None, threading.Lock()
        self.days_of = None   # (from, to) -> the dates of the synthetic NAV; None = 260 weekdays from `from`

    def __call__(self, spec, d_from, d_to, timeout):
        with self.lock:
            self.calls.append((spec.get("name") or spec["builtin"], d_from, d_to))   # a built-in's "spec" is {"builtin": key}
        if self.gate is not None:
            self.gate.wait(15)
        if self.fail:
            return {"ok": False, "error": self.fail, "seconds": 0.2}
        return {"ok": True, "core": core(d_from, d_to, 0.0002 + 0.0001 * len(spec.get("legs", [])), self.days_of), "seconds": 0.01}


class Worker:
    """`symbols` is what the runner would report in /healthz: {symbol: {first, last, sessions}}. Without it only SPY's fixed window exists."""

    def __init__(self, tmp_path, symbols=None):
        self.runner = FakeRunner()
        self.symbols = symbols
        self.health_extra: dict = {}   # what /healthz says besides the symbols (a test changes it to look like a new worker version)
        self.cache_dir = tmp_path / "wcache"
        self.cache = Cache(self.cache_dir, "c" * 40, "t1")
        bounds = (lambda: {s: (v["first"], v["last"]) for s, v in symbols.items()}) if symbols else None
        self.jobs = Jobs(self.cache, self.runner, timeout_s=5, max_queue=30, bounds=bounds)
        self.jobs.start()
        self.srv = make_server("127.0.0.1", 0, self.jobs, lambda: {"status": "ok", **self.health_extra, **({"runner": {"symbols": symbols}} if symbols else {})})
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.jobs.close()
