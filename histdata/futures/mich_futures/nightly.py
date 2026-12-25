"""The whole nightly update in one command: `uv run --frozen python -m mich_futures.nightly` (from histdata/futures).

  1 closes + positioning   `mich_futures` (MarketParquet closes, CFTC, sentiment.json): feeds the Trend view and the live page until the switch
  2 contract prices        `mich_futures.prices` (Yahoo for the markets where it is proven identical, FinzData for the rest): the price board; reads the positioning step 1 just refreshed

`--topup` runs step 2 alone in its hourly mode (at most 5 FinzData calls, none while blocked, no Yahoo request).

Each step has its own status file and lock. Step 2 runs even when step 1 failed (it then uses the last good sentiment.json for names and
positioning). Exit code 0 = both outputs are current, 1 = at least one step failed; a failed step leaves its last good files in place.
Nothing is scheduled here; the unit that runs `python -m mich_futures` today would run this instead.
"""
from __future__ import annotations

import sys

from . import prices
from . import run as v1


def main(argv: list[str] | None = None) -> int:
    """`--dry-run` and `--today D` go to both steps; `--markets`, `--no-backup` and `--topup` only to the price step.
    `--topup` (the hourly job) skips the closes step: that vendor is called once a night."""
    argv = list(sys.argv[1:] if argv is None else argv)
    both, only_prices, i = [], [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--dry-run",):
            both.append(a)
        elif a in ("--today", "--markets") and i + 1 < len(argv):
            (both if a == "--today" else only_prices).extend([a, argv[i + 1]])
            i += 1
        elif a in ("--no-backup", "--topup"):
            only_prices.append(a)
        else:
            both.append(a)                       # an unknown flag: let the step's own parser say so
        i += 1
    rc1 = 0 if "--topup" in only_prices else v1.main(both)
    rc2 = prices.run.main(both + only_prices)
    return 1 if (rc1 or rc2) else 0


if __name__ == "__main__":
    sys.exit(main())
