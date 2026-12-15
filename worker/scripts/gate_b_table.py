"""Prints the Gate B table (a QQQ collar through the composer against citronix's own collar logic, five standard periods) as markdown.
Needs the real QQQ data (`~/data/mich/options/QQQ`, or $MICH_OPTIONS_DIR/QQQ) and citronix's fixtures (the T-bill rates):
    CITRONIX_FIXTURES=<fixtures dir> uv run python scripts/gate_b_table.py [SYMBOL]      (SPY runs the same table as a check of the harness)
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "vendor" / "citronix"), str(HERE.parent / "api")]
from tests.conftest import fixtures_dir, qqq_real_dir  # noqa: E402
from tests.gate_kit import PERIODS, compare_collar  # noqa: E402


def main() -> None:
    from mich_worker.symbols import install_dividends, load_dividends, store_for
    from options_backtester.runner import historical_engine as he
    symbol = (sys.argv[1] if len(sys.argv) > 1 else "QQQ").upper()
    d = fixtures_dir()
    if d is None:
        raise SystemExit("citronix's fixtures were not found: set CITRONIX_FIXTURES")
    if symbol == "SPY":
        store = he.HistoricalDataStore(d / "options_data" / "SPY")
    else:
        folder = qqq_real_dir()
        if folder is None:
            raise SystemExit("no real QQQ data at ~/data/mich/options/QQQ (or $MICH_OPTIONS_DIR/QQQ) yet")
        install_dividends(symbol, load_dividends(symbol))
        store = store_for(folder, d / "DGS3MO.csv")
    print(f"{symbol}: {store.start_date} .. {store.end_date}, {store.total_sessions} sessions")
    print("| period | from | to | sessions | composed CAGR | citronix CAGR | composed max DD | citronix max DD | max NAV gap ($ on 100,000) | early assignments (composed / citronix) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for pid, a, b in PERIODS:
        t = time.time()
        r = compare_collar(store, symbol, a, b)
        print(f"| {pid} | {r['from']} | {r['to']} | {r['sessions']} | {r['composed']['cagr']:.6f} | {r['citronix']['cagr']:.6f} | {r['composed']['max_dd']:.6f} | "
              f"{r['citronix']['max_dd']:.6f} | {r['max_nav_diff']:.2f} | {r['early_assignments'][0]} / {r['early_assignments'][1]} |", flush=True)
        print(f"<!-- {pid} {time.time() - t:.0f}s -->", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
