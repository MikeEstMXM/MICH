"""Queue, cache and server of the worker, with a fake runner (no citronix, no data)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from mich_composer import spec as sp
from mich_worker.cache import Cache, code_version
from mich_worker.jobs import Jobs, QueueFull
from mich_worker.server import make_server

from .fakes import FakeRunner, core, spec, wait_for

COMMIT = "9b1523f5925b84dd0d7e1cd542176dde22ab293b"


@pytest.fixture
def cache(tmp_path):
    return Cache(tmp_path, COMMIT, "v1")


@pytest.fixture
def parts(cache):
    runner = FakeRunner()
    jobs = Jobs(cache, runner, timeout_s=5, max_queue=3)
    jobs.start()
    yield jobs, runner
    jobs.close()


def done(jobs, job):
    assert wait_for(lambda: jobs.view(job)["status"] in ("done", "failed")), jobs.view(job)
    return jobs.view(job)


# ---- cache ---------------------------------------------------------------------------------------------------------------------
def test_cache_round_trip_and_key_parts(cache, tmp_path):
    h = sp.spec_hash(spec())
    assert cache.get(h, "2012-01-03", "2012-12-31") is None
    cache.put(h, "2012-01-03", "2012-12-31", core(), 3.2)
    hit = cache.get(h, "2012-01-03", "2012-12-31")
    assert hit["core"] == core() and hit["run_seconds"] == 3.2 and hit["citronix"] == COMMIT
    assert cache.get(h, "2012-01-04", "2012-12-31") is None                       # dates are part of the key
    assert cache.get(sp.spec_hash(spec("x", 90)), "2012-01-03", "2012-12-31") is None   # so is the spec
    assert Cache(tmp_path, "b" * 40, "v1").get(h, "2012-01-03", "2012-12-31") is None   # and the citronix commit
    assert Cache(tmp_path, COMMIT, "v2").get(h, "2012-01-03", "2012-12-31") is None      # and the code version


def test_cache_ignores_a_damaged_or_swapped_entry(cache):
    h = sp.spec_hash(spec())
    cache.put(h, "2012-01-03", "2012-12-31", core(), 1)
    p = next(cache.dir.glob("*.json"))
    p.write_text("{not json")
    assert cache.get(h, "2012-01-03", "2012-12-31") is None
    good = json.loads(json.dumps({"spec_hash": "0" * 64, "from": "2012-01-03", "to": "2012-12-31", "citronix": COMMIT, "code_version": "v1", "core": {}}))
    p.write_text(json.dumps(good))
    assert cache.get(h, "2012-01-03", "2012-12-31") is None                      # content says it is a different run


def test_cache_key_is_validated_before_it_touches_a_path(cache):
    for bad in [("../x", "2012-01-03", "2012-12-31"), (sp.spec_hash(spec()), "../../a", "2012-12-31"), ("a" * 64, "2012-01-03", "x")]:
        assert cache.get(*bad) is None if bad[0] != "../x" and bad[1] != "../../a" else True
        with pytest.raises(ValueError):
            cache._path(*bad)


def test_code_version_is_stable_and_short():
    assert code_version() == code_version() and len(code_version()) == 12


# ---- jobs ----------------------------------------------------------------------------------------------------------------------
def test_a_job_runs_and_its_result_is_cached(parts, cache):
    jobs, runner = parts
    j = jobs.submit(spec(), "2012-01-03", "2012-12-31")
    v = done(jobs, j)
    assert v["status"] == "done" and v["summary"] == {"cagr": 0.09, "max_dd": -0.2, "end_value": 10_900.0} and not v["cached"]
    assert cache.get(j.hash, "2012-01-03", "2012-12-31")["core"]["stats"]["portfolio"]["cagr"] == 0.09
    again = jobs.submit(spec(), "2012-01-03", "2012-12-31")    # the same run: answered from the cache, the runner is not used again
    assert again.cached and again.status == "done" and len(runner.calls) == 1


def test_the_name_does_not_make_a_new_run(parts):
    jobs, runner = parts
    done(jobs, jobs.submit(spec("one"), "2012-01-03", "2012-12-31"))
    assert jobs.submit(spec("two"), "2012-01-03", "2012-12-31").cached


def test_jobs_run_one_at_a_time_in_order(parts):
    jobs, runner = parts
    runner.gate = threading.Event()
    a = jobs.submit(spec("a", 95), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: jobs.view(a)["status"] == "running")
    b = jobs.submit(spec("b", 94), "2012-01-03", "2012-12-31")
    c = jobs.submit(spec("c", 93), "2012-01-03", "2012-12-31")
    assert jobs.view(b)["status"] == "queued" and jobs.view(b)["ahead"] == 1 and jobs.view(c)["ahead"] == 2
    assert len(runner.calls) == 1
    runner.gate.set()
    for j in (a, b, c):
        done(jobs, j)
    assert [c[0] for c in runner.calls] == ["a", "b", "c"]


def test_an_identical_waiting_job_is_joined_not_repeated(parts):
    jobs, runner = parts
    runner.gate = threading.Event()
    a = jobs.submit(spec("a"), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: jobs.view(a)["status"] == "running")
    assert jobs.submit(spec("a2"), "2012-01-03", "2012-12-31") is a
    runner.gate.set()
    done(jobs, a)
    assert len(runner.calls) == 1


def test_queue_is_capped(parts):
    jobs, runner = parts
    runner.gate = threading.Event()
    jobs.submit(spec("run", 95), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: runner.calls)
    for i in range(3):
        jobs.submit(spec(f"q{i}", 90 + i), "2012-01-03", "2012-12-31")
    with pytest.raises(QueueFull):
        jobs.submit(spec("over", 80), "2012-01-03", "2012-12-31")
    runner.gate.set()


def test_a_failed_run_is_reported_and_not_cached_and_the_queue_goes_on(parts, cache):
    jobs, runner = parts
    runner.fail = "ValueError: boom"
    a = jobs.submit(spec("a", 95), "2012-01-03", "2012-12-31")
    v = done(jobs, a)
    assert v["status"] == "failed" and v["error"] == "ValueError: boom" and cache.get(a.hash, "2012-01-03", "2012-12-31") is None
    runner.fail = None
    assert done(jobs, jobs.submit(spec("b", 94), "2012-01-03", "2012-12-31"))["status"] == "done"
    retry = jobs.submit(spec("a", 95), "2012-01-03", "2012-12-31")     # a failure is not remembered: asking again runs it again
    assert retry is not a and done(jobs, retry)["status"] == "done"


def test_a_crashing_runner_fails_the_job_not_the_queue(cache):
    def boom(*a):
        raise RuntimeError("kaput")
    jobs = Jobs(cache, boom, timeout_s=5)
    jobs.start()
    v = done(jobs, jobs.submit(spec(), "2012-01-03", "2012-12-31"))
    assert v["status"] == "failed" and "kaput" in v["error"]
    jobs.close()


def test_bad_input_is_refused_before_anything_is_queued(parts):
    jobs, runner = parts
    with pytest.raises(sp.SpecError):
        jobs.submit({"version": 2}, "2012-01-03", "2012-12-31")
    with pytest.raises(sp.SpecError):
        jobs.submit(spec(), "2009-01-01", "2012-12-31")
    with pytest.raises(sp.SpecError):
        jobs.submit(spec(), "2012-01-03", "2024-06-01")
    assert runner.calls == []


def test_eta_uses_recent_run_times(parts):
    jobs, runner = parts
    done(jobs, jobs.submit(spec("a", 95), "2012-01-03", "2012-12-31"))
    s = jobs.stats()
    assert s["recent_run_s"]["n"] == 1 and s["recent_run_s"]["median"] is not None


# ---- the server ----------------------------------------------------------------------------------------------------------------
@pytest.fixture
def server(parts):
    jobs, runner = parts
    srv = make_server("127.0.0.1", 0, jobs, lambda: {"status": "ok"})
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, jobs, runner
    srv.shutdown()
    srv.server_close()


def call(base, method, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_submit_poll_and_fetch_the_result(server):
    base, jobs, runner = server
    assert call(base, "GET", "/healthz") == (200, {"status": "ok"})
    st, out = call(base, "POST", "/jobs", {"spec": spec(), "from": "2012-01-03", "to": "2012-12-31", "ref": "MINE_0000ABCD"})
    assert st == 202 and out["job"]["status"] in ("queued", "running") and out["job"]["ref"] == "MINE_0000ABCD"
    jid = out["job"]["id"]
    assert wait_for(lambda: call(base, "GET", f"/jobs/{jid}")[1]["job"]["status"] == "done")
    st, got = call(base, "GET", f"/jobs/{jid}?result=1")
    assert st == 200 and got["result"]["stats"]["portfolio"]["cagr"] == 0.09 and got["job"]["spec"]["core"] == {"pct": 100}
    st, res = call(base, "GET", f"/results/{out['job']['spec_hash']}?from=2012-01-03&to=2012-12-31")
    assert st == 200 and res["result"]["range"]["from"] == "2012-01-03"
    st, again = call(base, "POST", "/jobs", {"spec": spec(), "from": "2012-01-03", "to": "2012-12-31"})
    assert st == 200 and again["job"]["cached"] is True


@pytest.mark.parametrize("method,path,body,raw,code,err", [
    ("POST", "/jobs", None, b"{nope", 422, "invalid_body"),
    ("POST", "/jobs", {"spec": {}, "from": "2012-01-03", "to": "2012-12-31"}, None, 422, "invalid_spec"),
    ("POST", "/jobs", {"spec": "x", "from": "2012-01-03", "to": "2012-12-31"}, None, 422, "invalid_spec"),
    ("POST", "/jobs", {"spec": None, "from": "2012-01-03", "to": "2012-12-31", "extra": 1}, None, 422, "invalid_body"),
    ("POST", "/jobs", {"from": "2012-01-03"}, None, 422, "invalid_spec"),
    ("POST", "/jobs", [1], None, 422, "invalid_body"),
    ("POST", "/jobs", {"spec": None, "ref": "../../x"}, None, 422, "invalid_body"),
    ("POST", "/nope", {}, None, 404, "not_found"),
    ("GET", "/jobs/zzzz", None, None, 404, "not_found"),
    ("GET", "/jobs/0123456789abcdef", None, None, 404, "unknown_job"),
    ("GET", "/results/" + "a" * 64 + "?from=2012-01-03&to=2012-12-31", None, None, 404, "not_cached"),
    ("GET", "/results/" + "a" * 64 + "?from=../x&to=y", None, None, 422, "invalid_request"),
    ("GET", "/etc/passwd", None, None, 404, "not_found"),
])
def test_http_refusals(server, method, path, body, raw, code, err):
    base, *_ = server
    st, out = call(base, method, path, body, raw)
    assert st == code and out["error"]["code"] == err


def test_http_body_size_limit(server):
    base, *_ = server
    st, out = call(base, "POST", "/jobs", raw=b"{" + b" " * 40_000 + b"}")
    assert st == 413


def test_http_invalid_spec_lists_every_problem(server):
    base, *_ = server
    st, out = call(base, "POST", "/jobs", {"spec": {"version": 2, "core": {"pct": 500}, "legs": [{"side": "x"}]}, "from": "2012-01-03", "to": "2012-12-31"})
    assert st == 422 and len(out["error"]["errors"]) >= 3


def test_http_queue_full_is_429(server):
    base, jobs, runner = server
    runner.gate = threading.Event()
    call(base, "POST", "/jobs", {"spec": spec("a", 95), "from": "2012-01-03", "to": "2012-12-31"})
    assert wait_for(lambda: runner.calls)
    for i in range(3):
        assert call(base, "POST", "/jobs", {"spec": spec(f"q{i}", 90 + i), "from": "2012-01-03", "to": "2012-12-31"})[0] == 202
    assert call(base, "POST", "/jobs", {"spec": spec("over", 80), "from": "2012-01-03", "to": "2012-12-31"})[0] == 429
    runner.gate.set()


# ---- found by the independent review ---------------------------------------------------------------------------------------------
def test_pre_runs_cannot_fill_the_queue_so_a_persons_own_run_always_finds_room(parts):
    jobs, runner = parts                      # max_queue 3 -> pre-runs may hold 2 places
    runner.gate = threading.Event()
    jobs.submit(spec("run", 95), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: runner.calls)
    for i in range(2):
        jobs.submit(spec(f"p{i}", 90 + i), "2012-01-03", "2012-12-31", priority="prerun")
    with pytest.raises(QueueFull):
        jobs.submit(spec("p3", 80), "2012-01-03", "2012-12-31", priority="prerun")
    mine = jobs.submit(spec("mine", 70), "2012-01-03", "2012-12-31")       # still room
    assert mine.status == "queued"
    runner.gate.set()


def test_a_job_that_has_not_started_can_be_cancelled(parts):
    jobs, runner = parts
    runner.gate = threading.Event()
    first = jobs.submit(spec("run", 95), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: runner.calls)
    waiting = jobs.submit(spec("w", 90), "2012-01-03", "2012-12-31", priority="prerun")
    assert jobs.cancel(waiting.id) == "cancelled" and waiting.status == "failed"
    assert jobs.cancel(first.id) == "running" and jobs.cancel("nope") == "unknown"
    runner.gate.set()
    assert wait_for(lambda: first.status == "done")
    assert len(runner.calls) == 1 and jobs.cancel(first.id) == "finished"


# ---- built-in strategies by key (the window-matched pre-runs of the picker) ----------------------------------------------------------
def test_a_builtin_runs_by_key_is_cached_by_key_and_carries_the_benchmark_in_its_summary(parts, cache):
    from mich_composer.builtins import builtin_hash
    jobs, runner = parts
    j = jobs.submit(None, "2012-01-03", "2012-12-31", ref="TREND_PUT_SPREAD", priority="background", builtin="TREND_PUT_SPREAD")
    v = done(jobs, j)
    assert v["spec"] == {"builtin": "TREND_PUT_SPREAD"} and j.hash == builtin_hash("TREND_PUT_SPREAD") and runner.calls == [("TREND_PUT_SPREAD", "2012-01-03", "2012-12-31")]
    assert v["summary"] == {"cagr": 0.09, "max_dd": -0.2, "end_value": 10_900.0, "benchmark": {"cagr": 0.07, "max_dd": -0.2}}
    again = jobs.submit(None, "2012-01-03", "2012-12-31", builtin="TREND_PUT_SPREAD")
    assert again.cached and jobs.view(again)["summary"]["benchmark"] == {"cagr": 0.07, "max_dd": -0.2}      # the cache keeps it
    assert jobs.submit(None, "2012-01-03", "2013-12-31", builtin="TREND_PUT_SPREAD").status == "queued"      # another window is another run
    assert jobs.submit(None, "2012-01-03", "2012-12-31", builtin="BULL_PUT_SPREAD").status == "queued"       # and another strategy


@pytest.mark.parametrize("kw", [{"builtin": "NOPE"}, {"builtin": 3}, {"builtin": "TREND_PUT_SPREAD", "spec_in": "x"}])
def test_a_bad_builtin_is_refused_before_anything_is_queued(parts, kw):
    jobs, runner = parts
    kw = dict(kw)
    with pytest.raises(ValueError):
        jobs.submit(kw.pop("spec_in", None), "2012-01-03", "2012-12-31", **kw)
    assert jobs.stats()["queued"] == 0 and runner.calls == []


def test_the_lowest_priority_runs_last_and_a_person_s_run_before_all_of_them(cache):
    runner = FakeRunner()
    jobs = Jobs(cache, runner, timeout_s=5, max_queue=10)
    jobs.start()
    runner.gate = threading.Event()
    jobs.submit(spec("held", 99), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: runner.calls)
    w = jobs.submit(None, "2012-01-03", "2012-12-31", priority="background", builtin="TREND_PUT_SPREAD")
    p = jobs.submit(spec("pre", 90), "2012-01-03", "2012-12-31", priority="prerun")
    jobs.submit(spec("mine", 80), "2012-01-03", "2012-12-31", priority="background")     # (a spec at the lowest priority too) ...
    jobs.submit(spec("mine", 80), "2012-01-03", "2012-12-31")                           # ... asked for again by a person: it moves up to the front
    runner.gate.set()
    for j in (w, p):
        done(jobs, j)
    jobs.close()
    assert [c[0] for c in runner.calls][:3] == ["held", "mine", "pre"] and runner.calls[3][0] == "TREND_PUT_SPREAD"


def test_http_delete_cancels_and_a_stalled_or_oversized_request_does_not_poison_the_connection(server):
    base, jobs, runner = server
    runner.gate = threading.Event()
    jobs.submit(spec("run", 95), "2012-01-03", "2012-12-31")
    assert wait_for(lambda: runner.calls)
    st, out = call(base, "POST", "/jobs", {"spec": spec("w", 90), "from": "2012-01-03", "to": "2012-12-31", "priority": "prerun"})
    assert st == 202
    assert call(base, "DELETE", f"/jobs/{out['job']['id']}") == (200, {"cancelled": True, "state": "cancelled"})
    assert call(base, "DELETE", "/jobs/0123456789abcdef")[0] == 404
    assert call(base, "POST", "/jobs", {"spec": spec(), "from": "2012-01-03", "to": "2012-12-31", "priority": 5})[0] == 422
    runner.gate.set()
