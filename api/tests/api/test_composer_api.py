"""The composer routes end to end: Access + owner, validation, preview, saved strategies, and runs through a REAL worker server
(mich_worker's queue, cache and HTTP) whose runner is a fake that returns a synthetic result, so no citronix or data is needed."""
from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WORKER = Path(__file__).resolve().parents[3] / "worker"
if not (WORKER / "mich_worker").is_dir():   # the Docker test image has no worker/
    pytest.skip("worker/ is not in this tree", allow_module_level=True)
sys.path.insert(0, str(WORKER))

from mich_api.access import AccessSettings, Verifier  # noqa: E402
from mich_api.composer import Composer, WorkerClient  # noqa: E402
from mich_api.main import create_app  # noqa: E402
from mich_api.options import OptionsStore  # noqa: E402
from mich_composer.templates import templates  # noqa: E402
from mich_worker.cache import Cache  # noqa: E402
from mich_worker.jobs import Jobs  # noqa: E402
from mich_worker.server import make_server  # noqa: E402

from ..options_kit import build  # noqa: E402
from .access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, Key, key, other_key  # noqa: E402,F401  (fixtures)

ALLOWED = frozenset({OWNER, "second@example.com"})
COLLAR = templates()[0]["spec"]
PSC = templates()[2]["spec"]


def core(frm, to, drift=0.0003):
    """A real conversion (MICH's own metrics) of a synthetic NAV, 260 sessions from `frm`, so the stats have every key a result has."""
    from datetime import date
    from mich_composer.shape import convert_core
    from ..options_kit import fake_run, sessions
    days = sessions(date.fromisoformat(frm), 260)
    return convert_core(fake_run("X", days, drift), fake_run("SPY_BUY_HOLD", days, 0.0004), "fake")


class FakeRunner:
    def __init__(self):
        self.calls, self.gate, self.fail, self.lock = [], None, None, threading.Lock()

    def __call__(self, spec, d_from, d_to, timeout):
        with self.lock:
            self.calls.append((spec["name"], d_from, d_to))
        if self.gate is not None:
            self.gate.wait(15)
        if self.fail:
            return {"ok": False, "error": self.fail, "seconds": 0.2}
        return {"ok": True, "core": core(d_from, d_to, 0.0002 + 0.0001 * len(spec["legs"])), "seconds": 0.01}


class Worker:
    def __init__(self, tmp_path):
        self.runner = FakeRunner()
        self.cache_dir = tmp_path / "wcache"
        self.cache = Cache(self.cache_dir, "c" * 40, "t1")
        self.jobs = Jobs(self.cache, self.runner, timeout_s=5, max_queue=30)
        self.jobs.start()
        self.srv = make_server("127.0.0.1", 0, self.jobs, lambda: {"status": "ok"})
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.jobs.close()


@pytest.fixture
def worker(tmp_path):
    w = Worker(tmp_path)
    yield w
    w.runner.gate and w.runner.gate.set()
    w.stop()


@pytest.fixture
def access():
    return AccessSettings(team_domain=TEAM, aud=AUD, allowed_emails=ALLOWED)


def make_client(settings, tmp_path, access, key, url, spot=(707.1, "2026-12-11")):
    results = tmp_path / "options-results"
    if not results.exists():
        build(results)
    cfg = dataclasses.replace(settings, options_dir=results, access=access, composer_dir=tmp_path / "composer", worker_url=url)
    comp = Composer(cfg.composer_dir, WorkerClient(url, timeout=3), lambda: OptionsStore(results).meta()["periods"], lambda: spot)
    return TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()), composer=comp))


@pytest.fixture
def client(settings, tmp_path, access, key, worker):
    with make_client(settings, tmp_path, access, key, worker.url) as c:
        yield c


@pytest.fixture
def H(key):
    return lambda **claims: {HEADER: key.token(**claims)}


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("timed out waiting")


def post(client, path, body, H, **kw):
    return client.post(path, json=body, headers={**H(), **kw.pop("headers", {})}, **kw)


# ---- access ---------------------------------------------------------------------------------------------------------------------
ROUTES = [("GET", "/api/options/templates"), ("POST", "/api/options/preview"), ("POST", "/api/options/run"), ("GET", "/api/options/run/0123456789abcdef"),
          ("GET", "/api/options/strategies"), ("POST", "/api/options/strategies"), ("DELETE", "/api/options/strategies/MINE_0123ABCD")]


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_composer_route_needs_a_valid_token_and_the_owner(client, H, method, path):
    kw = {"json": {}} if method == "POST" else {}
    assert client.request(method, path, **kw).status_code == 401
    assert client.request(method, path, headers={HEADER: "junk"}, **kw).status_code == 401
    assert client.request(method, path, headers=H(email="stranger@example.com"), **kw).status_code == 403


def test_no_access_settings_means_nothing_is_served(settings, tmp_path, worker):
    cfg = dataclasses.replace(settings, access=None, composer_dir=tmp_path / "c", worker_url=worker.url)
    with TestClient(create_app(cfg)) as c:
        assert c.post("/api/options/preview", json={"spec": COLLAR}).status_code == 503
        assert c.get("/api/options/templates").status_code == 503


def test_posts_must_be_json_and_from_this_site_and_small(client, H):
    assert client.post("/api/options/preview", content=json.dumps({"spec": COLLAR}), headers={**H(), "content-type": "text/plain"}).status_code == 415
    assert client.post("/api/options/preview", json={"spec": COLLAR}, headers={**H(), "origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/options/preview", json={"spec": COLLAR}, headers={**H(), "sec-fetch-site": "cross-site"}).status_code == 403
    r = client.post("/api/options/preview", content=b'{"spec": ' + b" " * 20_000 + b"{}}", headers={**H(), "content-type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "body_too_large"
    assert client.post("/api/options/preview", content=b"{nope", headers={**H(), "content-type": "application/json"}).status_code == 422
    assert client.delete("/api/options/strategies/MINE_0123ABCD", headers={**H(), "origin": "https://evil.example"}).status_code == 403


def test_other_write_methods_stay_refused(client, H):
    for method, path in [("PUT", "/api/options/strategies"), ("DELETE", "/api/options/strategies"), ("DELETE", "/api/options/strategies/x"),
                         ("DELETE", "/api/options/run/0123456789abcdef"), ("POST", "/api/options/templates"), ("PATCH", "/api/options/strategies/MINE_0123ABCD")]:
        assert client.request(method, path, headers=H(), json={}).status_code == 405, (method, path)


# ---- templates and preview -----------------------------------------------------------------------------------------------------
def test_templates_are_the_three_verified_specs_and_a_blank(client, H):
    j = client.get("/api/options/templates", headers=H()).json()
    assert [t["id"] for t in j["templates"]] == ["collar", "cc", "psc", "blank"]
    assert [t["builtin"] for t in j["templates"]] == ["SPY_30D_95_110_COLLAR", "PARTIAL_COVERED_CALL", "SPY_PUT_SPREAD_COLLAR", None]
    assert j["templates"][1]["spec"]["legs"][0]["qty"] == {"per_100_shares": 0.4} and j["templates"][1]["spec"]["legs"][0]["strike"]["pct_of_spot"] == 110
    assert j["limits"]["max_legs"] == 4 and j["limits"]["date_min"] == "2010-01-04" and j["limits"]["date_max"] == "2023-12-29"
    for t in j["templates"]:   # every template previews
        assert post(client, "/api/options/preview", {"spec": t["spec"]}, H).status_code == 200


def test_preview_returns_the_curve_the_sentence_the_legs_and_the_minimum(client, H):
    r = post(client, "/api/options/preview", {"spec": COLLAR}, H)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    j = r.json()
    assert j["sentence"] == "Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above." and j["code_line"] == "+P95 \u2212C110 \u00b7 30d"
    assert len(j["curve"]) == 121 and j["curve"][0] == {"move": -0.3, "pnl": j["curve"][0]["pnl"]} and j["spot"] == 707.1 and j["spot_as_of"] == "2026-12-11"
    assert [(l["leg"], l["strike"]) for l in j["legs"]] == [(0, 671.0), (1, 778.0)] and all(l["premium"] > 0 and l["strike_pct"] for l in j["legs"])
    assert j["min_capital"]["amount"] and 70_000 < j["min_capital"]["amount"] < 80_000 and j["min_capital"]["spot_as_of"] == "2026-12-11"
    assert j["spec_hash"] and j["spec"]["dte"] == 30 and j["facts"] == []


def test_preview_refusals_name_the_field_the_leg_and_come_as_facts(client, H):
    bad = {**COLLAR, "legs": [{"side": "sell", "type": "call", "strike": {"pct_of_spot": 105}, "qty": {"per_100_shares": 1.5}}]}
    r = post(client, "/api/options/preview", {"spec": bad}, H)
    e = r.json()["error"]
    assert r.status_code == 422 and e["code"] == "invalid_spec" and e["field"] == "legs[0].qty.per_100_shares" and e["message"] == "Needs 100 shares per short call"
    assert e["errors"][0]["leg"] == 0 and e["facts"] == [{"leg": 0, "text": "Needs 100 shares per short call", "blocking": True}]
    for body in ({}, {"spec": None}, {"spec": COLLAR, "x": 1}, [1], {"spec": []}):
        assert post(client, "/api/options/preview", body, H).status_code == 422


def test_preview_works_without_a_spot_price_and_without_a_worker(settings, tmp_path, access, key):
    def no_spot():
        from mich_api.errors import ApiError
        raise ApiError(503, "price_unavailable", "x")
    results = tmp_path / "r"
    build(results)
    cfg = dataclasses.replace(settings, options_dir=results, access=access)
    comp = Composer(None, WorkerClient(None), lambda: OptionsStore(results).meta()["periods"], no_spot)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()), composer=comp)) as c:
        j = c.post("/api/options/preview", json={"spec": COLLAR}, headers={HEADER: key.token()}).json()
        assert j["spot"] is None and j["min_capital"]["amount"] is None and len(j["curve"]) == 121
        assert c.post("/api/options/run", json={"spec": COLLAR, "from": "2012-01-03", "to": "2012-12-31"}, headers={HEADER: key.token()}).status_code == 503


# ---- runs ------------------------------------------------------------------------------------------------------------------------
def start(client, H, spec=COLLAR, **over):
    body = {"spec": spec, "from": "2012-01-03", "to": "2012-12-31", **over}
    return post(client, "/api/options/run", body, H)


def test_a_run_goes_to_the_worker_and_comes_back_in_the_result_shape(client, H, worker):
    r = start(client, H)
    assert r.status_code == 202
    j = r.json()
    assert set(j) >= {"id", "status", "ahead", "started_at", "error", "cached"} and j["error"] is None
    got = wait(lambda: (lambda x: x if x["status"] == "done" else None)(client.get(f"/api/options/run/{j['id']}", headers=H()).json()))
    res = got["result"]
    assert set(res) == {"schema", "strategy", "benchmark", "period", "amount", "range", "series", "stats"}
    assert res["strategy"]["key"] == "CUSTOM" and res["strategy"]["label"] == "Collar 95/110" and "Every 30 days" in res["strategy"]["description"]
    assert res["period"] == {"id": "custom", "label": f"{res['range']['from']} \u2013 {res['range']['to']}"} and res["benchmark"]["key"] == "SPY_BUY_HOLD"
    assert got["summary"]["cagr"] == pytest.approx(res["stats"]["portfolio"]["cagr"], abs=1e-6) and got["status"] == "done" and got["ahead"] is None
    again = start(client, H)       # the same run again: cached, no new work
    assert again.status_code == 200 and again.json()["cached"] is True and len(worker.runner.calls) == 1


def test_the_result_has_the_same_shape_as_a_built_ins(client, H, worker):
    built_in = client.get("/api/options/result", params={"strategy": "SPY_30D_95_110_COLLAR", "period": "2020"}, headers=H()).json()
    j = start(client, H).json()
    res = wait(lambda: client.get(f"/api/options/run/{j['id']}", headers=H()).json().get("result"))
    assert list(res) == list(built_in) and list(res["series"]) == list(built_in["series"]) and list(res["stats"]["portfolio"]) == list(built_in["stats"]["portfolio"])


def test_a_failed_run_says_why_in_a_few_words(client, H, worker):
    worker.runner.fail = "timed out after 240 s"
    j = start(client, H).json()
    got = wait(lambda: (lambda x: x if x["status"] == "failed" else None)(client.get(f"/api/options/run/{j['id']}", headers=H()).json()))
    assert got["error"] == "timed out after 4 minutes" and "result" not in got
    worker.runner.fail = "ValueError: strike lists were empty."
    j2 = start(client, H, to="2012-11-30").json()
    got2 = wait(lambda: (lambda x: x if x["status"] == "failed" else None)(client.get(f"/api/options/run/{j2['id']}", headers=H()).json()))
    assert got2["error"] == "strike lists were empty"


def test_run_input_checks(client, H):
    assert start(client, H, **{"from": "2009-01-01"}).status_code == 422
    assert start(client, H, to="2024-02-01").status_code == 422
    assert start(client, H, to="2012-01-10").json()["error"]["field"] == "to"
    assert post(client, "/api/options/run", {"from": "2012-01-03", "to": "2012-12-31"}, H).status_code == 422                      # neither spec nor strategy
    assert post(client, "/api/options/run", {"spec": COLLAR, "strategy": "MINE_0123ABCD", "from": "2012-01-03", "to": "2012-12-31"}, H).status_code == 422
    assert post(client, "/api/options/run", {"strategy": "MINE_0123ABCD", "from": "2012-01-03", "to": "2012-12-31"}, H).status_code == 404
    assert post(client, "/api/options/run", {"strategy": "nope", "from": "2012-01-03", "to": "2012-12-31"}, H).status_code == 422
    assert start(client, H, spec={"version": 1}).json()["error"]["code"] == "invalid_spec"
    assert start(client, H, extra=1).status_code == 422
    for bad in ("zzz", "../../etc", "0123456789ABCDEF", "0123"):
        assert client.get(f"/api/options/run/{bad}", headers=H()).status_code in (404, 422)
    assert client.get("/api/options/run/0123456789abcdef", headers=H()).status_code == 404


def test_run_reports_its_place_in_the_queue(client, H, worker):
    worker.runner.gate = threading.Event()
    a = start(client, H, spec={**COLLAR, "name": "a"}).json()
    wait(lambda: worker.runner.calls)
    b = start(client, H, spec=PSC).json()
    c = start(client, H, spec=PSC, to="2012-11-30").json()
    assert client.get(f"/api/options/run/{a['id']}", headers=H()).json()["ahead"] == 0
    assert client.get(f"/api/options/run/{b['id']}", headers=H()).json()["ahead"] == 1
    assert client.get(f"/api/options/run/{c['id']}", headers=H()).json() ["ahead"] == 2 and c["status"] == "queued" and c["ahead"] == 2
    worker.runner.gate.set()


def test_the_worker_being_down_is_a_503_not_a_crash(settings, tmp_path, access, key):
    with make_client(settings, tmp_path, access, key, "http://127.0.0.1:9") as c:
        h = {HEADER: key.token()}
        r = c.post("/api/options/run", json={"spec": COLLAR, "from": "2012-01-03", "to": "2012-12-31"}, headers=h)
        assert r.status_code == 503 and r.json()["error"]["code"] == "composer_unavailable"
        assert c.get("/api/options/run/0123456789abcdef", headers=h).status_code == 503
        assert c.get("/api/options/meta", headers=h).json()["composer"]["worker_up"] is False
        assert c.post("/api/options/preview", json={"spec": COLLAR}, headers=h).status_code == 200


# ---- saved strategies ---------------------------------------------------------------------------------------------------------------
def save(client, H, name="My collar", spec=COLLAR, **extra):
    return post(client, "/api/options/strategies", {"name": name, "spec": spec, **extra}, H)


def listing(client, H):
    return client.get("/api/options/strategies", headers=H()).json()["strategies"]


def all_done(client, H, n=1):
    return wait(lambda: (lambda l: l if len(l) == n and all(r["status"] == "done" for s in l for r in s["runs"].values()) else None)(listing(client, H)))


def test_saving_creates_a_strategy_and_prefills_the_standard_periods(client, H, worker):
    r = save(client, H)
    assert r.status_code == 201
    s = r.json()
    assert s["id"].startswith("MINE_") and len(s["id"]) == 13 and s["name"] == "My collar" and s["spec"]["name"] == "My collar"
    assert s["code_line"] == "+P95 \u2212C110 \u00b7 30d" and set(s["runs"]) == {"2020", "2010-2015"} and s["created"]
    done = all_done(client, H)[0]
    assert {p: v["status"] for p, v in done["runs"].items()} == {"2020": "done", "2010-2015": "done"} and done["runs"]["2020"]["cagr"] is not None
    periods = {p["id"]: p for p in client.get("/api/options/meta", headers=H()).json()["periods"]}
    assert {(f, t) for _, f, t in worker.runner.calls} == {(periods[p]["from"], periods[p]["to"]) for p in periods}


def test_saved_strategies_appear_in_meta_as_mine_and_serve_results(client, H):
    sid = save(client, H).json()["id"]
    all_done(client, H)
    meta = client.get("/api/options/meta", headers=H()).json()
    mine = [s for s in meta["strategies"] if s.get("mine")]
    assert [m["key"] for m in mine] == [sid] and mine[0]["label"] == "My collar" and mine[0]["code_line"] and mine[0]["runs"] == {"2020": "done", "2010-2015": "done"}
    assert {s["key"] for s in meta["strategies"]} >= {"SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD", sid}
    assert meta["summary"]["2020"][sid]["cagr"] is not None and meta["summary"]["2020"][sid]["max_dd"] < 0 and meta["summary"]["2020"]["SPY_30D_95_110_COLLAR"]["cagr"] is not None
    assert {"strategy": sid, "period": "2020"} in meta["results"]
    assert meta["composer"] == {"enabled": True, "worker_up": True, "date_min": "2010-01-04", "date_max": "2023-12-29"}
    r = client.get("/api/options/result", params={"strategy": sid, "period": "2020"}, headers=H())
    j = r.json()
    assert r.status_code == 200 and j["strategy"]["key"] == sid and j["strategy"]["label"] == "My collar" and j["period"] == {"id": "2020", "label": "2020"}
    assert j["strategy"]["params"][0]["label"] == "SPY held" and j["range"]["from"] == "2020-01-02"
    assert client.get("/api/options/result", params={"strategy": sid, "period": "2022"}, headers=H()).status_code == 422
    assert client.get("/api/options/result", params={"strategy": "MINE_00000000", "period": "2020"}, headers=H()).status_code == 422


def test_a_result_that_is_not_ready_yet_says_so(client, H, worker):
    worker.runner.gate = threading.Event()
    sid = save(client, H).json()["id"]
    r = client.get("/api/options/result", params={"strategy": sid, "period": "2020"}, headers=H())
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_ready"
    meta = client.get("/api/options/meta", headers=H()).json()
    assert sid not in meta["summary"]["2020"] and [s for s in meta["strategies"] if s["key"] == sid][0]["runs"]["2020"] in ("queued", "running")
    worker.runner.gate.set()


def test_save_rules(client, H):
    assert save(client, H).status_code == 201
    r = save(client, H, name="Other", spec={**COLLAR, "name": "zzz"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_saved"                      # same strategy, any name
    r = save(client, H, name="my COLLAR", spec=PSC)
    assert r.status_code == 409 and r.json()["error"]["code"] == "name_taken"
    assert save(client, H, name="x" * 41, spec=PSC).status_code == 422
    assert save(client, H, name="  ", spec=PSC).json()["error"]["field"] == "name"
    assert post(client, "/api/options/strategies", {"spec": PSC}, H).status_code == 201                  # the spec's own name is used
    assert save(client, H, name="Bad", spec={"version": 1}).json()["error"]["code"] == "invalid_spec"
    assert save(client, H, name="E", spec=PSC, extra=1).status_code == 422


def test_save_overwrites_by_id(client, H, worker):
    sid = save(client, H).json()["id"]
    all_done(client, H)
    n = len(worker.runner.calls)
    rename = save(client, H, name="Renamed", id=sid)
    assert rename.status_code == 200 and rename.json()["id"] == sid and rename.json()["name"] == "Renamed"
    assert all(v["status"] == "done" for v in rename.json()["runs"].values()) and len(worker.runner.calls) == n    # a rename keeps the results
    changed = save(client, H, name="Renamed", spec=PSC, id=sid)
    assert changed.status_code == 200 and changed.json()["code_line"].startswith("+P95 \u2212P80")
    all_done(client, H)
    assert len(worker.runner.calls) == n + 2 and len(listing(client, H)) == 1                                # new spec: new pre-runs, same id
    assert save(client, H, name="A", spec=COLLAR, id="MINE_0123ABCD").status_code == 404
    assert save(client, H, name="A", spec=COLLAR, id="bad").status_code == 422
    other = save(client, H, name="Other", spec=COLLAR).json()["id"]
    assert save(client, H, name="Renamed", spec=COLLAR, id=other).status_code == 409                          # name belongs to the first one


def test_delete(client, H):
    sid = save(client, H).json()["id"]
    r = client.delete(f"/api/options/strategies/{sid}", headers=H())
    assert r.status_code == 200 and r.json() == {"deleted": sid} and listing(client, H) == []
    assert client.delete(f"/api/options/strategies/{sid}", headers=H()).status_code == 404
    assert client.get("/api/options/result", params={"strategy": sid, "period": "2020"}, headers=H()).status_code == 422
    assert [s["key"] for s in client.get("/api/options/meta", headers=H()).json()["strategies"] if s.get("mine")] == []


def test_at_most_fifty_saved(client, H, worker):
    worker.runner.gate = threading.Event()
    for i in range(50):
        spec = {**COLLAR, "legs": [COLLAR["legs"][0], {**COLLAR["legs"][1], "strike": {"pct_of_spot": 105 + i * 0.5, "snap": "up"}}]}
        assert save(client, H, name=f"s{i}", spec=spec).status_code == 201, i
    r = save(client, H, name="one too many", spec=PSC)
    assert r.status_code == 409 and r.json()["error"]["code"] == "too_many"
    worker.runner.gate.set()


def test_pre_runs_wait_for_a_worker_that_comes_back(settings, tmp_path, access, key):
    w = Worker(tmp_path)
    url = w.url
    w.stop()
    with make_client(settings, tmp_path, access, key, url) as c:
        h = lambda: {HEADER: key.token()}  # noqa: E731
        sid = c.post("/api/options/strategies", json={"name": "S", "spec": COLLAR}, headers=h()).json()["id"]
        assert {v["status"] for v in c.get("/api/options/strategies", headers=h()).json()["strategies"][0]["runs"].values()} == {"pending"}
        port = int(url.rsplit(":", 1)[1])
        w2 = Worker.__new__(Worker)
        w2.runner = FakeRunner()
        w2.cache = Cache(tmp_path / "wcache2", "c" * 40, "t1")
        w2.jobs = Jobs(w2.cache, w2.runner, timeout_s=5)
        w2.jobs.start()
        w2.srv = make_server("127.0.0.1", port, w2.jobs, lambda: {"status": "ok"})
        threading.Thread(target=w2.srv.serve_forever, daemon=True).start()
        try:
            wait(lambda: all(r["status"] == "done" for r in c.get("/api/options/strategies", headers=h()).json()["strategies"][0]["runs"].values()))
        finally:
            w2.srv.shutdown()
            w2.srv.server_close()
            w2.jobs.close()


def test_a_worker_that_forgot_a_job_gets_it_again(client, H, worker):
    worker.runner.gate = threading.Event()
    save(client, H)
    wait(lambda: worker.runner.calls)
    with worker.jobs._lock:        # what a restart does: every job it knew is gone
        worker.jobs._jobs.clear()
        worker.jobs._queue.clear()
    worker.runner.gate.set()
    listing(client, H)
    time.sleep(2.1)
    all_done(client, H)


def test_a_users_run_goes_ahead_of_the_pre_runs(client, H, worker):
    worker.runner.gate = threading.Event()
    save(client, H, name="A", spec=COLLAR)                 # two pre-runs: one running (gated), one waiting
    wait(lambda: worker.runner.calls)
    save(client, H, name="B", spec=PSC)                    # two more waiting
    r = start(client, H, spec={**COLLAR, "name": "mine", "legs": COLLAR["legs"][:1]}).json()
    assert r["ahead"] == 1                                 # only the one already running is ahead of it, not the three waiting pre-runs
    worker.runner.gate.set()
    wait(lambda: client.get(f"/api/options/run/{r['id']}", headers=H()).json()["status"] == "done")
    order = [c[0] for c in worker.runner.calls]
    assert order[0] == "A" and order[1] == "mine"   # the running pre-run finishes, then the person's own run, then the other pre-runs
    all_done(client, H, 2)


# ---- found by the independent review ---------------------------------------------------------------------------------------------
def test_ids_with_a_trailing_newline_are_refused_not_a_500(client, H):
    assert client.get("/api/options/run/0123456789abcdef%0A", headers=H()).status_code in (404, 422)
    assert client.delete("/api/options/strategies/MINE_0123ABCD%0A", headers=H()).status_code in (404, 405, 422)
    r = save(client, H, name="bad\x7fname", spec=PSC)
    assert r.status_code == 422 and r.json()["error"]["field"] == "name"


def test_a_result_the_worker_lost_is_run_again(client, H, worker):
    sid = save(client, H).json()["id"]
    all_done(client, H)
    n = len(worker.runner.calls)
    for f in worker.cache_dir.rglob("*.json"):       # the worker's cache is wiped
        f.unlink()
    r = client.get("/api/options/result", params={"strategy": sid, "period": "2020"}, headers=H())
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_ready"
    all_done(client, H)
    assert len(worker.runner.calls) > n and client.get("/api/options/result", params={"strategy": sid, "period": "2020"}, headers=H()).status_code == 200


def test_overwriting_a_strategy_drops_the_old_pre_runs_that_have_not_started(client, H, worker):
    worker.runner.gate = threading.Event()
    sid = save(client, H).json()["id"]
    assert wait(lambda: worker.runner.calls)
    save(client, H, name="Changed", spec=PSC, id=sid)
    worker.runner.gate.set()
    all_done(client, H)
    names = [c for c in worker.runner.calls]
    assert len(names) <= 1 + 5 + 1       # the one running when it was overwritten, then the five for the new spec (the old waiting four were dropped)
