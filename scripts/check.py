#!/usr/bin/env python3
"""One check command for MICH. Use it through `just check` / `just check-full` (see the justfile).

    python3 scripts/check.py quick [area ...]     fast tests, for use while building
    python3 scripts/check.py full  [area ...]     everything that should pass before handover

Areas: api, web, worker, paper, histdata (default: all five). Standard library only.

How it works: each area is a list of jobs (pytest runs, vitest, tsc, next build). Big pytest suites are split into
"shards" (groups of test files) that run as separate processes at the same time; one catch-all shard runs every file
not named in a shard, so a new test file is never missed. Areas run in parallel, one failing area never hides the
others, and the output is only a summary unless something failed. Why this shape: docs/decisions.md > One check command.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
QUICK_TIMEOUT, FULL_TIMEOUT = 900, 2700  # seconds per job; a hung job is killed (its own process group only)

# ---------------------------------------------------------------------------------------------------------------
# What is in each area. Times are measured on this machine (8 cores), one suite on its own.
# `slow` = paths or node ids that `quick` leaves out (a prefix match, like pytest's --deselect). Nothing is skipped
# inside the tests themselves: `full` runs all of them.
# ---------------------------------------------------------------------------------------------------------------
PYTEST = ["uv", "run", "--frozen", "--offline", "pytest", "-q", "-p", "no:cacheprovider", "-rfEs", "--tb=short"]
REST = None  # the catch-all shard: every test not named in another shard

AREAS = {
    "api": {
        "dir": "api",
        "shards": [  # ~150 s as one process
            ["tests/api/test_composer_api.py"],  # 44 tests that start a real worker server (~80 s)
            ["tests/api/test_options_api.py", "tests/api/test_paper_api.py", "tests/api/test_sentiment_api.py", "tests/api/test_examples.py"],
            REST,
        ],
        # Runs alone, after everything else has finished: two of its tests time themselves (a 3 s and a 1 s limit) and
        # failed when the machine was busy with the other jobs. Real files in ~/data/mich, ~30 s.
        "quiet": ["tests/api/test_real_data.py"],
        "slow": [
            "tests/api/test_real_data.py",
            "tests/api/test_composer_api.py::test_at_most_fifty_saved",
            "tests/api/test_composer_api.py::test_a_worker_that_forgot_a_job_gets_it_again",
            "tests/api/test_composer_api.py::test_save_overwrites_by_id",
            "tests/api/test_composer_api.py::test_pre_runs_wait_for_a_worker_that_comes_back",
            "tests/api/test_composer_api.py::test_a_version_1_strategy_saved_before_qqq_still_loads_runs_and_is_never_rewritten",
            "tests/api/test_composer_api.py::test_a_result_the_worker_lost_is_run_again",
            "tests/api/test_composer_api.py::test_a_saved_qqq_strategy_prefills_the_standard_periods_clipped_to_its_data",
            "tests/api/test_paper_api.py::test_commands_are_rate_limited",
        ],
        "left_out": "the real-data tests (test_real_data.py) and 8 tests that take over 3 s each (composer worker round trips, rate limit)",
    },
    "web": {"dir": "web", "left_out": "the production build (`next build`)"},
    "worker": {
        "dir": "worker",
        "shards": [  # ~14 min as one process
            ["tests/test_gate.py::test_full_period_is_exact"],  # real SPY data, ~3 min
            ["tests/test_gate.py::test_other_standard_periods_within_tolerance"],  # real SPY data, ~2.5 min
            ["tests/test_gate_b.py"],  # real QQQ data, ~1.5 min
            ["tests/test_compiler.py"],  # ~2.5 min
            ["tests/test_underlying.py"],  # ~1.8 min
            REST,
        ],
        "slow": [
            "tests/test_gate.py::test_full_period_is_exact",
            "tests/test_gate.py::test_other_standard_periods_within_tolerance",
            "tests/test_gate.py::test_the_benchmark_for_spy_is_citronixs_spy_buy_and_hold_every_day_of_the_real_data",
            "tests/test_gate_b.py",
            # heavy backtests, 5 s to 28 s each
            "tests/test_underlying.py::test_a_template_on_qqq_gives_the_same_numbers_as_on_spy_when_the_symbols_pay_the_same_dividends",
            "tests/test_underlying.py::test_a_short_call_in_the_money_before_an_ex_date_is_assigned_early_on_qqq_as_on_spy",
            "tests/test_underlying.py::test_the_mixins_early_assignment_is_citronixs_own_on_spy_where_assignments_really_happen",
            "tests/test_compiler.py::test_template_equals_its_builtin_on_a_synthetic_chain",
            "tests/test_compiler.py::test_a_one_sided_market_is_bought_at_the_ask_not_at_half_of_it",
            "tests/test_compiler.py::test_a_zero_core_with_cash_only_earns_the_rate",
            "tests/test_compiler.py::test_all_legs_share_one_expiry_and_settle_together",
            "tests/test_compiler.py::test_iv_condition_uses_the_chains_atm_iv",
            "tests/test_compiler.py::test_sma_condition_waits_for_history_and_for_the_trend",
            "tests/test_compiler.py::test_legs_roll_when_they_expire_and_settle_in_cash",
            "tests/test_compiler.py::test_a_cycle_that_cannot_fill_is_skipped_until_its_expiry",
            "tests/test_compiler.py::test_use_last_or_zero_sells_it_at_about_half_the_ask",
            "tests/test_symbols.py::test_a_bad_qqq_folder_is_reported_and_leaves_spy_alone",
            "tests/test_symbols.py::test_the_child_reports_each_symbols_bounds_and_keeps_spys_top_level_keys",
            "tests/test_symbols.py::test_synthetic_2024_data_is_not_served_as_qqq_and_spy_keeps_running",
            "tests/test_symbols.py::test_a_qqq_folder_adds_qqq_with_the_shared_rates_the_real_dividends_and_its_own_bounds",
            "tests/test_symbols.py::test_a_job_for_a_symbol_the_worker_has_no_data_for_is_an_error_not_spy",
            "tests/test_symbols.py::test_data_that_starts_before_the_dividend_series_is_not_served",
            "tests/test_runner.py::test_a_job_runs_in_the_child_and_comes_back_in_the_result_shape",
            "tests/test_runner.py::test_a_timeout_kills_the_child_and_the_next_job_starts_a_new_one",
            "tests/test_runner.py::test_the_service_end_to_end_with_a_cache",
            "tests/test_runner.py::test_a_builtin_over_a_standard_period_is_exactly_what_the_pre_run_script_published",
        ],
        "left_out": "the real-data gates (test_gate.py, test_gate_b.py: composed strategies equal citronix's own, to the cent) and about 25 heavy backtests of 5 s or more",
    },
    "paper": {
        "dir": "paper",
        "shards": [  # ~150 s as one process
            ["tests/test_fuzz_runs.py"],  # 151 seeded sequences, ~50 s
            ["tests/test_fuzz_review3.py"],  # 120 seeded sequences, ~50 s
            ["tests/test_service.py"],  # ~30 s
            REST,
        ],
        "slow": ["tests/test_fuzz_runs.py", "tests/test_fuzz_review3.py"],
        "left_out": "the two seeded fuzz files (test_fuzz_runs.py, test_fuzz_review3.py: 271 sequences, about 100 s) and scripts/e2e.py",
    },
}
AREAS["histdata"] = {  # offline tools that built the data: one uv project each, all quick, none needs the network
    "dir": "histdata",
    "left_out": "",
}
FULL_NOT_RUN = {
    "paper": "paper/scripts/e2e.py is NOT run: it needs the market open (10:00-15:00 ET) and a flat real paper account. Run it by hand when the trader changes.",
}


# ---------------------------------------------------------------------------------------------------------------
# Prerequisites: a missing one is reported with its fix, and the area is not counted as a pass.
# ---------------------------------------------------------------------------------------------------------------
def _pin_problem(area):
    """The vendored citronix must be the commit in CITRONIX_COMMIT (build.sh --vendor writes both)."""
    base = ROOT / area
    fix = f"{area}/build.sh --vendor && cd {area} && uv sync --frozen --python 3.12"
    vend = base / "vendor/citronix/COMMIT"
    if not vend.is_file():
        return [(f"{area}/vendor/citronix is missing", fix)]
    pin = (base / "CITRONIX_COMMIT").read_text().strip()
    if vend.read_text().strip() != pin:
        return [(f"{area}/vendor/citronix is not at the pinned commit {pin[:10]}", fix)]
    return []


def _fixtures_dir():
    for c in (os.environ.get("CITRONIX_FIXTURES", ""), str(HOME / "code/MikeEstMXM/citronix-f1/options_backtester/fixtures")):
        if c and (Path(c) / "options_data/SPY").is_dir() and (Path(c) / "DGS3MO.csv").is_file():
            return Path(c)
    return None


def histdata_tools():
    return sorted(p.parent.name for p in (ROOT / "histdata").glob("*/pyproject.toml") if (p.parent / "tests").is_dir())


def prerequisites(area, mode):
    out = []
    if area == "histdata":
        return [(f"histdata/{t}/.venv is missing", f"cd histdata/{t} && uv sync --frozen")
                for t in histdata_tools() if not (ROOT / "histdata" / t / ".venv/bin/python").exists()]
    if area == "web":
        if not (ROOT / "web/node_modules/.bin/vitest").exists():
            out.append(("web/node_modules is missing", "cd web && npm ci"))
        return out
    if not (ROOT / area / ".venv/bin/python").exists():
        py = "" if area == "api" else " --python 3.12"
        out.append((f"{area}/.venv is missing", f"cd {area} && uv sync --frozen{py}"))
    if area in ("worker", "paper"):
        out += _pin_problem(area)
    if area == "worker" and _fixtures_dir() is None:  # most worker tests (even the quick ones) read citronix's data
        out.append(("citronix's fixtures/ (options_data/SPY and DGS3MO.csv) not found",
                    "set CITRONIX_FIXTURES=<citronix-f1>/options_backtester/fixtures"))
    if mode == "full" and area == "api":
        data = Path(os.environ.get("MICH_REAL_DATA", HOME / "data/mich/nasdaq"))
        index = Path(os.environ.get("MICH_REAL_INDEX", HOME / "data/mich/sp500"))
        if not (data / "bars/calendar.parquet").exists():
            out.append((f"real bars not found at {data}", "restore ~/data/mich/nasdaq (histdata/bars, `just` cannot build it); or set MICH_REAL_DATA"))
        if not (index / "index_membership_spans.parquet").exists():
            out.append((f"S&P 500 tables not found at {index}", "cd histdata/sp500 && uv run python -m mich_sp500 build; or set MICH_REAL_INDEX"))
    if mode == "full" and area == "worker":
        qqq = [os.environ.get("MICH_OPTIONS_DIR", ""), str(HOME / "data/mich/options")]
        if not any(c and (Path(c) / "QQQ").is_dir() for c in qqq):
            out.append(("real QQQ options data not found at ~/data/mich/options/QQQ",
                        "worker/scripts/ingest_optionsdx.py (see worker/README.md); or set MICH_OPTIONS_DIR"))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------------------------------------------
class Job:
    def __init__(self, area, label, argv, cwd, kind):
        self.area, self.label, self.argv, self.cwd, self.kind = area, label, argv, cwd, kind
        self.log = None
        self.rc = None
        self.secs = 0.0
        self.timed_out = False


def quiet_jobs(area, mode):
    """Jobs that must not share the machine with anything else (timing tests). Full only."""
    spec = AREAS[area]
    if mode != "full" or not spec.get("quiet"):
        return []
    return [Job(area, "quiet: " + Path(spec["quiet"][0]).stem, PYTEST + list(spec["quiet"]), ROOT / spec["dir"], "pytest")]


def pytest_jobs(area, spec, mode):
    shards, slow = spec["shards"], spec["slow"] if mode == "quick" else []
    named = [p for s in shards if s for p in s] + list(spec.get("quiet", []))
    jobs = []
    for i, shard in enumerate(shards):
        if shard is REST:
            args = [f"--deselect={p}" for p in named]
            label = "rest"
        else:
            if mode == "quick" and all(any(p == s or p.startswith(s + "::") for s in slow) for p in shard):
                continue  # this whole shard is left out of quick
            args = list(shard)
            label = Path(shard[0]).stem.replace("test_", "") + ("+" if len(shard) > 1 else "")
            if "::" in shard[0]:
                label = shard[0].split("::")[-1][:30]
        args += [f"--deselect={s}" for s in slow]
        jobs.append(Job(area, label, PYTEST + args, ROOT / spec["dir"], "pytest"))
    return jobs


def web_stages(mode):
    base = ROOT / "web"
    stage1 = [Job("web", "tests", ["npm", "test", "--silent"], base, "vitest"),
              Job("web", "typecheck", ["npm", "run", "typecheck", "--silent"], base, "plain")]
    stages = [stage1]
    if mode == "full":  # after the type check: both write a tsbuildinfo file (`web/tsconfig.tsbuildinfo`, `tsconfig.tests.tsbuildinfo`)
        stages.append([Job("web", "build", ["npm", "run", "build", "--silent"], base, "plain")])
    return stages


def stages_for(area, mode):
    if area == "web":
        return web_stages(mode)
    if area == "histdata":
        return [[Job("histdata", t, PYTEST, ROOT / "histdata" / t, "pytest") for t in histdata_tools()]]
    return [pytest_jobs(area, AREAS[area], mode)]


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
RUNNING = []  # (Popen) started by this script, so Ctrl-C can stop exactly these
LOCK = threading.Lock()


def run_job(job, logdir, timeout):
    job.log = logdir / f"{job.area}-{re.sub(r'[^a-z0-9]+', '_', job.label.lower())}.log"
    env = dict(os.environ, NO_COLOR="1", FORCE_COLOR="0", PYTHONUNBUFFERED="1", CI="1")
    start = time.time()
    with open(job.log, "w") as fh:
        p = subprocess.Popen(job.argv, cwd=job.cwd, stdout=fh, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        with LOCK:
            RUNNING.append(p)
        try:
            job.rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            job.timed_out = True
            _kill(p)
            job.rc = -9
        finally:
            with LOCK:
                RUNNING.remove(p)
    job.secs = time.time() - start


def _kill(p):
    try:
        os.killpg(p.pid, signal.SIGTERM)  # the job's own process group, nothing else
        p.wait(timeout=10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def read(job):
    return ANSI.sub("", job.log.read_text(errors="replace")) if job.log and job.log.exists() else ""


COUNT = re.compile(r"(\d+) (failed|passed|skipped|errors?|xfailed|xpassed|todo)")


def parse(job):
    """-> dict(counts, skips[(n, reason)], ok_summary: bool). Counts are only read from a final summary line."""
    text = read(job)
    counts, skips, found = {}, [], False
    if job.kind == "pytest":
        for line in text.splitlines():
            if re.search(r"\bin [\d.]+s\b", line) and COUNT.search(line):
                counts, found = {k.rstrip("s") if k.startswith("error") else k: int(n) for n, k in COUNT.findall(line)}, True
        for m in re.finditer(r"^SKIPPED \[(\d+)\] (.*?): (.*)$", text, re.M):
            skips.append((int(m.group(1)), m.group(3).strip()))
    elif job.kind == "vitest":
        for line in text.splitlines():
            if re.match(r"\s*Tests\s", line):
                counts, found = {k: int(n) for n, k in COUNT.findall(line)}, True
    return {"counts": counts, "skips": skips, "found": found}


def job_ok(job, info):
    if job.rc != 0 or job.timed_out:
        return False
    if job.kind in ("pytest", "vitest"):
        return info["found"] and not info["counts"].get("failed") and not info["counts"].get("error") and sum(
            info["counts"].get(k, 0) for k in ("passed",)) > 0
    return True


def failure_detail(job, maxlines=60):
    text = read(job)
    lines = text.splitlines()
    out = []
    if job.timed_out:
        out.append(f"timed out and was stopped; last output:")
    if job.kind == "pytest":
        names = [l for l in lines if re.match(r"^(FAILED|ERROR) ", l)]
        out += names[:25]
        for i, l in enumerate(lines):
            if re.match(r"^=+ (FAILURES|ERRORS) =+$", l):
                out += ["", *lines[i:i + maxlines]]
                break
        else:
            if not names:
                out += lines[-maxlines:]
    elif job.kind == "vitest":
        keep = [i for i, l in enumerate(lines) if "FAIL" in l or "AssertionError" in l or "Error:" in l]
        out += (lines[keep[0]:keep[0] + maxlines] if keep else lines[-maxlines:])
    else:
        out += lines[-maxlines:]
    return out


# ---------------------------------------------------------------------------------------------------------------
# One area: stages in order, jobs inside a stage at the same time
# ---------------------------------------------------------------------------------------------------------------
def fmt_secs(s):
    s = int(round(s))
    return f"{s}s" if s < 60 else f"{s // 60}m{s % 60:02d}s"


def tally(res, jobs, mode, acc):
    """Fold finished jobs into the area's result."""
    for j in jobs:
        info = parse(j)
        c = info["counts"]
        acc["passed"] += c.get("passed", 0)
        acc["failed"] += c.get("failed", 0) + c.get("error", 0)
        acc["skipped"] += c.get("skipped", 0)
        acc["skips"] += info["skips"]
        if not job_ok(j, info):
            res["status"] = "fail"
            res["detail"].append((j, failure_detail(j)))
        if j.kind == "plain":
            acc["extras"].append(f"{j.label} ok" if job_ok(j, info) else f"{j.label} FAILED")


def finish(res, mode, acc):
    if mode == "full" and acc["skipped"] and res["status"] == "pass":
        res["status"] = "fail"  # a skip in the full run means something it should check was not checked
        res["problems"] = [(f"{acc['skipped']} test(s) were skipped in the full run, so they checked nothing", "see the reasons below")]
    bits = [f"{acc['failed']} failed"] if acc["failed"] else []
    bits.append(f"{acc['passed']} passed")
    if acc["skipped"]:
        bits.append(f"{acc['skipped']} skipped")
    res["tests"] = ", ".join(bits + acc["extras"])
    merged = {}
    for n, r in acc["skips"]:
        merged[r] = merged.get(r, 0) + n
    res["skips"] = sorted(merged.items(), key=lambda x: -x[1])


def run_area(area, mode, logdir, results):
    """Stages in order, the jobs inside a stage at the same time. Fills results[area]; the quiet jobs come later."""
    start = time.time()
    res = {"area": area, "status": "pass", "detail": [], "tests": "", "skips": [], "problems": []}
    acc = {"passed": 0, "failed": 0, "skipped": 0, "skips": [], "extras": []}
    results[area] = res
    missing = prerequisites(area, mode)
    if missing:
        res.update(status="missing", problems=missing, secs=time.time() - start)
        print(f"  {area:<10}MISSING  (a prerequisite is not there)", flush=True)
        return
    timeout = FULL_TIMEOUT if mode == "full" else QUICK_TIMEOUT
    for stage in stages_for(area, mode):
        threads = [threading.Thread(target=run_job, args=(j, logdir, timeout)) for j in stage]
        [t.start() for t in threads]
        [t.join() for t in threads]
        tally(res, stage, mode, acc)
    res["acc"], res["secs"] = acc, time.time() - start
    if not quiet_jobs(area, mode):
        finish(res, mode, acc)
        print(f"  {area:<10}{res['status'].upper():<9}{fmt_secs(res['secs'])}", flush=True)


def run_quiet(area, mode, logdir, results):
    res = results[area]
    if res["status"] == "missing" or not quiet_jobs(area, mode):
        return
    start = time.time()
    jobs = quiet_jobs(area, mode)
    for j in jobs:
        run_job(j, logdir, FULL_TIMEOUT)
    tally(res, jobs, mode, res["acc"])
    res["secs"] += time.time() - start
    finish(res, mode, res["acc"])
    print(f"  {area:<10}{res['status'].upper():<9}{fmt_secs(res['secs'])}  (incl. {fmt_secs(time.time() - start)} alone at the end)", flush=True)


def main(argv):
    if not argv or argv[0] not in ("quick", "full"):
        print(__doc__)
        return 2
    mode, wanted = argv[0], argv[1:]
    unknown = [a for a in wanted if a not in AREAS]
    if unknown:
        print(f"unknown area: {', '.join(unknown)}. Areas: {', '.join(AREAS)}")
        return 2
    areas = wanted or list(AREAS)
    logdir = Path(tempfile.mkdtemp(prefix="mich-check-", dir=os.environ.get("TMPDIR") or None))
    print(f"MICH {mode} check: {', '.join(areas)} (running at the same time; logs in {logdir})", flush=True)
    t0 = time.time()
    results = {}
    threads = [threading.Thread(target=run_area, args=(a, mode, logdir, results)) for a in areas]
    try:
        [t.start() for t in threads]
        [t.join() for t in threads]
        for a in areas:  # timing tests, alone on the machine
            run_quiet(a, mode, logdir, results)
    except KeyboardInterrupt:
        with LOCK:
            for p in list(RUNNING):
                _kill(p)
        print("\ninterrupted; stopped the jobs this script started")
        return 130
    total = time.time() - t0

    bad = [a for a in areas if results[a]["status"] != "pass"]
    for a in areas:  # detail for failures only
        r = results[a]
        if r["status"] == "pass":
            continue
        print(f"\n=== {a}: {r['status'].upper()} " + "=" * 50)
        for msg, fix in r["problems"]:
            print(f"  {'missing prerequisite' if r['status'] == 'missing' else 'problem'}: {msg}\n  fix: {fix}")
        for job, lines in r["detail"]:
            print(f"  --- {job.label} (exit {job.rc}; full log {job.log})")
            print("\n".join("  " + l for l in lines))
        if mode == "full" and r["skips"]:
            for reason, n in r["skips"]:
                print(f"  skipped x{n}: {reason}")

    print("\n" + "-" * 64)
    print(f"{'area':<10}{'result':<9}{'tests':<44}{'time'}")
    for a in areas:
        r = results[a]
        tests = r["tests"] if r["status"] != "missing" else "not run (see above)"
        print(f"{a:<10}{r['status'].upper():<9}{tests[:42]:<44}{fmt_secs(r['secs'])}")
        if r["status"] == "pass" and r["skips"]:
            for reason, n in r["skips"][:3]:
                print(f"        skipped x{n}: {reason[:90]}")
    if mode == "quick":
        print("left out of quick (run `just check-full`):")
        for a in areas:
            if AREAS[a]["left_out"]:
                print(f"  {a}: {AREAS[a]['left_out']}")
    else:
        for a in areas:
            if a in FULL_NOT_RUN:
                print(FULL_NOT_RUN[a])
    print(f"total {fmt_secs(total)}  ->  " + ("ALL PASSED" if not bad else "FAILED: " + ", ".join(bad)))
    if bad and any(logdir.iterdir()):
        print(f"logs kept: {logdir}")
    else:
        shutil.rmtree(logdir, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
