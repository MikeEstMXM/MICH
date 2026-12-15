"""The real runner process and the real worker service, on the real options data (skipped without it)."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from mich_composer.templates import by_builtin
from mich_worker.runner import RunnerHandle

from .conftest import fixtures_dir, needs_data

pytestmark = needs_data
HERE = Path(__file__).resolve().parent.parent


def env():
    return {"CITRONIX_HISTORICAL_DATA_DIR": str(fixtures_dir() / "options_data" / "SPY")}


@pytest.fixture(scope="module")
def runner():
    r = RunnerHandle(env())
    r.start()
    assert r.error is None and r.info["sessions"] > 3000, r.error
    yield r
    r.stop()


def test_a_job_runs_in_the_child_and_comes_back_in_the_result_shape(runner):
    out = runner.run(by_builtin("SPY_30D_95_110_COLLAR"), "2020-01-01", "2020-12-31", 120)
    assert out["ok"], out
    core = out["core"]
    assert list(core) == ["amount", "range", "series", "stats"] and core["amount"] == 10_000
    assert core["range"] == {"from": "2020-01-02", "to": "2020-12-31", "sessions": 250}
    s = core["stats"]["portfolio"]
    assert s["cagr_under_year"] is True and s["max_drawdown"]["depth"] < -0.1          # 2020: the crash, hedged by a collar, still a big drawdown
    assert core["series"]["portfolio"][0] == pytest.approx(10_000, rel=0.01) and len(core["series"]["dates"]) == 250
    assert core["stats"]["benchmark"]["end_value"] != s["end_value"]
    assert 0 < out["seconds"] < 60


RESULTS = Path(os.environ.get("MICH_OPTIONS_DIR_RESULTS", "~/data/mich/options-results")).expanduser()


@pytest.mark.skipif(not (RESULTS / "manifest.json").is_file(), reason="the host's pre-run results (run_options.py) are not here")
@pytest.mark.parametrize("key", ["SPY_30D_95_110_COLLAR", "BULL_PUT_SPREAD"])
def test_a_builtin_over_a_standard_period_is_exactly_what_the_pre_run_script_published(runner, key):
    """The window-matched numbers are the same strategy run the same way: over 2020 the worker's built-in run equals the script's file, series and stats."""
    out = runner.run({"builtin": key}, "2020-01-01", "2020-12-31", 200)
    assert out["ok"], out
    published = json.loads((RESULTS / f"{key}__2020.json").read_text())
    core = {k: published[k] for k in ("amount", "range", "series", "stats")}
    assert out["core"] == core


def test_a_bad_spec_is_an_error_not_a_crash(runner):
    out = runner.run({"version": 2, "core": {"pct": 500}}, "2020-01-01", "2020-12-31", 60)
    assert not out["ok"] and "pct" in out["error"] and runner.alive()


def test_a_timeout_kills_the_child_and_the_next_job_starts_a_new_one(runner):
    pid = runner.proc.pid
    out = runner.run(by_builtin("SPY_30D_95_110_COLLAR"), "2010-01-01", "2023-12-31", 1.0)
    assert not out["ok"] and out.get("timeout") and "timed out" in out["error"]
    assert not runner.alive()
    again = runner.run(by_builtin("PARTIAL_COVERED_CALL"), "2022-01-01", "2022-12-31", 120)
    assert again["ok"] and runner.proc.pid != pid


def pin() -> str:
    """The citronix commit this tree runs: the pin file (a checkout) or the COMMIT file next to the vendored code (the image)."""
    f = HERE / "CITRONIX_COMMIT"
    return (f if f.is_file() else HERE / "citronix" / "COMMIT").read_text().strip()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_service_end_to_end_with_a_cache(tmp_path):
    port = free_port()
    e = {**os.environ, **env(), "MICH_WORKER_PORT": str(port), "MICH_WORKER_HOST": "127.0.0.1", "MICH_WORKER_CACHE": str(tmp_path),
         "MICH_WORKER_JOB_TIMEOUT_S": "120", "PYTHONPATH": os.pathsep.join([str(HERE), str(HERE / "vendor" / "citronix"), str(HERE.parent / "api"), os.environ.get("PYTHONPATH", "")]),   # the image's own layout (/app, /app/citronix) is in its PYTHONPATH
         "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.Popen([sys.executable, "-m", "mich_worker", "serve"], env=e, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    base = f"http://127.0.0.1:{port}"

    def call(method, path, body=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    try:
        end = time.time() + 120
        while time.time() < end:
            try:
                st, h = call("GET", "/healthz")
                if h["status"] == "ok":
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise AssertionError("worker did not come up")
        assert h["citronix"] == pin() and h["runner"]["sessions"] > 3000
        spec = by_builtin("PARTIAL_COVERED_CALL")
        st, out = call("POST", "/jobs", {"spec": spec, "from": "2022-01-01", "to": "2022-12-31"})
        assert st == 202
        jid = out["job"]["id"]
        end = time.time() + 120
        while time.time() < end:
            _, got = call("GET", f"/jobs/{jid}?result=1")
            if got["job"]["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert got["job"]["status"] == "done", got["job"]
        assert got["result"]["range"]["from"] == "2022-01-03" and got["job"]["summary"]["cagr"] == got["result"]["stats"]["portfolio"]["cagr"]
        first_run = got["job"]["run_s"]
        st, again = call("POST", "/jobs", {"spec": spec, "from": "2022-01-01", "to": "2022-12-31"})
        assert st == 200 and again["job"]["cached"] is True
        st, res = call("GET", f"/results/{out['job']['spec_hash']}?from=2022-01-01&to=2022-12-31")
        assert st == 200 and res["result"]["stats"] == got["result"]["stats"] and res["run_seconds"] > 0
        assert first_run is not None
    finally:
        os.killpg(p.pid, signal.SIGTERM)   # the process group this test started, nothing else
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
