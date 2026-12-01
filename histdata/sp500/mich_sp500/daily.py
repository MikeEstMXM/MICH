"""Daily refresh of the membership tag: `python -m mich_sp500 update [--as-of D] [--result-file F]`.

Rebuilds both tables through the newest bar and applies announced changes whose effective date has arrived
(`pending_changes.csv`), into a scratch folder first; the live tables are only replaced (file by file, atomically, and only
when their content changed) if validation passes. A build that fails validation leaves yesterday's tables in place and exits 1.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from . import config, drift
from .build import bars_window, build, members_per_session
from .validate import check

NY = ZoneInfo("America/New_York")


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def run(as_of: date | None = None, out: Path | None = None, nasdaq: Path | None = None, wiki_text: str | None = None,
        check_wikipedia: bool = True, **build_kw) -> dict:
    t0 = time.monotonic()
    as_of = as_of or datetime.now(NY).date()
    out, nasdaq = out or config.out_dir(), nasdaq or config.nasdaq_dir()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix="_build") as tmp:
        tmp = Path(tmp)
        info = build(as_of, out=tmp, nasdaq=nasdaq, source=out / "source", **build_kw)
        problems = check(out=tmp, nasdaq=nasdaq)
        res = {"ok": not problems, "problems": problems, "as_of": as_of.isoformat(), "bars_last_session": info["bars_last_session"],
               "daily_rows": info["daily_rows"], "coverage_pct": info["coverage_pct"], "members_per_session": info["members_per_session"],
               "pending_applied": info["pending_applied"], "pending_waiting": info["pending_not_applied"],
               "pending_skipped": info["pending_skipped"], "warnings": []}
        if problems:
            res["warnings"] = problems[:5]
            res["seconds"] = round(time.monotonic() - t0, 1)
            return res  # nothing is published
        changed = []
        for name in (config.SPANS_FILE, config.DAILY_FILE):
            if _sha(tmp / name) != _sha(out / name):
                os.replace(tmp / name, out / name)
                changed.append(name)
        if changed or not (out / config.BUILD_FILE).exists():
            shutil.copyfile(tmp / config.BUILD_FILE, out / config.BUILD_FILE)  # a log of the last build that changed something
        res["changed"] = changed
        spans = pd.read_parquet(out / config.SPANS_FILE)
    sessions, last = bars_window(nasdaq)
    per = members_per_session(spans, sessions)
    res["members_on_last_session"] = int(per.iloc[-1]) if len(per) else None
    if res["pending_waiting"]:
        res["warnings"].append("announced changes waiting for their effective date: " +
                               "; ".join(f"{w['remove']}->{w['add']} on {w['effective_date']}" for w in res["pending_waiting"]))
    if check_wikipedia:
        d = drift.check(spans, as_of, wiki_text)
        res["wikipedia"] = d
        if not d["checked"]:
            res["warnings"].append(f"Wikipedia check skipped: {d['error']}")
        elif d["only_in_wikipedia"] or d["only_in_ours"]:
            res["warnings"].append(
                f"membership differs from Wikipedia: only on Wikipedia {d['only_in_wikipedia']}, only in ours {d['only_in_ours']}; "
                "if this lasts more than 2-3 days, add the change to histdata/sp500/pending_changes.csv (README)")
    res["seconds"] = round(time.monotonic() - t0, 1)
    return res


def main(as_of: date | None, result_file: str | None) -> int:
    try:
        res = run(as_of)
    except Exception as e:  # noqa: BLE001 - the orchestrator needs a result either way
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        _write(res, result_file)
        raise
    _write(res, result_file)
    print(json.dumps({k: res.get(k) for k in ("ok", "as_of", "bars_last_session", "changed", "members_on_last_session", "pending_applied", "warnings", "problems")}, default=str))
    return 0 if res["ok"] else 1


def _write(res: dict, result_file: str | None) -> None:
    if result_file:
        p = Path(result_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, indent=1, default=str) + "\n")
