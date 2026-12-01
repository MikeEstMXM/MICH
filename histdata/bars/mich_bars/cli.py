"""`uv run python -m mich_bars <plan|pull|status|compact|validate|eras>`: the bulk pull's command line."""
from __future__ import annotations

import argparse
import json
import logging
import pathlib
import sys

import pandas as pd

from . import config, symbols
from .client import AlpacaClient
from .pull import Journal, Puller, journal_frames, load_run, main_units, state_dir


def cmd_plan(args) -> int:
    df = symbols.load_or_build(rebuild=args.rebuild)
    batches = symbols.make_batches(df, args.batch_size)
    run = load_run()
    print(f"window {run['start']} -> {run['end']} (feed={run['feed']})")
    print(f"symbols total {len(df):,}; to pull {int(df.pull.sum()):,}; skipped {int((~df.pull).sum()):,} {df[~df.pull].skip_reason.value_counts().to_dict()}")
    print("by origin:", df.origin.value_counts().to_dict())
    print("by tier:", {symbols.TIER_NAMES[t]: int(n) for t, n in df[df.pull].tier.value_counts().sort_index().items()})
    print(f"batches {len(batches)} of up to {args.batch_size} symbols; units (x raw,all) {2 * len(batches)}")
    return 0


def setup_logging() -> None:
    logs = config.data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("mich_bars")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(logs / "bars_pull.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)


def cmd_pull(args) -> int:
    setup_logging()
    df = symbols.load_or_build()
    run = load_run()
    batches = symbols.make_batches(df, args.batch_size)
    if args.limit_batches:
        batches = batches[: args.limit_batches]
    cl = AlpacaClient(source="alpaca_bars")
    p = Puller(cl, run, workers=args.workers)
    res = p.run_all(main_units(batches))
    write_manifests(p.journal)
    logging.getLogger("mich_bars").info("done %s", json.dumps(res))
    return 1 if res.get("fatal") else 0


def write_manifests(journal: Journal, suffix: str = "") -> None:
    units, syms = journal_frames(journal)
    d = config.bars_dir()
    units.to_parquet(d / f"pull_manifest{suffix}.parquet", index=False)
    syms.to_parquet(d / f"bars_manifest{suffix}.parquet", index=False)


def cmd_status(args) -> int:
    """Progress of the main pull: planned vs covered units, rows, symbols with bars, problems. Reads only the journal."""
    df = symbols.load_or_build()
    run = load_run()
    batches = symbols.make_batches(df, args.batch_size)
    j = Journal(state_dir() / "journal.jsonl")
    recs = list(j.latest.values())
    print(f"window {run['start']} -> {run['end']} (feed={run['feed']}); {len(batches)} batches x raw,all = {2 * len(batches)} units")
    print("journal statuses:", pd.Series([r["status"] for r in recs]).value_counts().to_dict() if recs else {})
    for adj in ("raw", "all"):
        covered = sum(j.covered(b["batch_id"], adj) for b in batches)
        ok = [r for r in recs if r["adjustment"] == adj and r["status"] == "ok"]
        answered = sum(len(r["per_symbol"]) for r in ok)
        with_bars = sum(1 for r in ok for v in r["per_symbol"].values() if v[0] > 0)
        print(f"  {adj}: units covered {covered}/{len(batches)}, symbols answered {answered:,}, with >=1 bar {with_bars:,}, rows {sum(r['rows'] for r in ok):,}")
    for r in recs:
        if r["status"] in ("failed", "rejected"):
            print(f"  {r['status']}: {r['unit_id']} http={r['http_status']} {r['error']}")
    return 0


def cmd_compact(args) -> int:
    from .compact import compact
    print(json.dumps(compact(args.dataset), indent=1))
    return 0


def cmd_validate(args) -> int:
    from .validate import run_validation
    print(json.dumps(run_validation(), indent=1, default=str))
    return 0


def cmd_eras(args) -> int:
    setup_logging()
    from .eras import run_eras
    print(json.dumps(run_eras(workers=args.workers, limit=args.limit), indent=1, default=str))
    return 0


def cmd_update(args) -> int:
    """Daily update: append the sessions since the last stored one to raw + all (see mich_bars/update.py)."""
    from datetime import date

    from .update import UpdateError, run_update

    log = logging.getLogger("mich_bars")
    log.setLevel(logging.INFO)
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)

    def write(res: dict) -> None:
        if args.result_file:
            p = pathlib.Path(args.result_file)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(res, indent=1, default=str) + "\n")

    try:
        res = run_update(today=date.fromisoformat(args.today) if args.today else None, dry_run=args.dry_run, force=args.force,
                         workers=args.workers)
    except UpdateError as e:
        write({"ok": False, "error": str(e)})
        log.error("update failed: %s", e)
        return 1
    except Exception as e:  # noqa: BLE001 - the orchestrator needs a result file even for a bug
        write({"ok": False, "error": f"{type(e).__name__}: {e}"})
        raise
    write(res)
    print(json.dumps({k: res.get(k) for k in ("last_date", "sessions", "rows_added", "all_repull", "warnings")}, default=str))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mich_bars", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("plan", cmd_plan), ("pull", cmd_pull), ("status", cmd_status), ("compact", cmd_compact), ("validate", cmd_validate), ("eras", cmd_eras), ("update", cmd_update)):
        sp = sub.add_parser(name)
        sp.add_argument("--batch-size", type=int, default=200)
        sp.add_argument("--workers", type=int, default=3)
        sp.add_argument("--limit-batches", type=int, default=0)
        sp.add_argument("--limit", type=int, default=0)
        sp.add_argument("--rebuild", action="store_true")
        sp.add_argument("--dataset", default="main", choices=["main", "asof"])
        if name == "update":
            sp.add_argument("--today", default=None, help="pretend today is this date (YYYY-MM-DD, New York)")
            sp.add_argument("--dry-run", action="store_true", help="show the window and pending corporate actions, write nothing")
            sp.add_argument("--force", action="store_true", help="accept a session with few bars (normally a failed pull)")
            sp.add_argument("--result-file", default=None, help="write the result JSON here")
        sp.set_defaults(fn=fn)
    args = ap.parse_args(argv)
    return args.fn(args)
