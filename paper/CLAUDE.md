# paper: `mich-paper-trader`

Runs citronix strategies as **books** in the owner's Alpaca **paper** account. How a run works, files, config, schedule and commands: `README.md`. Why: `docs/decisions.md` > Paper trading. This file is the rules and traps.
Tests: `just check paper` (`just check-full paper` adds the fuzz files). Own `uv` project, python 3.12, container `mich-paper-trader`, which owns `books.db`.

## Two halves, no shared database

The trader (this folder) and the API's bridge (`api/mich_api/paper.py`, see `api/mich_api/CLAUDE.md`) meet only in files under `$MICH_PAPER_DIR`: the API writes `inbox/<id>.json` commands and reads `public/state.json` and `public/commands/<id>.json`.
The API holds **no keys**; the trader re-validates every command. Operator-only commands (`run`, `eod`, `minimums`) go through `cli/`, which the API container does not mount.
`public/state.json` is a contract with `mich_api/paper.py` and `web/lib/paper.ts` (schema 1; keys written by `mich_paper/snapshot.py`, including top-level `strategies`): adding keys is safe, renaming or removing one breaks the page. The example `api-examples/paper/state.json` is that contract: `tests/test_state_example.py` checks the snapshot has its shape, the API's and web's tests check what they do with it (`just examples` after a change). A snapshot missing `trader`, `minimums.strategies`, `unallocated` or `status` is treated by the web as offline.

## citronix

Vendored at the pinned commit (`CITRONIX_COMMIT` -> `build.sh` -> `vendor/citronix`, git-ignored); only strategy classes are used, and citronix itself is never edited. The weekly citronix sync rewrites the pin (uncommitted, in the main checkout: commit it), rebuilds the image,
and restarts the trader **only when no book is running** (no live book, no run in flight, empty inbox), otherwise it retries next time. Setup in a fresh worktree: `./build.sh --vendor && uv sync --frozen --python 3.12`.

## Rules the tests pin

- Keys only from env or the mounted file; a non-paper URL, an `AK` key id and `ALPACA_PAPER_TRADE=false` are refused.
- Every order has a persisted deterministic `client_order_id`, never regenerated; a 422 / 40010001 means fetch the order by it and **verify symbol, side and qty**.
- Books are booked from actual fills, split pro rata, every book the same price. A book's short calls need **its own** shares. Positions at or after expiry are closed explicitly.
- Expiry, assignment and liquidation come from account **activities** only.
- `out_of_sync` blocks Start; `needs_reinit` blocks everything; re-init archives `books.db`, never deletes it.
- **A fill is booked once** (`tests/test_fill_identity*.py`). A FILL whose order id is not one of ours is foreign (split over the books holding the position) only when no order of ours in that symbol is unresolved, working or unbooked: it could be ours.
  Otherwise it is identified through Alpaca (`get_order` -> `client_order_id`) or **held** (`activities.handled='held'`, retried from its stored payload at every sync, `held_fills` in the reconcile, `out_of_sync`). Foreign fills are split on holdings at booking time, so our own fills in the symbol book first.
- A book's value on the page and its NAV share `valuation.py`: a symbol with no usable mark (empty or NaN) is valued at the book's entry price and listed in `marks_missing`.
- **Known limits, accepted** (fill-identity review): a held fill with no `order_id` stays held; assignment/exercise/expiry activities (OPASN, OPEXC, OPEXP) are not subject to the hold; an unsent order under a day old can hold a foreign fill in its symbol; `check_identity`'s `get_order` is not guarded against a 5xx.

## Traps

- **Never test against the live `~/data/mich/paper`.** The fake Alpaca is `tests/fake_alpaca.py` (fills at/inside the quote, writes FILL activities, can inject assignment/expiry/liquidation/reset). Real-account checks use `scripts/e2e.py` with a throwaway `MICH_PAPER_DIR` (market open 10:00-15:00 ET, a flat account, about $50 of paper spreads).
- Paper charges about $0.05 per collar round trip that is not in the activities; the reconcile tolerance (±$2 + 5¢ per fill) covers it.
- Kill test servers by the PID or session you started.
- **Minimums** (what a Start needs; recompute with `python -m mich_paper send minimums`, they move with SPY): at SPY ~$700 a 100-share block is ~$70k, plus a 2 % cash cushion and a 3 % SPY-rise buffer: collars ~$73.9k, covered calls ~$147.8k, bull put spread ~$320k,
  risk-budget put spread ~$965k; TREND_PUT_SPREAD has none (it opens its hedge only by rounding luck).
- **Reviews.** Six independent passes on the trader so far (decisions.md; the last three on the fill-identity fix), each found real defects, and the third pass of a fix still found something in the second pass's fixes: review again after large changes to the caps, cross or split in `engine.py`, fill identity, or `valuation.py`.
  Recipe: a fresh reviewer writes failing pytest files against a copy of `paper/`, you port them into `tests/` and fix; stop when a round has no critical or high finding.
- Web side of the paper pages: `web/CLAUDE.md`, "Paper pages".
