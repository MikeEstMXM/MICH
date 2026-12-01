"""python -m mich_sp500 ingest [--from DIR] | build [--as-of YYYY-MM-DD] | update [--as-of D] [--result-file F] | validate | status"""
from __future__ import annotations

import argparse
import json
from datetime import date

from . import config
from .build import build
from .ingest import ingest
from .validate import check


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_sp500", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="copy the researcher's dataset into the data folder's source/")
    p.add_argument("--from", dest="src", type=lambda s: __import__("pathlib").Path(s).expanduser(), default=config.DEFAULT_SOURCE)
    p = sub.add_parser("build", help="source/ + bars -> the two index-membership tables")
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="build date; announced changes effective on or before it are applied (default today)")
    p = sub.add_parser("update", help="daily: rebuild into a scratch folder, validate, publish only if valid; checks Wikipedia")
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="build date (default today, New York)")
    p.add_argument("--result-file", default=None)
    sub.add_parser("validate", help="check the built tables")
    sub.add_parser("status", help="print BUILD.json")
    a = ap.parse_args(argv)
    if a.cmd == "ingest":
        m = ingest(a.src)
        print(f"copied {len(m['files'])} files to {config.source_dir()}")
        for n, e in m["files"].items():
            print(f"  {n}: {e['bytes']} bytes" + (f", {e['rows']} rows" if "rows" in e else ""))
    elif a.cmd == "build":
        info = build(a.as_of)
        print(json.dumps({k: v for k, v in info.items() if k != "by_year"}, indent=2))
        for y in info["by_year"]:
            print(f"  {y['year']}: {y['member_days']} member-days, {y['with_bar']} with bar ({y['coverage_pct']}%)")
        for w in info["pending_not_applied"]:
            print(f"NOTE pending change not applied: {w}")
    elif a.cmd == "update":
        from .daily import main as daily_main
        return daily_main(a.as_of, a.result_file)
    elif a.cmd == "validate":
        problems = check()
        print("OK" if not problems else "\n".join(problems))
        return 1 if problems else 0
    else:
        print((config.out_dir() / config.BUILD_FILE).read_text())
    return 0
