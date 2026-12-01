"""The daily MICH data update: `uv run python -m mich_daily` (from histdata/daily).

Runs three steps, each a command of its own project (they stay independently runnable), and writes one status file:

  universe  `mich_universe refresh`  listings / delistings, ~2.5 min. A failure here is a warning (it is metadata; tomorrow retries).
  bars      `mich_bars update`       new sessions into adjustment=raw and all, corporate actions, flags. The part that matters.
  sp500     `mich_sp500 update`      membership tables through the new date, pending changes, Wikipedia cross-check.

Exit code 0 = data is current (possibly with warnings), 1 = a real failure (bars or membership failed, or the universe has
not refreshed for UNIVERSE_MAX_FAILURES days). One summary line goes to the log and stdout. Nothing is scheduled here.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import logging.handlers
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HISTDATA = REPO / "histdata"
UNIVERSE_MAX_FAILURES = 5     # consecutive daily universe failures before the run counts as failed
MAX_WARNINGS = 30

log = logging.getLogger("mich_daily")


@dataclass(frozen=True)
class Step:
    name: str
    project: str
    module: str
    args: tuple[str, ...]
    soft: bool          # a failure is a warning, not a failed run
    timeout: int        # seconds


STEPS = (
    Step("universe", "universe", "mich_universe", ("refresh",), True, 30 * 60),
    Step("bars", "bars", "mich_bars", ("update",), False, 3 * 3600),
    Step("sp500", "sp500", "mich_sp500", ("update",), False, 20 * 60),
)


def data_root() -> Path:
    return Path(os.environ.get("MICH_ROOT", Path.home() / "data" / "mich"))


def status_dir() -> Path:
    return Path(os.environ.get("MICH_STATUS_DIR", data_root() / "status"))


def status_path() -> Path:
    return status_dir() / "daily_update.json"


def log_path() -> Path:
    return Path(os.environ.get("MICH_DATA_DIR", data_root() / "nasdaq")) / "logs" / "daily_update.log"


def uv_bin() -> str:
    return shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")


def command(step: Step, result_file: Path, extra: tuple[str, ...] = ()) -> list[str]:
    return [uv_bin(), "run", "--frozen", "--project", str(HISTDATA / step.project), "python", "-m", step.module, *step.args,
            "--result-file", str(result_file), *extra]


def run_step(step: Step, extra: tuple[str, ...] = ()) -> dict:
    """Run one step as a subprocess, stream its output into the log, return {ok, seconds, result, error}. The step writes its
    result as JSON to a file we delete first, so yesterday's result can never be mistaken for today's."""
    rf = status_dir() / "steps" / f"{step.name}.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    rf.unlink(missing_ok=True)
    t0 = time.monotonic()
    tail: list[str] = []
    try:
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # each step uses its own project's environment
        p = subprocess.Popen(command(step, rf, extra), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                             cwd=HISTDATA / step.project, start_new_session=True)
    except OSError as e:
        return {"ok": False, "seconds": 0.0, "result": None, "error": f"cannot start: {e}"}
    def kill_group() -> None:  # `uv run` starts python as a child: killing only uv would leave python holding the pipe open
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    timer = threading.Timer(step.timeout, kill_group)
    timer.start()
    try:
        for line in p.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            log.info("[%s] %s", step.name, line)
            tail = (tail + [line])[-5:]
        rc = p.wait()
    finally:
        timer.cancel()
    seconds = round(time.monotonic() - t0, 1)
    result = None
    if rf.exists():
        try:
            result = json.loads(rf.read_text())
        except ValueError:
            pass
    if seconds >= step.timeout:
        return {"ok": False, "seconds": seconds, "result": result, "error": f"timed out after {step.timeout}s"}
    ok = rc == 0 and bool(result and result.get("ok", True))
    err = None if ok else ((result or {}).get("error") or "; ".join((result or {}).get("problems", [])[:3]) or f"exit code {rc}: {' | '.join(tail[-2:])}")
    return {"ok": ok, "seconds": seconds, "result": result, "error": err}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_previous() -> dict:
    try:
        return json.loads(status_path().read_text())
    except (OSError, ValueError):
        return {}


def write_status(st: dict) -> None:
    p = status_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}")
    tmp.write_text(json.dumps(st, indent=1, sort_keys=False, default=str) + "\n")
    tmp.replace(p)


def summarise(name: str, r: dict) -> dict:
    """The few numbers of a step's result worth keeping in the status file."""
    res = r.get("result") or {}
    base = {"ok": r["ok"], "seconds": r["seconds"]}
    if not r["ok"]:
        base["error"] = r.get("error")
    if name == "universe":
        keep = ("universe_changed", "latest_snapshot", "n_new_symbols", "new_symbols", "n_newly_delisted", "newly_delisted")
    elif name == "bars":
        keep = ("last_date", "expected_last_session", "sessions_behind", "sessions", "rows_added", "symbols_requested", "all_repull", "actions", "flag_counts", "info", "api")
    else:
        keep = ("as_of", "bars_last_session", "changed", "members_on_last_session", "pending_applied", "pending_waiting", "wikipedia")
    base.update({k: res[k] for k in keep if k in res})
    return base


def run_all(*, steps: tuple[Step, ...] = STEPS, runner=run_step, only: set[str] | None = None, bars_args: tuple[str, ...] = (),
            sp500_args: tuple[str, ...] = (), write: bool = True) -> tuple[int, dict]:
    t0 = time.monotonic()
    prev = load_previous()
    st: dict = {"state": "ok", "started_utc": _now(), "warnings": [], "errors": [], "steps": {}}
    extras = {"bars": bars_args, "sp500": sp500_args}
    failed = False
    for step in steps:
        if only and step.name not in only:
            continue
        if failed and step.name == "sp500":
            st["steps"][step.name] = {"ok": None, "skipped": "bars failed"}
            continue
        log.info("step %s starting", step.name)
        r = runner(step, extras.get(step.name, ()))
        st["steps"][step.name] = summarise(step.name, r)
        res = r.get("result") or {}
        st["warnings"] += [f"{step.name}: {w}" for w in res.get("warnings", [])]
        if not r["ok"]:
            msg = f"{step.name} failed: {r.get('error')}"
            if step.soft:
                st["warnings"].append(msg)
            else:
                st["errors"].append(msg)
                failed = True
        log.info("step %s %s in %.0fs", step.name, "ok" if r["ok"] else "FAILED", r["seconds"])

    uni = st["steps"].get("universe", {})
    if uni and uni.get("ok") is False:
        same_day = prev.get("universe_last_failure_day") == st["started_utc"][:10]   # reruns on one day count once
        st["universe_failures"] = prev.get("universe_failures", 0) + (0 if same_day else 1)
        st["universe_last_failure_day"] = st["started_utc"][:10]
        if st["universe_failures"] >= UNIVERSE_MAX_FAILURES:
            st["errors"].append(f"universe refresh has failed {st['universe_failures']} days in a row")
    elif uni:
        st["universe_failures"] = 0
    else:
        st["universe_failures"] = prev.get("universe_failures", 0)

    bars = (st["steps"].get("bars") or {})
    sp = (st["steps"].get("sp500") or {})
    st["last_date"] = bars.get("last_date") or prev.get("last_date")
    st["expected_last_session"] = bars.get("expected_last_session") or prev.get("expected_last_session")
    st["sessions_added"] = bars.get("sessions", [])
    st["rows_added"] = bars.get("rows_added", {"raw": 0, "all": 0})
    # a failed bars step cannot say how far behind it is: unknown (None) rather than yesterday's number
    st["sessions_behind"] = bars["sessions_behind"] if "sessions_behind" in bars else (None if bars and not bars.get("ok") else prev.get("sessions_behind"))
    st["membership_as_of"] = sp.get("as_of")
    st["state"] = "failed" if st["errors"] else ("warn" if st["warnings"] else "ok")
    st["warnings"] = st["warnings"][:MAX_WARNINGS]
    st["finished_utc"] = _now()
    st["duration_s"] = round(time.monotonic() - t0, 1)
    st["last_success_utc"] = st["finished_utc"] if st["state"] != "failed" else prev.get("last_success_utc")
    st["monitor_hint"] = "alert if state == 'failed', or sessions_behind > 2, or finished_utc is older than 36 h"
    if write:
        write_status(st)
    log.info(summary_line(st))
    return (1 if st["state"] == "failed" else 0), st


def summary_line(st: dict) -> str:
    rows = st.get("rows_added") or {}
    uni = st["steps"].get("universe") or {}
    sp = st["steps"].get("sp500") or {}
    u = "skipped" if not uni else ("ok" if uni.get("ok") else "FAILED")
    return (f"MICH daily {st['state'].upper()}: last_date={st.get('last_date')} sessions_added={len(st.get('sessions_added') or [])} "
            f"rows_added raw={rows.get('raw', 0)} all={rows.get('all', 0)} universe={u} "
            f"members={sp.get('members_on_last_session')} warnings={len(st['warnings'])} errors={len(st['errors'])} in {st['duration_s']:.0f}s"
            + (f" ERROR: {'; '.join(st['errors'])}" if st["errors"] else ""))


def setup_logging(to_file: bool = True) -> None:
    root = logging.getLogger("mich_daily")
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if to_file:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(p, maxBytes=5_000_000, backupCount=5))
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_daily", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma list of steps to run: universe,bars,sp500")
    ap.add_argument("--today", help="pretend today is YYYY-MM-DD (New York) for bars and the membership build")
    ap.add_argument("--dry-run", action="store_true", help="bars only: show the window and pending actions, write nothing")
    ap.add_argument("--force", action="store_true", help="bars: accept a session with few bars")
    a = ap.parse_args(argv)
    names = {s.name for s in STEPS}
    only = set(a.only.split(",")) if a.only else None
    if only and not only <= names:
        ap.error(f"--only: unknown step(s) {sorted(only - names)}; choose from {sorted(names)}")
    if a.dry_run and only and only != {"bars"}:
        ap.error("--dry-run only exists for the bars step (use --only bars)")
    setup_logging()
    status_dir().mkdir(parents=True, exist_ok=True)
    with open(status_dir() / "daily.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.warning("MICH daily: another run holds the lock, nothing done")
            return 0
        bars_args = tuple(x for flag, on in (("--dry-run", a.dry_run), ("--force", a.force)) if on for x in (flag,)) + (("--today", a.today) if a.today else ())
        sp_args = ("--as-of", a.today) if a.today else ()
        only = only or ({"bars"} if a.dry_run else None)
        try:
            code, _ = run_all(only=only, bars_args=bars_args, sp500_args=sp_args, write=not a.dry_run)
        except Exception as e:  # noqa: BLE001 - the monitor must see a failure, not yesterday's ok
            log.exception("MICH daily crashed")
            if not a.dry_run:
                prev = load_previous()
                write_status({**prev, "state": "failed", "errors": [f"orchestrator crashed: {type(e).__name__}: {e}"], "finished_utc": _now(),
                              "sessions_behind": None})
            return 1
    return code
