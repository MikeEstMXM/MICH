"""Window-matched pre-runs (mich_api/matched.py): SPY strategies run over QQQ's window so the picker on a QQQ page is like for like.

Pure planning tests, then the Composer against a REAL worker server (queue, cache, HTTP) whose runner is a fake: no citronix, no data."""
from __future__ import annotations

import threading

import pytest

from mich_api import matched as mt
from mich_api.composer import Composer, WorkerClient
from mich_composer.templates import templates

from .access_kit import key  # noqa: F401  (fixture)
from .test_composer_api import H, Worker, access, wait  # noqa: F401  (fixtures)

COLLAR = templates()[0]["spec"]
PSC = templates()[2]["spec"]
QQQ_COLLAR = {**COLLAR, "underlying": "QQQ", "name": "QQQ collar"}
PERIODS = [{"id": "2010-2023", "from": "2010-01-04", "to": "2023-12-29"}, {"id": "2010-2015", "from": "2010-01-04", "to": "2015-12-31"},
           {"id": "2016-2023", "from": "2016-01-04", "to": "2023-12-29"}, {"id": "2020", "from": "2020-01-02", "to": "2020-12-31"},
           {"id": "2022", "from": "2022-01-03", "to": "2022-12-30"}]
SYMS = {"SPY": {"first": "2010-01-04", "last": "2023-12-29", "sessions": 3491}, "QQQ": {"first": "2012-01-03", "last": "2023-12-29", "sessions": 3000}}
BOUNDS = {"SPY": ("2010-01-04", "2023-12-29"), "QQQ": ("2012-01-03", "2023-12-29")}
LONG_ENOUGH = lambda a, b: a < b   # noqa: E731
KEYS = ["SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD"]


# ---- what should be run ------------------------------------------------------------------------------------------------------------
def test_only_the_chips_that_start_before_qqq_get_a_qqq_window():
    w = mt.windows(PERIODS, BOUNDS, LONG_ENOUGH)
    assert [(s, p["id"], a, b) for s, p, a, b in w] == [("QQQ", "2010-2023", "2012-01-03", "2023-12-29"), ("QQQ", "2010-2015", "2012-01-03", "2015-12-31")]


def test_no_worker_answer_no_windows_and_a_window_too_short_to_run_is_left_out():
    assert mt.windows(PERIODS, None, LONG_ENOUGH) == []
    short = [{"id": "2010-2011", "from": "2010-01-04", "to": "2012-01-10"}]
    assert mt.windows(short, BOUNDS, lambda a, b: (int(b[:4]) - int(a[:4])) * 365 >= 30) == []   # QQQ's 2012-01-03 .. 2012-01-10 is a week


def test_spy_strategies_get_windows_and_qqq_ones_do_not():
    subjects = [("SPY_30D_95_110_COLLAR", "SPY", "builtin", None), ("MINE_AAAAAAAA", "SPY", "h1", {"x": 1}), ("MINE_BBBBBBBB", "QQQ", "h2", {"y": 2})]
    t = mt.targets(PERIODS, BOUNDS, subjects, LONG_ENOUGH)
    assert {(x.subject, x.symbol, x.period) for x in t} == {(s, "QQQ", p) for s in ("SPY_30D_95_110_COLLAR", "MINE_AAAAAAAA") for p in ("2010-2023", "2010-2015")}
    assert next(x for x in t if x.subject == "MINE_AAAAAAAA").spec == {"x": 1} and next(x for x in t if x.subject == KEYS[0]).spec is None


def test_a_subject_whose_data_ends_before_the_window_does_is_left_out_and_one_that_starts_later_too():
    subjects = [("A", "SPY", "builtin", None)]
    assert mt.targets(PERIODS, {"SPY": ("2010-01-04", "2015-06-30"), "QQQ": ("2012-01-03", "2023-12-29")}, subjects, LONG_ENOUGH) == []
    assert mt.targets(PERIODS, {"SPY": ("2013-01-04", "2023-12-29"), "QQQ": ("2012-01-03", "2023-12-29")}, subjects, LONG_ENOUGH) == []


# ---- the worker: built-in jobs and the lowest priority -------------------------------------------------------------------------------
def test_the_worker_runs_a_builtin_by_key_and_carries_the_benchmark_in_the_summary(tmp_path):
    w = Worker(tmp_path, symbols=SYMS)
    try:
        c = WorkerClient(w.url)
        code, out = c.call("POST", "/jobs", {"builtin": KEYS[0], "from": "2012-01-03", "to": "2012-12-31", "priority": "background", "ref": KEYS[0]})
        assert code == 202 and out["job"]["priority"] == "background" and out["job"]["spec"] == {"builtin": KEYS[0]}
        wait(lambda: c.call("GET", f"/jobs/{out['job']['id']}")[1]["job"]["status"] == "done")
        done = c.call("GET", f"/jobs/{out['job']['id']}")[1]["job"]
        assert set(done["summary"]) == {"cagr", "max_dd", "end_value", "benchmark"} and set(done["summary"]["benchmark"]) == {"cagr", "max_dd"}
        assert w.runner.calls == [(KEYS[0], "2012-01-03", "2012-12-31")]
        code, again = c.call("POST", "/jobs", {"builtin": KEYS[0], "from": "2012-01-03", "to": "2012-12-31"})
        assert code == 200 and again["job"]["cached"] is True and "benchmark" in again["job"]["summary"]   # same run, answered from the cache
    finally:
        w.stop()


@pytest.mark.parametrize("body", [{"builtin": "NOT_A_STRATEGY"}, {"builtin": 5}, {"builtin": "TREND_PUT_SPREAD", "spec": COLLAR}, {"builtin": "TREND_PUT_SPREAD", "priority": "later"}])
def test_the_worker_refuses_a_bad_builtin_job(tmp_path, body):
    w = Worker(tmp_path, symbols=SYMS)
    try:
        code, out = WorkerClient(w.url).call("POST", "/jobs", {"from": "2012-01-03", "to": "2012-12-31", **body})
        assert code == 422 and w.runner.calls == []
    finally:
        w.stop()


def test_a_builtin_job_is_dated_by_spy_s_data(tmp_path):
    w = Worker(tmp_path, symbols=SYMS)
    try:
        code, out = WorkerClient(w.url).call("POST", "/jobs", {"builtin": KEYS[0], "from": "2009-06-01", "to": "2012-12-31"})
        assert code == 422
    finally:
        w.stop()


def test_the_order_is_a_person_s_run_then_save_time_pre_runs_then_window_runs(tmp_path):
    w = Worker(tmp_path, symbols=SYMS)
    gate = w.runner.gate = threading.Event()
    try:
        c = WorkerClient(w.url)
        post = lambda body: c.call("POST", "/jobs", {"from": "2012-01-03", "to": "2012-12-31", **body})   # noqa: E731
        first = post({"builtin": KEYS[0], "priority": "background"})[1]["job"]     # starts at once and holds the runner
        wait(lambda: w.runner.calls)
        post({"builtin": KEYS[1], "priority": "background"})
        post({"spec": {**COLLAR, "name": "pre-run"}, "priority": "prerun"})
        post({"spec": {**PSC, "name": "mine"}, "priority": "user"})
        gate.set()
        wait(lambda: len(w.runner.calls) == 4 and not w.jobs.stats()["running"])
        assert [n for n, _, _ in w.runner.calls] == [KEYS[0], "mine", "pre-run", KEYS[1]]
        assert first["priority"] == "background"
    finally:
        gate.set()
        w.stop()


# ---- the composer: the table, the numbers, the cleanups ------------------------------------------------------------------------------------
def make(tmp_path, w, keys=KEYS):
    return Composer(tmp_path / "composer", WorkerClient(w.url, timeout=3), lambda: PERIODS, lambda sym: (700.0, "2023-12-29"), lambda: list(keys))


def matched(c):
    return c.meta_extra()["matched"]


def settle(c, w, n_calls=None):
    """Read until every window run is done (the worker has taken them one at a time)."""
    def done():
        with c._db() as db:
            rows = db.execute("select status from matched_runs").fetchall()
        c.reconcile(force=True)
        return rows and all(r["status"] == "done" for r in rows)
    wait(done, timeout=20)


@pytest.fixture
def qworker(tmp_path):
    w = Worker(tmp_path, symbols=SYMS)
    yield w
    w.runner.gate and w.runner.gate.set()
    w.stop()


def test_builtins_and_saved_spy_strategies_are_run_over_qqqs_window_and_the_picker_reads_them(tmp_path, qworker):
    c = make(tmp_path, qworker)
    sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
    qid = c.save({"name": "QQQ collar", "spec": QQQ_COLLAR})[1]["id"]
    settle(c, qworker)
    m = matched(c)
    assert set(m) == {"QQQ"} and set(m["QQQ"]) == {"2010-2023", "2010-2015"}           # the chips that relabel, nothing else
    for p in ("2010-2023", "2010-2015"):
        assert set(m["QQQ"][p]) == {*KEYS, sid, "SPY_BUY_HOLD"} and qid not in m["QQQ"][p]   # QQQ's own strategy keeps its ordinary numbers
        assert all(set(v) == {"cagr", "max_dd"} and v["cagr"] is not None for v in m["QQQ"][p].values())
    window = {(n, f, t) for n, f, t in qworker.runner.calls if n in (*KEYS, "SPY collar") and f == "2012-01-03"}   # (the saved one's ordinary runs start in 2010)
    assert window == {(n, "2012-01-03", t) for n in (*KEYS, "SPY collar") for t in ("2023-12-29", "2015-12-31")}   # the QQQ start, taken from the QQQ data
    assert m["QQQ"]["2010-2015"][KEYS[0]]["cagr"] != m["QQQ"]["2010-2015"]["SPY_BUY_HOLD"]["cagr"]   # the strategy's own numbers, not the benchmark's


def test_a_run_still_pending_has_no_entry_so_the_picker_shows_a_dash(tmp_path, qworker):
    gate = qworker.runner.gate = threading.Event()
    c = make(tmp_path, qworker)
    try:
        c.reconcile(force=True)
        assert matched(c) == {}                                      # nothing has finished
        with c._db() as db:
            st = [r["status"] for r in db.execute("select status from matched_runs")]
        assert len(st) == 4 and all(s != "done" for s in st) and sum(s in ("queued", "running") for s in st) <= mt.MAX_IN_FLIGHT   # four built-in windows, a few sent
    finally:
        gate.set()
    settle(c, qworker)
    assert len(matched(c)["QQQ"]["2010-2023"]) == 3                  # both built-ins and SPY buy and hold


def test_the_window_runs_are_sent_a_few_at_a_time_and_at_the_lowest_priority(tmp_path, qworker):
    gate = qworker.runner.gate = threading.Event()
    c = make(tmp_path, qworker)
    try:
        for _ in range(3):
            c.reconcile(force=True)
        queued = [j for j in qworker.jobs._jobs.values()]
        assert len(queued) == mt.MAX_IN_FLIGHT and {j.priority for j in queued} == {"background"} and all(j.builtin for j in queued)
    finally:
        gate.set()


def test_a_person_s_own_run_is_not_stuck_behind_the_window_runs(tmp_path, qworker):
    gate = qworker.runner.gate = threading.Event()
    c = make(tmp_path, qworker)
    try:
        c.reconcile(force=True)
        code, out = c.worker.call("POST", "/jobs", {"spec": {**PSC, "name": "mine"}, "from": "2012-01-03", "to": "2012-12-31", "priority": "user"})
        assert code == 202 and out["job"]["ahead"] <= 2     # the running one, and at most the window runs that were already queued ahead of it by start order
    finally:
        gate.set()
    wait(lambda: [n for n, _, _ in qworker.runner.calls].count("mine") == 1 and len(qworker.runner.calls) >= 2)
    names = [n for n, _, _ in qworker.runner.calls]
    assert names.index("mine") <= 1                          # it runs right after the one that held the runner


def test_saving_a_spy_strategy_queues_its_window_runs_and_overwriting_it_replaces_them(tmp_path, qworker):
    c = make(tmp_path, qworker, keys=[])
    sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
    settle(c, qworker)
    first = matched(c)["QQQ"]["2010-2023"][sid]
    c.save({"id": sid, "name": "SPY collar", "spec": {**PSC, "name": "SPY collar"}})     # another strategy under the same id (the fake's drift follows the number of legs)
    with c._db() as db:
        assert db.execute("select count(*) from matched_runs where subject=? and status='done'", (sid,)).fetchone()[0] == 0   # the old numbers are gone at once
    settle(c, qworker)
    assert matched(c)["QQQ"]["2010-2023"][sid] != first


def test_a_rename_alone_keeps_the_window_runs(tmp_path, qworker):
    c = make(tmp_path, qworker, keys=[])
    sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
    settle(c, qworker)
    n = len(qworker.runner.calls)
    c.save({"id": sid, "name": "Renamed", "spec": COLLAR})
    c.reconcile(force=True)
    assert len(qworker.runner.calls) == n and sid in matched(c)["QQQ"]["2010-2023"]


def test_deleting_a_strategy_drops_its_window_runs(tmp_path, qworker):
    c = make(tmp_path, qworker, keys=[])
    sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
    settle(c, qworker)
    c.delete(sid)
    with c._db() as db:
        assert db.execute("select count(*) from matched_runs").fetchone()[0] == 0
    assert matched(c) == {}


def test_a_deleted_strategy_s_window_run_that_has_not_started_is_cancelled(tmp_path, qworker):
    gate = qworker.runner.gate = threading.Event()
    c = make(tmp_path, qworker, keys=[])
    try:
        sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
        wait(lambda: qworker.runner.calls)                       # something holds the runner
        c.reconcile(force=True)
        queued = [j for j in qworker.jobs._jobs.values() if j.status == "queued" and j.priority == "background"]
        c.delete(sid)
        assert all(j.status == "failed" and j.error == "cancelled" for j in queued)
    finally:
        gate.set()


def test_a_new_worker_version_runs_everything_again(tmp_path, qworker):
    qworker.health_extra = {"citronix": "a" * 40, "code_version": "v1"}
    c = make(tmp_path, qworker)
    settle(c, qworker)
    n = len(qworker.runner.calls)
    qworker.health_extra = {"citronix": "a" * 40, "code_version": "v2"}
    c.worker._health = (0.0, None)                             # the health answer is cached for 15 s
    qworker.cache.version = "v2"                              # a worker with new code has an empty cache for it
    qworker.cache.dir = qworker.cache.root / f"{qworker.cache.commit[:12]}-v2"
    c.reconcile(force=True)
    with c._db() as db:
        assert {r["version"] for r in db.execute("select version from matched_runs")} == {f"{'a' * 12}-v2"}
    settle(c, qworker)
    assert len(qworker.runner.calls) == 2 * n


def test_a_worker_that_is_down_leaves_the_table_as_it_is_and_nothing_raises(tmp_path, qworker):
    c = make(tmp_path, qworker)
    settle(c, qworker)
    before = matched(c)
    qworker.stop()
    c.worker._health = (0.0, None)
    c.reconcile(force=True)
    assert matched(c) == before


def test_a_worker_that_does_not_have_qqq_makes_no_window_runs(tmp_path):
    w = Worker(tmp_path, symbols={"SPY": SYMS["SPY"]})
    try:
        c = make(tmp_path, w)
        c.reconcile(force=True)
        assert matched(c) == {} and w.runner.calls == []
    finally:
        w.stop()


def failed(c):
    with c._db() as db:
        return db.execute("select count(*) from matched_runs where status='failed'").fetchone()[0]


def test_a_failed_window_run_has_no_numbers_and_does_not_block_the_others(tmp_path, qworker):
    qworker.runner.fail = "boom"
    c = make(tmp_path, qworker)
    wait(lambda: (c.reconcile(force=True), failed(c) == 4)[1])
    assert matched(c) == {}


def test_a_failed_window_run_is_tried_again_later_and_given_up_after_a_few_tries(tmp_path, qworker, monkeypatch):
    qworker.runner.fail = "the runner stopped unexpectedly"
    c = make(tmp_path, qworker)
    wait(lambda: (c.reconcile(force=True), failed(c) == 4)[1])
    c.reconcile(force=True)
    assert failed(c) == 4 and matched(c) == {}                  # not at once: a failed run waits before its next try
    monkeypatch.setattr(mt, "RETRY_AFTER_S", -1)                  # (as if the wait were over)
    qworker.runner.fail = None
    settle(c, qworker)                                            # the worker is well again: everything lands
    assert len(matched(c)["QQQ"]["2010-2023"]) == 3


def test_a_run_that_keeps_failing_is_given_up_after_three_tries(tmp_path, qworker, monkeypatch):
    monkeypatch.setattr(mt, "RETRY_AFTER_S", -1)
    qworker.runner.fail = "boom"
    c = make(tmp_path, qworker, keys=KEYS[:1])
    def tried():
        c.reconcile(force=True)
        with c._db() as db:
            return db.execute("select min(attempts) from matched_runs").fetchone()[0] >= mt.MAX_ATTEMPTS
    wait(tried)
    n = len(qworker.runner.calls)
    for _ in range(4):
        c.reconcile(force=True)
    assert len(qworker.runner.calls) == n and failed(c) == 2           # no fourth try


def test_overwriting_a_strategy_takes_its_old_window_numbers_away_at_once_even_with_the_worker_down(tmp_path, qworker):
    c = make(tmp_path, qworker, keys=[])
    sid = c.save({"name": "SPY collar", "spec": COLLAR})[1]["id"]
    settle(c, qworker)
    assert sid in matched(c)["QQQ"]["2010-2023"]
    qworker.stop()
    c.worker._health = (0.0, None)
    c.save({"id": sid, "name": "SPY collar", "spec": {**PSC, "name": "SPY collar"}})     # saving an SPY strategy needs no worker
    assert matched(c) == {}


def test_a_run_started_for_an_old_spec_never_lands_on_the_new_one(tmp_path):
    import sqlite3
    sent = []

    def call(method, path, body=None):
        sent.append(body)
        return 200, {"job": {"id": "j1", "status": "done", "summary": {"cagr": 0.11, "max_dd": -0.2, "end_value": 1.0}}}
    m = mt.Matched(call)
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(mt.SCHEMA_SQL)
    old = [mt.Target("MINE_X", "QQQ", "2010-2023", "hashA", "2012-01-03", "2023-12-29", {"spec": "A"})]
    new = [mt.Target("MINE_X", "QQQ", "2010-2023", "hashB", "2012-01-03", "2023-12-29", {"spec": "B"})]
    m.sync(db, old, "v")
    m.sync(db, new, "v")                               # a save overwrote the strategy ...
    m.advance(db, old, "v", lambda e: e)               # ... while a reconcile that began earlier still held the old plan
    assert sent == [] and db.execute("select status, ident from matched_runs").fetchone()[:] == ("pending", "hashB")
    m.advance(db, new, "v", lambda e: e)
    assert [b["spec"] for b in sent] == [{"spec": "B"}] and db.execute("select status from matched_runs").fetchone()[0] == "done"


def test_a_finished_run_is_not_written_over_by_a_slower_answer(tmp_path):
    import sqlite3
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(mt.SCHEMA_SQL)
    want = [mt.Target("TREND_PUT_SPREAD", "QQQ", "2010-2023", "builtin", "2012-01-03", "2023-12-29")]

    def call(method, path, body=None):
        if method == "POST":
            return 202, {"job": {"id": "j1", "status": "queued"}}
        db.execute("update matched_runs set status='done', cagr=0.1, max_dd=-0.1")      # another pass finished it while this one was waiting for the worker
        return 200, {"job": {"id": "j1", "status": "running"}}                        # ... and this one's answer is the older one
    m = mt.Matched(call)
    m.sync(db, want, "v")
    m.advance(db, want, "v", lambda e: e)
    m.advance(db, want, "v", lambda e: e)
    assert db.execute("select status, cagr from matched_runs").fetchone()[:] == ("done", 0.1)


def memdb():
    import sqlite3
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(mt.SCHEMA_SQL)
    return db


def test_an_unreadable_manifest_or_a_worker_that_will_not_say_leaves_the_numbers_alone(tmp_path, qworker):
    from mich_api.errors import ApiError
    broken = {"on": False}

    def keys():
        if broken["on"]:
            raise ApiError(503, "options_unavailable", "being rewritten")
        return list(KEYS)
    c = Composer(tmp_path / "composer", WorkerClient(qworker.url, timeout=3), lambda: PERIODS, lambda sym: (700.0, "2023-12-29"), keys)
    settle(c, qworker)
    before = matched(c)
    assert len(before["QQQ"]["2010-2023"]) == 3
    broken["on"] = True                                          # the host pre-run is rewriting manifest.json for a moment
    c.reconcile(force=True)
    assert matched(c) == before
    with c._db() as db:
        assert db.execute("select count(*) from matched_runs").fetchone()[0] == 4
    broken["on"] = False
    c.worker._health = (0.0, None)
    qworker.symbols and qworker.stop()                           # and now the worker does not answer either
    c.reconcile(force=True)
    assert matched(c) == before


def test_a_pass_that_is_already_running_is_not_waited_for_by_a_read(tmp_path, qworker):
    c = make(tmp_path, qworker)
    n = len(qworker.runner.calls)
    with c._matched_lock:                                        # the background loop is in the middle of a pass
        c.reconcile(force=True)
        c.meta_extra()
    assert qworker.runner.calls[n:] == [] and qworker.jobs.stats()["known_jobs"] == 0     # nothing was sent from the request thread


def test_a_worker_that_keeps_answering_500_for_a_job_does_not_starve_the_rest_and_is_given_up_on(monkeypatch):
    monkeypatch.setattr(mt, "SILENT_FOR_S", -1)
    sent = []

    def call(method, path, body=None):
        if method == "GET":
            return 500, {}
        sent.append(body["builtin"])
        return 202, {"job": {"id": f"j{len(sent)}", "status": "queued"}}
    db = memdb()
    m = mt.Matched(call)
    want = [mt.Target(f"S{i}", "QQQ", "2010-2023", "builtin", "2012-01-03", "2023-12-29") for i in range(6)]
    m.sync(db, want, "v")
    for _ in range(12):
        m.advance(db, want, "v", lambda e: e)
    assert set(sent) == {f"S{i}" for i in range(6)}              # all six were sent, not only the first three
    assert {r["status"] for r in db.execute("select status from matched_runs")} <= {"failed", "queued", "pending"}
    assert db.execute("select count(*) from matched_runs where error like '%could not report%'").fetchone()[0] >= 3


def test_a_worker_that_answers_500_to_a_new_job_is_waited_for_not_counted_against_the_run():
    db = memdb()
    m = mt.Matched(lambda method, path, body=None: (503, {"error": {"message": "starting"}}))
    want = [mt.Target("S0", "QQQ", "2010-2023", "builtin", "2012-01-03", "2023-12-29")]
    m.sync(db, want, "v")
    for _ in range(5):
        m.advance(db, want, "v", lambda e: e)
    assert db.execute("select status, attempts from matched_runs").fetchone()[:] == ("pending", 0)


def test_a_failed_run_waiting_for_its_next_try_still_counts_as_pending():
    db = memdb()
    m = mt.Matched(lambda *a, **k: (202, {}))
    want = [mt.Target("S0", "QQQ", "2010-2023", "builtin", "2012-01-03", "2023-12-29")]
    m.sync(db, want, "v")
    db.execute("update matched_runs set status='failed', attempts=1")
    assert m.pending(db) == 1
    db.execute("update matched_runs set attempts=?", (mt.MAX_ATTEMPTS,))
    assert m.pending(db) == 0


def test_a_saved_strategy_s_numbers_count_only_for_the_spec_they_were_run_for():
    db = memdb()
    m = mt.Matched(lambda *a, **k: (202, {}))
    want = [mt.Target("MINE_AAAAAAAA", "QQQ", "2010-2023", "hashA", "2012-01-03", "2023-12-29", {}), mt.Target("MINE_BBBBBBBB", "QQQ", "2010-2023", "hashB", "2012-01-03", "2023-12-29", {}),
            mt.Target("TREND_PUT_SPREAD", "QQQ", "2010-2023", "builtin", "2012-01-03", "2023-12-29")]
    m.sync(db, want, "v")
    db.execute("update matched_runs set status='done', cagr=0.1, max_dd=-0.1")
    got = m.summary(db, {"MINE_AAAAAAAA": "hashA_NEW"})       # A was overwritten since; B was deleted
    assert set(got["QQQ"]["2010-2023"]) == {"TREND_PUT_SPREAD"}
    assert set(m.summary(db, {"MINE_AAAAAAAA": "hashA", "MINE_BBBBBBBB": "hashB"})["QQQ"]["2010-2023"]) == {"MINE_AAAAAAAA", "MINE_BBBBBBBB", "TREND_PUT_SPREAD"}


def test_meta_says_how_many_window_runs_are_still_going(tmp_path, qworker):
    gate = qworker.runner.gate = threading.Event()
    c = make(tmp_path, qworker)
    try:
        c.reconcile(force=True)
        assert c.meta_extra()["matched_pending"] == 4
    finally:
        gate.set()
    settle(c, qworker)
    assert c.meta_extra()["matched_pending"] == 0


# ---- through the API -----------------------------------------------------------------------------------------------------------------------
def test_the_built_in_list_is_the_one_the_pre_run_script_runs():
    from mich_composer import builtins
    from scripts import run_options as ro
    assert builtins.BUILTINS == ro.STRATEGIES and builtins.BENCHMARK_CLASS == ro.BENCHMARK_CLASS


def test_the_app_keeps_the_window_runs_going_without_anyone_reading(settings, tmp_path, access, key, monkeypatch):
    """The app's own Composer is driven by a background loop: after a deploy the picker fills in although nobody has the page open."""
    import dataclasses
    from fastapi.testclient import TestClient
    from mich_api import main as app_main
    from mich_api.access import Verifier
    from ..options_kit import build
    from .access_kit import Certs, Clock
    monkeypatch.setattr(app_main, "DRIVE_EVERY_S", 0.1)
    w = Worker(tmp_path, symbols={**SYMS, "QQQ": {"first": "2010-03-01", "last": "2023-12-29", "sessions": 3000}})
    try:
        results = tmp_path / "options-results"
        build(results)
        cfg = dataclasses.replace(settings, options_dir=results, access=access, composer_dir=tmp_path / "composer", worker_url=w.url)
        with TestClient(app_main.create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))):
            wait(lambda: {n for n, _, _ in w.runner.calls} == set(KEYS), timeout=20)     # no request was made: the loop sent them
    finally:
        w.stop()


def test_meta_carries_the_matched_numbers_for_the_built_ins_the_manifest_lists(settings, tmp_path, access, key, H):
    """No injected Composer: the app wires the built-in keys from the manifest itself. (The kit's 2010-2015 period is short, so QQQ starts in March 2010 here.)"""
    import dataclasses
    from fastapi.testclient import TestClient
    from mich_api.access import Verifier
    from mich_api.main import create_app
    from ..options_kit import build
    from .access_kit import Certs, Clock
    w = Worker(tmp_path, symbols={**SYMS, "QQQ": {"first": "2010-03-01", "last": "2023-12-29", "sessions": 3000}})
    try:
        results = tmp_path / "options-results"
        build(results)
        cfg = dataclasses.replace(settings, options_dir=results, access=access, composer_dir=tmp_path / "composer", worker_url=w.url)
        with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
            def got():
                m = c.get("/api/options/meta", headers=H()).json()
                return m if m.get("matched", {}).get("QQQ", {}).get("2010-2015", {}).get("SPY_BUY_HOLD") else None
            m = wait(got, timeout=20)
            assert set(m["matched"]) == {"QQQ"} and set(m["matched"]["QQQ"]) == {"2010-2015"}     # 2020 does not relabel
            assert set(m["matched"]["QQQ"]["2010-2015"]) == {"SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD", "SPY_BUY_HOLD"}
            assert set(m["summary"]["2010-2015"]) >= {"SPY_30D_95_110_COLLAR", "SPY_BUY_HOLD"}   # the ordinary numbers are untouched
    finally:
        w.stop()
