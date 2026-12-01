"""Orchestrator tests: steps are faked (a runner function), plus one real subprocess round trip with a throwaway project."""
import json
import sys

import pytest

from mich_daily import run as R


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("MICH_STATUS_DIR", str(tmp_path / "status"))
    monkeypatch.setenv("MICH_DATA_DIR", str(tmp_path / "nasdaq"))


def fake(results):
    """runner(step, extra) -> canned result by step name; records calls."""
    calls = []

    def runner(step, extra=()):
        calls.append((step.name, extra))
        return results[step.name]
    runner.calls = calls
    return runner


def ok(result=None, seconds=1.0):
    return {"ok": True, "seconds": seconds, "result": result or {}, "error": None}


def bad(error="boom", seconds=1.0):
    return {"ok": False, "seconds": seconds, "result": None, "error": error}


GOOD = {
    "universe": ok({"universe_changed": True, "n_new_symbols": 2, "n_newly_delisted": 1, "warnings": []}),
    "bars": ok({"last_date": "2026-11-30", "expected_last_session": "2026-11-30", "sessions_behind": 0, "sessions": ["2026-11-30"],
                "rows_added": {"raw": 12873, "all": 12873}, "warnings": []}),
    "sp500": ok({"as_of": "2026-12-01", "members_on_last_session": 503, "changed": ["x"], "warnings": []}),
}


def test_clean_run_is_ok_and_writes_the_status_file():
    code, st = R.run_all(runner=fake(GOOD))
    assert code == 0 and st["state"] == "ok" and st["errors"] == [] and st["warnings"] == []
    on_disk = json.loads(R.status_path().read_text())
    assert on_disk["last_date"] == "2026-11-30" and on_disk["rows_added"] == {"raw": 12873, "all": 12873}
    assert on_disk["sessions_behind"] == 0 and on_disk["steps"]["sp500"]["members_on_last_session"] == 503
    assert on_disk["last_success_utc"] == on_disk["finished_utc"]


def test_warnings_from_steps_are_collected_and_prefixed():
    r = {**GOOD, "bars": ok({**GOOD["bars"]["result"], "warnings": ["1 jump"]})}
    code, st = R.run_all(runner=fake(r))
    assert code == 0 and st["state"] == "warn" and st["warnings"] == ["bars: 1 jump"]


def test_bars_failure_fails_the_run_and_skips_the_membership_build():
    runner = fake({**GOOD, "bars": bad("Alpaca refused")})
    code, st = R.run_all(runner=runner)
    assert code == 1 and st["state"] == "failed" and "bars failed: Alpaca refused" in st["errors"][0]
    assert [c[0] for c in runner.calls] == ["universe", "bars"] and st["steps"]["sp500"]["skipped"]
    assert R.summary_line(st).startswith("MICH daily FAILED")


def test_membership_failure_fails_the_run():
    code, st = R.run_all(runner=fake({**GOOD, "sp500": bad("validation")}))
    assert code == 1 and st["errors"] == ["sp500 failed: validation"]


def test_universe_failure_is_a_warning_until_it_lasts_too_long(monkeypatch):
    day = iter(f"2026-12-{d:02d}T07:00:00+00:00" for d in range(1, 20))
    monkeypatch.setattr(R, "_now", lambda: next(day))   # started_utc and finished_utc each take one: one day per two calls
    r = {**GOOD, "universe": bad("nasdaq down")}
    code, st = R.run_all(runner=fake(r))
    assert code == 0 and st["state"] == "warn" and st["universe_failures"] == 1
    for _ in range(R.UNIVERSE_MAX_FAILURES - 1):
        code, st = R.run_all(runner=fake(r))
    assert code == 1 and any("days in a row" in e for e in st["errors"])
    code, st = R.run_all(runner=fake(GOOD))  # recovers
    assert code == 0 and st["universe_failures"] == 0


def test_reruns_on_one_day_count_as_one_universe_failure(monkeypatch):
    monkeypatch.setattr(R, "_now", lambda: "2026-12-01T07:00:00+00:00")
    for _ in range(R.UNIVERSE_MAX_FAILURES + 2):
        code, st = R.run_all(runner=fake({**GOOD, "universe": bad("nasdaq down")}))
    assert code == 0 and st["universe_failures"] == 1


def test_a_failed_bars_step_reports_sessions_behind_as_unknown():
    R.run_all(runner=fake(GOOD))
    _, st = R.run_all(runner=fake({**GOOD, "bars": bad()}))
    assert st["state"] == "failed" and st["sessions_behind"] is None


def test_unknown_step_name_and_dry_run_on_other_steps_are_refused(capsys):
    for argv in (["--only", "bar"], ["--dry-run", "--only", "sp500"]):
        with pytest.raises(SystemExit) as e:
            R.main(argv)
        assert e.value.code == 2
    assert not R.status_path().exists()


def test_a_crash_inside_the_orchestrator_leaves_a_failed_status_and_exit_1(monkeypatch):
    R.run_all(runner=fake(GOOD))
    monkeypatch.setattr(R, "run_all", lambda **kw: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert R.main([]) == 1
    st = json.loads(R.status_path().read_text())
    assert st["state"] == "failed" and "disk full" in st["errors"][0] and st["last_date"] == "2026-11-30"


def test_a_failed_run_keeps_the_last_good_date_and_success_time():
    R.run_all(runner=fake(GOOD))
    first = json.loads(R.status_path().read_text())
    code, st = R.run_all(runner=fake({**GOOD, "bars": bad()}))
    assert st["last_date"] == "2026-11-30" and st["last_success_utc"] == first["last_success_utc"]


def test_only_and_extra_args_are_passed_through():
    runner = fake(GOOD)
    R.run_all(runner=runner, only={"bars"}, bars_args=("--today", "2026-12-01"))
    assert runner.calls == [("bars", ("--today", "2026-12-01"))]


def test_dry_run_does_not_touch_the_status_file():
    R.run_all(runner=fake(GOOD), write=False)
    assert not R.status_path().exists()


def test_second_run_while_one_is_running_exits_zero_without_doing_anything(monkeypatch):
    import fcntl
    R.status_dir().mkdir(parents=True)
    called = []
    monkeypatch.setattr(R, "run_all", lambda **k: called.append(1) or (0, {}))
    with open(R.status_dir() / "daily.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert R.main([]) == 0
    assert called == []


def test_real_subprocess_round_trip_and_stale_result_is_never_reused(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "fake_step.py").write_text(
        "import json, sys\nrf = sys.argv[sys.argv.index('--result-file') + 1]\n"
        "if 'fail' in sys.argv:\n    sys.exit(3)\n"
        "open(rf, 'w').write(json.dumps({'ok': True, 'last_date': '2026-11-30', 'warnings': ['w']}))\nprint('hello')\n")
    monkeypatch.setattr(R, "command", lambda step, rf, extra=(): [sys.executable, str(proj / "fake_step.py"), "--result-file", str(rf), *extra])
    monkeypatch.setattr(R, "HISTDATA", tmp_path)
    step = R.Step("bars", "proj", "x", (), False, 60)
    r = R.run_step(step)
    assert r["ok"] and r["result"]["last_date"] == "2026-11-30"
    r = R.run_step(step, ("fail",))  # the previous result file must have been deleted
    assert not r["ok"] and r["result"] is None and "exit code 3" in r["error"]


def test_timeout_kills_the_step(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    monkeypatch.setattr(R, "command", lambda step, rf, extra=(): [sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(R, "HISTDATA", tmp_path)
    r = R.run_step(R.Step("bars", "proj", "x", (), False, 1))
    assert not r["ok"] and "timed out" in r["error"]


def test_command_uses_the_project_lock_and_never_prints_secrets():
    cmd = R.command(R.STEPS[1], R.status_dir() / "steps" / "bars.json")
    assert cmd[1:5] == ["run", "--frozen", "--project", str(R.HISTDATA / "bars")] and cmd[-2] == "--result-file"
    assert not any("KEY" in c or "SECRET" in c for c in cmd)


def test_timeout_also_kills_a_grandchild_that_holds_the_pipe(tmp_path, monkeypatch):
    """`uv run python ...` is two processes; killing only the first used to leave the reader blocked until the second ended."""
    import time
    (tmp_path / "proj").mkdir()
    code = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])"
    monkeypatch.setattr(R, "command", lambda step, rf, extra=(): [sys.executable, "-c", code])
    monkeypatch.setattr(R, "HISTDATA", tmp_path)
    t0 = time.monotonic()
    r = R.run_step(R.Step("bars", "proj", "x", (), False, 1))
    assert not r["ok"] and "timed out" in r["error"] and time.monotonic() - t0 < 10
