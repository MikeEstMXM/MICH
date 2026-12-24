# mich-paper-trader

Runs citronix's SPY options strategies as **books** inside one Alpaca **paper** account. Each Start creates a book (an id, a
strategy code, a settings snapshot, an allocation); the books share the account, so the trader nets their orders, sends only the
net, and gives every book its share of what really filled. The MICH API shows the books and hands Start/Stop/Re-init to the trader;
it never holds Alpaca keys.

Private (owner only). Paper only: the code refuses any base URL but `paper-api.alpaca.markets`, a key id starting `AK`, and
`ALPACA_PAPER_TRADE=false`. Live keys must never be given to it.

## How a run works
1. **Sync** (every run and every evening): same account? (number + created_at, and the last order still exists) → settle our own orders
   → book the day's account activities (assignment, exercise, expiry, liquidation, dividends; `lifecycle.py`) → reconcile. A run never
   plans while an order of ours is still working at Alpaca (it cancels it first, or waits).
2. **Reconcile**: Σ books' positions == Alpaca's positions, and Σ books' cash + unallocated cash == Alpaca cash (±$2 + 5¢ per fill:
   regulatory fees are not in the activities; the drift is moved to unallocated cash and logged). A mismatch sets `out_of_sync`, blocks
   Start and raises a `critical` event (a JSON file in `notify/`, plus `MICH_PAPER_NOTIFY_CMD` if set: the @ledger hook). A later
   matching reconcile clears it.
3. **Plan**: each live book is loaded into a fresh citronix strategy instance (cash, shares, positions, `active_expiration`, `base_shares`),
   `on_step` runs against the live Alpaca chain, and the *difference* in shares/positions is the book's request. The strategy's own cash
   and fills are ignored. Positions at or past their expiry date are closed explicitly at the run.
4. **Coverage**: a book's short calls need 100 of *its own* shares each; a plan that breaks that is dropped (event). The account is checked
   again on the netted orders, and again with live positions before each phase.
5. **Net + send**, in phases, each waited for: **A** option closes, **B** shares, **C1** long option opens, **C2** short option opens
   (re-capped with what is really held). One order per symbol, limit between mid and the touch (closes at the touch), shares at most
   0.10 % through the touch. `client_order_id = mich-<day>-<inst>-r<run>-<phase>-<n>`, persisted before sending; `inst` is fixed per
   initialisation so a re-init never reuses an id. 422/40010001 → fetch by cid, never a new id. Unfilled after 25 s → cancel, re-quote at the
   touch (`...b`), then a hair through it, at most 1 % of the mid (`...c`); a quote that moved while the order waited is the usual reason.
6. **Book** from the order's actual fills (also after the run: sync books late fills), pro rata to each book's request, whole units,
   largest remainder; every book gets the same price.
   **A fill is booked once.** A FILL in the account activities whose order id is not one of ours is foreign (booked to the books holding the position)
   only when no order of ours in that symbol could be it. If our submit answer was lost (the order has no Alpaca id) and the lookup by `client_order_id` fails,
   the trader asks Alpaca whose order the fill is: ours -> booked from the order, once; unknown -> the fill is **held** (`activities.handled='held'`, retried at
   every sync from its stored copy, counted as `held_fills` in the last reconcile, `out_of_sync` with the reason, `fill_held` events, `critical` after an hour).
   Nothing is booked until it is identified. A fill held for good needs a look: the reason is in the event and in `status.reason`.
7. **Value.** A book's value on the page = cash + shares and options at their marks; a symbol without a usable mark is valued at the book's entry price and
   listed in the book's `marks_missing` (same rule as the NAV, `valuation.py`).

## Files, config, hand-off
| What | Where |
| --- | --- |
| Books | `$MICH_PAPER_DIR/books.db` (SQLite; trader only). Archives of re-inits: `archive/` |
| Snapshot for the API | `$MICH_PAPER_DIR/public/state.json` (rewritten at least every 30 s) |
| API → trader | `inbox/<id>.json` (API writes; trader validates and deletes). Operator spool `cli/` (not mounted into the API) |
| Trader → API | `public/commands/<id>.json` (result of each command) |
| Event hook | `notify/event-<n>.json` for every warning/error/critical event; `MICH_PAPER_NOTIFY_CMD` gets the JSON on stdin |
| Keys | `/run/secrets/alpaca-paper.env` (mount read-only; names `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`), or those env vars, or `MICH_PAPER_KEY_FILE` |
| Other env | `MICH_PAPER_DIR` (default `/data/mich/paper`), `MICH_PAPER_DECIDE_AT` (10:00), `MICH_PAPER_TICK_S` |
| citronix | vendored at the commit in `CITRONIX_COMMIT` (`build.sh`); the commit is stored on every book. The weekly citronix sync rewrites this pin uncommitted and rebuilds the trader only when idle (no live book, no run, empty inbox), otherwise it retries next week; see `worker/README.md` |

## Schedule (America/New_York, Alpaca calendar)
`decide` 10:00 ET (retry every 15 min, 3 attempts, none after 15:00), `eod` close + 20 min (marks NAV with SPY's close, activities,
reconcile). A Start or Stop pressed inside 10:00–15:00 runs at once; outside it waits for the next 10:00. Idle days cost one account check.

## Commands (the operator spool, same validation as the API)
```
python -m mich_paper status                      # print public/state.json
python -m mich_paper send start --strategy SPY_30D_95_110_COLLAR [--amount 72000]
python -m mich_paper send stop --book 3
python -m mich_paper send run                    # a decide run now (inside Alpaca's market hours)
python -m mich_paper send eod | minimums | reinit
python -m mich_paper serve                       # the service
```

## Build, test, run
```
./build.sh --vendor && uv sync --frozen --python 3.12   # citronix at the pinned commit into vendor/
just check paper                                 # from the repo root: the tests against the fake Alpaca (quick); `just check-full paper` adds the fuzz files
./build.sh                                       # vendors, then docker build (tag mich-paper-trader:local)
MICH_PAPER_KEY_FILE=... PYTHONPATH=.:vendor/citronix uv run python scripts/e2e.py   # REAL paper account: Start, run, compare, Stop, flat
```
`scripts/e2e.py` needs the market open between 10:00 and 15:00 ET, a flat account, and costs about $50 of paper money in spreads.

Deploy shape: see `deploy/compose.example.yaml` (service `mich-paper-trader`). Roll back: Stop every book (closes the positions), stop
the container; `books.db` stays. Decisions: `docs/decisions.md` (Paper trading). Rules and traps: `paper/CLAUDE.md`.
