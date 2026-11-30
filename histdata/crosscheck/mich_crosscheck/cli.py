"""python -m mich_crosscheck fetch|analyse|sample   (fetch needs the key files; analyse reads only the cache)."""
from __future__ import annotations

import argparse
import sys

from . import pipeline, report, sample


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_crosscheck")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="fetch Alpaca + Tiingo for the sample (cached; stops on a Tiingo 429)")
    f.add_argument("--only", choices=["alpaca", "tiingo"])
    f.add_argument("--symbols", nargs="*", help="subset of the sample")
    sub.add_parser("sample", help="print the sample with universe facts")
    sub.add_parser("analyse", help="compare cached data, write reports/crosscheck/*, refresh RESULT.md table")
    a = ap.parse_args(argv)
    syms = [p.symbol for p in sample.SAMPLE]
    if a.cmd == "sample":
        print(sample.sample_frame().drop(columns=["why"]).to_string())
    elif a.cmd == "fetch":
        syms = a.symbols or syms
        ok = True
        if a.only in (None, "alpaca"):
            pipeline.fetch_alpaca(syms)
        if a.only in (None, "tiingo"):
            ok = pipeline.fetch_tiingo(syms)
        return 0 if ok else 2
    elif a.cmd == "analyse":
        symbols, days = pipeline.analyse()
        print(pipeline.write_results(symbols, days))
        print(report.update_result_md(symbols, days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
