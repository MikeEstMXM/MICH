"""The whole nightly update in one command: `uv run --frozen python -m mich_futures.nightly` (from histdata/futures).

  1 closes + positioning   `mich_futures` (MarketParquet closes, CFTC, sentiment.json): feeds the Trend view and the live page until the switch
  2 contract prices        `mich_futures.prices` (FinzData, Yahoo backup): the price board; reads the positioning step 1 just refreshed

Each step has its own status file and lock. Step 2 runs even when step 1 failed (it then uses the last good sentiment.json for names and
positioning). Exit code 0 = both outputs are current, 1 = at least one step failed; a failed step leaves its last good files in place.
Nothing is scheduled here; the unit that runs `python -m mich_futures` today would run this instead.
"""
from __future__ import annotations

import sys

from . import prices
from . import run as v1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rc1 = v1.main(argv)
    rc2 = prices.run.main(argv)
    return 1 if (rc1 or rc2) else 0


if __name__ == "__main__":
    sys.exit(main())
