"""Prints the gate table (built-in vs composed, five standard periods) as markdown. Needs the options data:
    CITRONIX_FIXTURES=<fixtures dir> uv run python scripts/gate_table.py"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "vendor" / "citronix"), str(HERE.parent / "api")]
from tests.conftest import fixtures_dir  # noqa: E402
from tests.gate_kit import BUILTINS, PERIODS, compare  # noqa: E402


def main() -> None:
    from options_backtester.runner import historical_engine as he
    d = fixtures_dir()
    store = he.HistoricalDataStore(d / "options_data" / "SPY")
    print("| strategy | period | built-in CAGR | composed CAGR | built-in max DD | composed max DD | max NAV gap ($ on 100,000) |")
    print("|---|---|---|---|---|---|---|")
    for key in BUILTINS:
        for pid, a, b in PERIODS:
            t = time.time()
            r = compare(store, key, a, b)
            print(f"| {key} | {pid} | {r['builtin']['cagr']:.6f} | {r['composed']['cagr']:.6f} | {r['builtin']['max_dd']:.6f} | "
                  f"{r['composed']['max_dd']:.6f} | {r['max_nav_diff']:.2f} |", flush=True)
            print(f"<!-- {key} {pid} {time.time() - t:.0f}s -->", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
