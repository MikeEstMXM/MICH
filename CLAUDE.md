# CLAUDE.md

Working notes for Claude Code and humans in this repo. Start with `README.md`; the reasons behind choices are in
`docs/decisions.md`.

## What this repo is

**MICH Sim**: a public, read-only backtester over the MICH Nasdaq dataset (daily bars 2016-01-04 to the latest session,
about 20.5k symbols, about 8.5k of them delisted).

- `api/mich_engine`: the simulator. Pure Python, standard library only, no I/O. Must never import `mich_api`, FastAPI or
  DuckDB (a test enforces it).
- `api/mich_api`: the HTTP layer. Catalogue of securities, DuckDB reads, validation, caps, JSON shaping.
- `web`: Next.js + Tailwind. Design comes from `~/code/MikeEstMXM/design-system`, vendored in `web/ds` (commit in
  `web/ds/VERSION`) and the mock in `~/boss/projects/mich-sim/design/`; `web/app/sim.css` is the mock's reference CSS, ported.
  The page wears the cohesion style: app bar (name MICH, build/results tabs on phones), `joinMeta()` separator dots
  (`web/lib/meta.ts`), and one `<SignOff />` last in `.app` whose motto text is read from `ds/components/sign-off/motto.json`
  (Latin only; never type it into a template, never add a translation in any attribute or comment). See `docs/decisions.md`, Web.
- `histdata/`: offline tools that built the data (Python, one `uv` project each: universe, bars, crosscheck, report, sp500). Not deployed. Data never goes in git.
- `histdata/futures/`: the sentiment data job (branch `feat/sentiment`, not merged, not deployed, no timer yet). Daily futures bars (MarketParquet free
  window, key in `~/sysop/secrets/marketparquet.env`) + CFTC weekly positions -> `~/data/mich/futures/sentiment.json`, served by the private `/options/sentiment` page (see "Sentiment page" below).
  Run `cd histdata/futures && uv run --frozen python -m mich_futures`; tests: `just check histdata`. Read its `README.md` and `docs/decisions.md` (vendor roll
  step, spike bars, identity of the 130 symbols). All vendor symbols flow through; `definitions.py` is the one place for names, ETF labels, main-market links, CFTC codes.
- `archive/dashboard/`: the old personal dashboard. The `mich-web` / `mich-api` containers still build from it. Do not
  mix it into the new app.

## Data facts (verified, not assumed)

Data lives in `~/data/mich/nasdaq/` (`MICH_DATA_DIR`), **read-only**: `bars/adjustment=all|raw/letter=X/part-0.parquet`,
`bars/calendar.parquet`, `universe/universe.parquet`, `bars/symbol_summary.parquet`.

- **Dividends: `adjustment=all` includes them.** Checked on KO: the adjusted/raw ratio is 0.716 on 2016-01-04, steps up
  by 0.6-0.9% on each of ~43 quarterly ex-dates (2016-03-11, 2016-06-13 ...) and ends at 1.000. Nothing else moves it
  (KO had no split). So adjusted prices are **total-return** prices: splits and dividends reinvested at the ex-date.
  `tests/api/test_real_data.py::test_adjusted_series_includes_dividends` pins this.
- `all` is a moving target (each new split or dividend rewrites history), so the same run can differ slightly after a
  data refresh. Raw is the master and is used only to show real prices next to the maths.
- **The calendar file runs to the end of next year but bars stop at the last completed session** (2026-12-11 as of 2026-12-14;
  it moves every day, see "Daily data update"). The app takes its sessions from the calendar only up to the last bar. Never use the
  calendar's last row as "today".
- Three symbols (JTAI, LDTC, PRSR) have negative adjusted prices; the API refuses to simulate them (`bad_data`).
  113 symbols have adjusted prices above 1e6 from compounded reverse splits; their returns are consistent with the
  series (checked on BINI) but they were not validated one by one.
- ~8.4k symbols have bars but no universe row (Alpaca-only: NYSE names such as KO, ETFs such as SPY, many warrants). They
  are searchable and simulatable but have no name. Universe names are cleaned (`- Common Stock` removed).
- Delisting dates: Alpaca flat-fills untraded sessions after a delisting with volume 0. The app treats the last session
  with volume > 0 as the last trade. The universe's official `delist_date` can be weeks later (SIVB: last trade
  2023-03-09, delisted 2023-05-12); the API returns both.

## Index membership (S&P 500 as a company-day tag)

Built by `histdata/sp500` (`cd histdata/sp500 && uv run python -m mich_sp500 build`, then restart the API) into `~/data/mich/sp500/`
(`MICH_INDEX_DIR`, read-only in the API container, optional). Inputs are the researcher's files kept unchanged in `source/`.

- `index_membership_spans.parquet`: truth. One row per (spell, bars symbol, date range): `index_id, spell_id, symbol, symbol_basis
  ('bars'|'asof'), from_date, to_date (inclusive, null = still a member), company_name, issuer_cik, flags`. `asof` rows are members for
  which we hold no bars; the API ignores them.
- `index_membership_daily.parquet`: the tag. One row per (symbol, date) that is a member and has a raw bar. Join on (symbol, date).
- Member on `added_date` through the day before `removed_date`. 723 spells, 502-507 members on every session 2016-01-04..2026-12-11 (as of the
  2026-12-12 build; both numbers move with the daily update).
  99.81% of member-days (1,384,590 of 1,387,236) have a bar: 99.3% in 2016, 99.99% in 2026. 48 NYSE members were pulled on 2026-12-01 (with six
  predecessor tickers; list in `histdata/bars/extra_symbols.csv`) and tied to their spells by `map_overrides.csv`; still without bars: STI, SKYD/PARA
  2022-2025, FTI, ARNC before 2016-11, TE, SNDK (2,638 member-days; the rest of the gap is one-to-five-day stubs at spell edges, and the newest
  spell without bars is TECH from 2026-12-02). Renamed companies are tagged on the successor ticker (FBIN, GAP, BFH, DINO).
- **Never join on the as-of ticker.** Bars are not stitched across renames or reused tickers (IR before 2020-03-03 is Gardner Denver,
  Ingersoll-Rand plc sits under TT; KORS has no bars, CPRI holds its history). The tag follows the researcher's symbol map. IR's bars are one
  continuous series, so IR is tagged from 2020-03-03 only. Corrections to the map live in `histdata/sp500/map_overrides.csv` (PARA's
  bars are not Paramount: that spell is tagged on VIAC 2019-12..2022-02 and untagged otherwise); `validate` flags penny / zero-volume mappings.
- Membership dates come from Wikipedia + fja05680 (community sources), 4 events checked against S&P releases: confidence moderate.
- Pending announced changes are data (`histdata/sp500/pending_changes.csv`), applied when the build date reaches the effective date.
  SN replaced AES on 2026-12-02: the daily update applied it on its own on the first run of that New York date (no manual rebuild).
  A new index change = one row in that CSV (README of `histdata/sp500`); the daily run warns when Wikipedia's list differs from ours.
- In the API: `u=sp500` (engine: `RunConfig.members_only`) lets a run **buy** a stock only on sessions where it is a member (checked on the
  fill day); skipped buys are `order_rejected` events, the cash waits until the stock joins; sales are never blocked, a holding that leaves the
  index is kept, the benchmark is never limited. Strategies see the tag: `ctx.in_index(id, "sp500")`, `ctx.index_members("sp500")`,
  `ctx.eligible(id)`. `/api/symbols` and `/api/securities` list each security's membership ranges, `/api/meta` the loaded indexes.

## Daily data update

`cd histdata/daily && uv run --frozen python -m mich_daily`. It runs from the systemd user timer `mich-daily.timer` at 07:00 UTC every day, through
`~/sysop/scripts/mich-daily-run.sh` (owned by @system-manager), which **restarts the API container itself when new data arrived** (new bars or a changed
member list). `mich-daily-watch` (Hermes cron) alerts on `failed`, more than 2 sessions behind, or a status file older than 36 h.
About 3 min on a quiet day (mostly the universe refresh), ~7 min with a new session.
It runs universe refresh, bars update (raw master + `all` kept in step), S&P 500 membership rebuild, and writes
`~/data/mich/status/daily_update.json` (state ok|warn|failed, last_date, rows_added, warnings) plus one log line in
`~/data/mich/nasdaq/logs/daily_update.log`; exit 1 = real failure. `warn` is normal on many days (e.g. Wikipedia's member list differs for a
day or two after an index change).
Idempotent: a re-run changes no file. So the data's last session is whatever the status file says, not a fixed date. Details:
`histdata/daily/README.md`, `histdata/bars/README.md` ("Daily update").
Traps: Alpaca re-adjusts `all` for every new dividend/split, so the update re-pulls full `all` history for symbols with a new action or a
moved overlap-day close; never take "today" from the calendar; `raw` rows are never overwritten.

## Ticker reuse: how holdings are keyed

A ticker is not a company. A holding is a **security** = one continuous trading life of one ticker, found from the bars
(`api/mich_api/catalog.py`):

- A *life* breaks between two traded sessions (volume > 0) that are at least 20 sessions apart **and** whose adjusted
  closes differ by more than 2x. A long silence alone does not split (thin warrants and units go quiet and return at the
  same price). 20,953 securities from 20,511 symbols; 419 symbols have 2 to 4 lives.
- Ids: `AAPL` for a symbol with one life; `GPOR@2021-05-18` (first trade date) for each life of a reused ticker. A bare
  ticker in a request resolves to the one life that overlaps the period, and is a 422 `ambiguous_symbol` (with the options)
  when several do.
- Name, type and official delist date come from `universe.parquet` by date overlap; a universe row is only used if it
  ended no earlier than 60 days before the life began, and an official delist date only if it is not more than 30 days
  before the last trade (a SPAC that re-lists under the same ticker would otherwise inherit the old date).
- Known gaps: a reuse with no dormant gap or a similar price is not detected; a thin security that goes quiet and comes
  back at a very different price (ECACR, PRPLW ...) is split although it is the same one. Both are rare.

## Engine rules (what the tests pin down)

Per session: (1) orders waiting from yesterday fill at today's open; (2) record today's close (carried forward over gaps);
(3) a position in a security whose last trade is today is sold at that close and a `delisting` event is emitted; (4) equity
is recorded; (5) `Strategy.on_day` sees today's close and returns orders. With `fill=close` orders fill right away at that
close (look-ahead for signal strategies; fine for plain allocation).

- `Strategy.on_start` orders (the initial allocation) fill at the **first session's open** (or its close with `fill=close`),
  so a run "starting 4 Jan" invests on 4 Jan.
- Costs: buy at `price*(1+slip)` plus fee on that notional; sell at `price*(1-slip)` minus fee. Long-only, no leverage,
  fractional shares. Buys are scaled down pro rata when cash is short. Delisting liquidations pay slippage and fee too.
- Prices are the adjusted series. Total return = final equity / starting cash - 1 (costs included).
- Delisted holding: sold at its last bar. Buy and hold leaves the cash idle; rebalance spreads it at the next rebalance
  (target weights of the names still alive are rescaled to 100%). This is wrong for stock-for-stock mergers (holders got
  shares, not cash): the event text says "sold at its last price" and does not claim more.
- Holding that starts trading after the run start: its share stays cash until its first bar, then it is bought at the next
  open for weight x current equity, limited to the cash left (`late_start`).
- Session with no bar inside a security's life: price carried forward, no trading, flagged as `data_gap`. Orders for it
  wait for the next bar.
- Benchmark: the same engine, buy and hold of one security with the same costs and fill rule.
- Metrics: daily returns of [starting cash, equity at each close], 252 sessions a year, Sharpe with a 0% risk-free rate, CAGR
  over calendar years (365.25 days) and `null` under one year, drawdown against the highest value so far counting the starting
  cash as the first peak.
- Several orders for one security in a batch collapse into one net position change (target weight: last wins; shares and
  value add up), and an order delayed by a gap is dropped if the strategy ordered that security again.
- A rebalance due on a day when a held name has no bar waits (up to 5 sessions) instead of trading the rest against a stale price.
- With `members_only` set, a purchase of a security that is not a member of that index on the fill day is refused (`order_rejected`, once per stretch);
  the target-weight strategies park that share in cash until the day it joins. Sales are never refused.
- Contribution per holding = (sells + end value - buys, fees included) / starting cash; they add up to the total return.

## Adding a strategy

One file in `api/mich_engine/strategies/`, imported in its `__init__.py`:

```python
@register
class MovingAverageCross(Strategy):
    key = "ma"                                   # URL: ?s=ma&fast=20&slow=100
    label = "Moving-average cross"
    description = "Hold a stock while its fast average is above its slow one."
    params = (Param.int("fast", "Fast days", 20, 2, 250), Param.int("slow", "Slow days", 100, 5, 500))

    def on_day(self, ctx):                       # ctx: today and the past only
        h = ctx.history(sid, self.slow)          # closes, oldest first
        return [Order.target_weight(sid, 1.0)]   # or Order.shares / Order.value / Order.close
```

Parameters are validated by the registry and listed by `/api/meta`, and the web app renders them from that list, so no API or
UI change is needed. Param names may not reuse `h from to p a s b fee slip fill r u`. Strategies are forced to `fill=open` unless they set
`allows_close_fill = True` (only fixed-weight ones may: same-day close would be look-ahead); the API answers 422 `fill_not_allowed`
and the web app hides the option.

## Private options section (SPY options strategies from the citronix fork)

Not public: `/options` and `/api/options/*` sit behind a path-scoped Cloudflare Access app, and the API verifies the token itself.

- **Data** is pre-run, never computed on request. `api/scripts/run_options.py` runs on the HOST in citronix's venv
  (`~/code/MikeEstMXM/citronix-f1/.venv/bin/python api/scripts/run_options.py [--force] [--jobs N]`; citronix = fork
  `MikeEstMXM/citronix-f1`, branch main, never edited, must be clean; ~6 min). 10 strategies + `SPY_BUY_HOLD` x 5 periods
  (2010-2023, 2010-2015, 2016-2023, 2020, 2022), default constructor params, engine settings as citronix's own CLI (100,000 start, 4.5%).
  Each period is a separate run from its first session (the HMM governor preloads up to 859 earlier sessions by itself; the SMA-based
  strategies only see the run, as in citronix's CLI). Output `~/data/mich/options-results/` (`MICH_OPTIONS_DIR`):
  `<STRATEGY>__<period>.json` + `manifest.json` (written last: citronix commit, code version, strategies with labels and params as display text,
  periods, `summary` {period: {strategy|SPY_BUY_HOLD: {cagr, max_dd}}}, per-file size + sha256). Same citronix commit + same code = no-op rerun.
  The script locks `<out>/.run.lock`, deletes only its own `<STRATEGY>__<period>.json` files and builds everything in memory before writing.
  `SPY_BUY_HOLD` is citronix's benchmark (whole shares, dividends held as 4.5% cash), start-date dependent: see decisions.md.
- Results have the shape of `/api/backtest` (series in dollars from `amount` = 10,000 at the period's first session, drawdowns, stats), but
  **stats come from `mich_engine.metrics` on citronix's daily NAV**, not from citronix, so they compare with the stock side. MICH blanks CAGR under
  one year; here a period of >= 0.95 y (2020 is 0.997, 2022 is 0.988) gets the same formula applied and `stats.*.cagr_under_year: true`, so the page shows it.
  Only real data: 2010-01-04..2023-12-29; the script refuses a store that reaches 2024+ (synthetic).
- **API** (`mich_api/options.py`, `access.py`): `GET /api/options/meta` (strategies, periods, labels, params, summary), `GET /api/options/result?strategy=&period=`.
  The manifest is the only authority: names are matched against its lists, the file served is the one it lists (name pattern checked, no
  symlinks, size + sha256 verified), nothing from a request reaches a path. Re-read when the manifest changes: a script rerun needs no restart.
  422 bad/unknown strategy or period, 503 data missing or mid-rewrite. Responses `private, no-store`.
- **Access JWT** on both routes, every request (pattern of `~/code/MikeEstMXM/courses/api`): `Cf-Access-Jwt-Assertion`, RS256 against
  `https://<team>/cdn-cgi/access/certs` (cached 1 h, 24 h grace), `aud`, `iss`, `exp`/`iat`, `email` on the allow-list. 401 missing/invalid,
  403 wrong person, 503 cannot fetch keys or not configured (fails closed; a malformed setting is logged and disables the routes, the public site stays up). Env: `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `ALLOWED_EMAILS`
  (all three or none), `MICH_OPTIONS_DIR`. The container needs outbound HTTPS to the team domain to fetch the keys.
- The Next proxy forwards `Cf-Access-Jwt-Assertion` to the API for `options/meta` and `options/result` only; it opens no other path.
- **Page** `/options` (`web/components/Options.tsx`, `OptionsPicker.tsx`, `OptionsResults.tsx`, `web/lib/options.ts`, `web/app/options.css`): the simulator's results screen with a strategy
  picker instead of the builder (sheet on phones, left column >= 960 px; every strategy's CAGR and max drawdown for the period, SPY last = the comparison). Headline, charts, stats are
  shared with `/` (`web/components/ResultParts.tsx`; `/` must stay unchanged: `ChartBlock benchDrawdown` and `hint` are the only differences). 401 or an Access redirect = "Signed out" + Sign in
  (reload); other failures = "Can't reach MICH". No link to it from the public site, ever. Design spec: `~/boss/projects/mich-options/design/spec.md`.
- No warnings, disclaimers or editorial in the options data or UI (owner decision). Citronix main carries a known defect (LIFE-P0-02) in two
  strategies, accepted by the owner until upstream merges develop; deliberately not flagged.

## Paper trading (private: `paper/` trader + `mich_api/paper.py`)

Branch `paper/v1`. Runs citronix strategies as **books** in the owner's Alpaca **paper** account. Read `paper/README.md` (how it runs) and `docs/decisions.md` > Paper trading (why).

- **Two halves, no shared database.** `paper/mich_paper` (own `uv` project, python 3.12, container `mich-paper-trader`, owns `books.db`) and the API routes `GET /api/options/paper`,
  `POST /api/options/paper/{start,stop,reinit}` (Access JWT + owner email, JSON + same-origin only). The API holds **no keys**; it writes `inbox/<id>.json` commands and reads `public/state.json` and
  `public/commands/<id>.json`. The trader re-validates every command. Operator-only commands (`run`, `eod`, `minimums`) go through `cli/`, which the API container does not mount.
- **citronix is vendored at the pinned commit** (`paper/CITRONIX_COMMIT` -> `paper/build.sh` -> `paper/vendor/citronix`, git-ignored). Only strategy classes are used. A weekly citronix sync (card 2A) must update the pin and
  rebuild the image, and only restart the trader when no book is running.
- **Tests:** `just check paper` (setup if it says the vendor folder is missing: `paper/build.sh --vendor && cd paper && uv sync --frozen --python 3.12`; the fake Alpaca is `tests/fake_alpaca.py`: it fills at/inside the quote, writes FILL activities, can inject
  assignment/expiry/liquidation/reset). The API side is in `just check api` (`tests/api/test_paper_api.py`). **Real run:** `paper/scripts/e2e.py` (market open 10:00-15:00 ET, flat account).
- **Rules the tests pin:** keys only from env/mounted file; non-paper URL, `AK` key id and `ALPACA_PAPER_TRADE=false` refused; every order has a persisted deterministic `client_order_id` (never regenerated; 422/40010001 = fetch it, and
  verify symbol/side/qty); books are booked from actual fills, split pro rata, same price; a book's short calls need its own shares; positions at/after expiry are closed explicitly; expiry/assignment/liquidation come from activities only;
  `out_of_sync` blocks Start, `needs_reinit` blocks everything, re-init archives (never deletes) `books.db`.
  A fill is booked once (`tests/test_fill_identity*.py`): a FILL with an unknown order id is foreign only when no order of ours in that symbol could be it; otherwise it is identified through Alpaca (`client_order_id`) or **held**
  (`activities.handled='held'`, retried from its stored payload, `held_fills` in the reconcile, `out_of_sync`). A book's value on the page and its NAV share `valuation.py` (no usable mark -> entry price, named in `marks_missing`).
- **Test-account traps:** never test against the live `~/data/mich/paper`; e2e and live checks use a throwaway `MICH_PAPER_DIR`. Kill test servers by the PID/session you started. Paper charges about $0.05 per collar round trip that is not in the activities (the reconcile tolerance covers it).
- **Web pages** (`web/components/Paper*.tsx`, `StartBlock.tsx`, `ConfirmPanel.tsx`, `OptionsBar.tsx`, `web/lib/paper.ts`, `web/app/paper.css`; tests `web/tests/paper.test.ts`, `proxy.test.ts`): Start block after Settings on `/options`,
  `/options/paper` for the account and each running strategy. Spec: `~/boss/projects/mich-options/design/paper/spec.md`. Rules: no warnings, disclaimers or editorial text; formats from `lib/format.ts`, separators via `joinMeta`; the state
  lines are plain text. Start sends `{strategy, amount}` only (the page's settings are display strings). The browser's POSTs go through the web proxy (`options/paper/{start,stop,reinit}` only: JSON, same origin, 4 KB). Only the API's
  own `accepted`/`pending` answer counts as sent. A snapshot missing `trader`, `minimums.strategies`, `unallocated` or `status` is treated as offline (the Start block disappears, `/options` still works).
- **Check the pages live:** the fake Access stack from the mich-sim-dev skill plus `MICH_PAPER_DIR=<scratch>` holding `public/state.json` (schema 1: the keys `paper/mich_paper/snapshot.py` writes, including top-level `strategies`; `generated_at`
  must be under 10 minutes old or the trader counts as dead) and a tiny script answering `inbox/*.json` with `public/commands/<id>.json` `{status: accepted|refused}`. Keep `next start` stopped while building.
- Reviews so far: six independent passes on the trader (decisions.md; the last three were on the fill-identity fix), one on the web. Repeat after large changes to the caps, cross or split in `engine.py`, or to `lib/paper.ts`.
- Schedule (ET): decide 10:00, eod close+20 min, retries 15 min x3, nothing after 15:00. Minimums at SPY ~$700 (100-share block ~$70k, +2 % cushion): collars ~$73.9k, covered calls ~$147.8k, bull put spread ~$320k, risk-budget put spread ~$965k, TREND_PUT_SPREAD none (it opens its hedge only by rounding luck). These include a 2 % cash cushion and a 3 % SPY-rise buffer.

## Strategy composer (private: `api/mich_composer/`, `worker/`, `mich_api/composer.py`)

Branches `composer/v1` (spec, compiler, worker, API), `composer/ui` (the screen) and `composer/qqq` (SPY or QQQ per strategy). Compose a SPY or QQQ options strategy as a JSON **spec**, preview it, backtest it, save it. Read `docs/composer-spec.md` (the contract), `worker/README.md` and `docs/decisions.md` > Composer and > Composer UI.
The screen is `/options/compose` (design and screenshots in `~/boss/projects/mich-options/design/composer/`, build shots in its `build-shots/`); see "Composer screen" below.

- **Three parts, one direction.** `api/mich_composer` (stdlib only: spec/validation, sentence + code line, payoff preview, templates, result shape) is used by BOTH the API and the worker. The API
  (`mich_api/composer.py`) never imports citronix; it talks HTTP to `mich-options-worker` (`worker/`, citronix vendored at `worker/CITRONIX_COMMIT`, own `uv` project, python 3.12, image built with `worker/build.sh`, context = repo root).
  The worker validates every spec again, queues one job at a time, runs it in a child process (killed on timeout), caches by (citronix commit, code version, spec hash, dates).
- **Spec rules that bite:** `dte` is one setting per strategy (not per leg); `risk_budget_pct` only on buy legs (a yearly premium budget); sold calls need cover (shares + bought calls); no naked short puts by share count;
  names at most 40 characters; the hash ignores the name. Change the schema = bump `SCHEMA_VERSION`, keep reading the old one, update `docs/composer-spec.md`, the templates and `test_spec.py`.
- **The compiler is pinned to the built-ins.** `worker/tests/test_gate.py` (real data, ~4 min) runs the three verified templates against `SPYCollar95_110Strategy`, `PartialCoveredCallStrategy`, `SPYPutSpreadCollarStrategy`:
  2010-2023 must be exact (every daily NAV), the other standard periods within 1e-5. `execution.no_quote` exists because the built-ins treat a missing quote three different ways. Do not "simplify" `_quote` or the
  order of work in `on_step` without rerunning the gate. `worker/tests/test_compiler.py` is the same equality on a synthetic chain (fast, no data) plus every feature.
- **API:** `GET /api/options/templates`, `POST /api/options/preview`, `POST /api/options/run`, `GET /api/options/run/<id>`, `GET|POST /api/options/strategies`, `DELETE /api/options/strategies/<id>`. Access JWT + allowed email on
  every one, POST must be JSON + same site (`json_body`/`check_same_site` in `main.py`), DELETE only on `/api/options/strategies/MINE_XXXXXXXX`. Saved ones show in `/api/options/meta` as `mine` and are served by
  `/api/options/result?strategy=MINE_...`. Pre-runs are picked up lazily (`Composer.reconcile`, at most every 2 s, on any read) so the API keeps no state a restart could lose; a worker that forgot a job gets it again.
  A person's Run is submitted with `priority: user`, pre-runs with `prerun` (the worker queue serves user jobs first), window-matched runs with `background` (last).
- **Window-matched runs** (`mich_api/matched.py`, table `matched_runs`; worker job kind `{builtin: KEY}`; keys in `mich_composer/builtins.py`): every SPY strategy (built-ins, saved) is also run over QQQ's window of each chip that starts before QQQ's data;
  `/api/options/meta` carries them as `matched` (+ `matched_pending`; a background loop in `main.py` keeps `reconcile` going, the page polls while pending), the picker (`OptionsPicker.tsx`) reads them for rows of an earlier-starting index on a later-starting index's page. A dash = not done yet. Editing `scripts/run_options.py` makes the host rerun everything (its code version): change `builtins.py` instead and keep the two lists equal (a test pins them).
- **Symbols (SPY | QQQ), spec version 2.** `underlying` is one per strategy; `core.pct`, `when.vs_sma`; version 1 specs (saved ones too) are read as SPY in memory and never rewritten (`spec._migrate_v1`); the API never trusts the
  `spec_hash` column of old saved rows (`Composer._hash`). The worker runs a symbol through citronix with a MICH-side mixin (`worker/mich_worker/underlying.py`: shares key, dividends, early assignment, benchmark) and one store per symbol
  (`symbols.py`: SPY as always, others from `$MICH_OPTIONS_DIR/<SYM>/`, shared `DGS3MO.csv`, QQQ dividends from `data/dividends/QQQ.csv`). Date windows come from the data (worker `/healthz` > `runner.symbols`).
  **Gate A** (`test_gate.py`) must stay exact on SPY after any change to `underlying.py`/`compiler.py`; **Gate B** (`test_gate_b.py`, `scripts/gate_b_table.py`) is the QQQ collar against citronix's collar logic on real QQQ data (exact on all five periods; skipped if `~/data/mich/options/QQQ` is missing).
  The QQQ data comes from `worker/scripts/ingest_optionsdx.py` (rules, report, refusals: `docs/qqq-data-quality.md`, `docs/decisions.md` > QQQ data and screen); never hand-edit the parquet, re-run the ingest.
  A dividend CSV needs its `# covers: A..B` line (written by `fetch_dividends.py`); the worker checks it against the file's ex-dates and the data.
  The screen follows the strategy's index (`web/lib/symbols.ts`: bounds, chips, overlay groups; `IndexBlock`): any wording that names the index comes from `sym` or the result, never a literal "SPY" (SPY-only paper pages and built-in ids excepted). The code line starts with the index; Mine reads `underlying` from meta.
  citronix's synthetic `QQQ_2024` is for plumbing tests only (`conftest.make_mini_qqq` moves it into 2023); the runner refuses data past 2023, so it can never be served. Details and the dividend source: `docs/decisions.md` > Composer on QQQ.
- **Tests:** `just check api worker` (the API tests run against a REAL worker server with a fake runner, no data needed; the worker's gate, runner and service tests need `CITRONIX_FIXTURES` or the default host path to citronix's `fixtures/`: the check reports it if missing;
  vendor setup: `worker/build.sh --vendor && cd worker && uv sync --frozen --python 3.12`). The real-data gate is in `just check-full`. New composer route => update the route list in `tests/api/test_validation.py`.
- **Traps:** the worker needs citronix's whole `fixtures/` directory (it holds `DGS3MO.csv`), not just `options_data`. The preview prices with Black-Scholes at a stated volatility per symbol (SPY 20%, QQQ 25%; in the response); only the shape is exact.
  `risk_budget_pct` sizing is per year (`capital x pct x dte/365` a cycle). A run test that waits on `reconcile` needs 2 s (its throttle).

### Composer screen (web: `/options/compose`, Mine in `/options`)

Private like the rest of `/options` (Access gate; no link from the public site, ever). No warnings, disclaimers or editorial text anywhere in it. Phone first. Spec: `~/boss/projects/mich-options/design/composer/spec.md`; the decisions and deviations: `docs/decisions.md` > Composer UI.

- **Files:** `web/components/compose/ComposePage.tsx` (state and glue: boot, draft, preview, run, save/delete, overlay), `PayoffChart.tsx` (the shape: tween, scrub, drag a bend), `Blocks.tsx` (Holding, Legs + editors, Only when), `PriceLine.tsx` (strike and holding lines), `Stepper.tsx`, `Seg.tsx`, `PeriodBlock.tsx`, `ComposeActions.tsx` (Run/Save and their states), `ComposeResult.tsx`
  (result + overlay select), `StartFrom.tsx`, `ComposeHead.tsx` (title, sentence with its changed words, minimum), hooks `usePreview.ts`, `useRunner.ts`, `useOverlay.ts`, `app/options/compose/error.tsx` (drops the kept draft if the page ever crashes). Pure parts: `web/lib/compose.ts` (types + client + `pollRun`), `web/lib/compose-state.ts` (which draft opens, Save vs Saved, what the preview state claims), `web/lib/compose-draft.ts` (every editing rule, the auto name, the words, `localCurve`, stored-draft parsing), `web/lib/overlay.ts`.
  CSS: `web/app/compose.css` is the design mock's `compose.css` ported as it is (class names final); `/options` imports it too (Mine, overlay line). `Options.tsx`, `OptionsPicker.tsx`, `OptionsResults.tsx`, `OptionsBar.tsx`, `ResultParts.tsx`, `Charts.tsx` got the Mine group, the saved strategy's Settings (Edit, sentence, facts, no Start block), the third tab and an optional overlay series.
- **`/` must stay byte-identical:** the overlay props of `Headline`, `ChartBlock`, `StatsGrid` and the charts are optional and render nothing when absent (a test pins the stats grid and headline).
- **The draft is the API's spec** (version 2; a stored version 1 draft is migrated on read, `migrateV1`): no translation layer. `localStorage` key `mich-compose-draft` keeps `{spec, savedId, period, custom}`; `?id=MINE_...` always loads the server's version, `?t=collar|cc|psc|blank` a template. The preview (150 ms debounce) is the only source of the sentence, code line, minimum, curve, per-leg strike/premium and facts; the page writes the auto name itself.
- **Don't break:** `usePreview` compares `for === spec` by object identity (every edit makes a new spec object); `PayoffChart`'s tween inputs must stay the same arrays between renders (a fresh array per render loops forever); the Stepper takes a typed value on blur/Enter and the parent clamps it; `exitRange` keeps a sold leg's profit and a bought leg's loss at 90 or less (the API refuses more).
- **Proxy:** `web/app/api/[...path]/route.ts` passes GET `options/{meta,result,paper,templates,strategies}` and `options/run/<16 hex>`, POST `options/paper/{start,stop,reinit}` (4 KB) and `options/{preview,run,strategies}` (16 KB), DELETE `options/strategies/MINE_XXXXXXXX`. All POST/DELETE: JSON (POST), same origin, token forwarded; everything else 404. `tests/proxy.test.ts` pins the list.
- **Tests:** `just check web` (vitest + typecheck). `tests/compose-draft.test.ts` (rules, words, `localCurve` against `tests/fixtures/compose-preview-*.json`, captured from the live preview), `compose-state.test.ts` (opening, dirty, preview state), `compose.test.ts` (client, polling, overlay alignment), `compose-ui.test.ts` (markup of the parts and states), `proxy.test.ts`. Refresh a fixture by POSTing the spec to a running API's `/api/options/preview`.
- **Check it live:** the fake-Access stack of the mich-sim-dev skill plus the worker (`worker/` venv: `PYTHONPATH=worker:worker/vendor/citronix:api CITRONIX_HISTORICAL_DATA_DIR=<citronix>/options_backtester/fixtures/options_data/SPY MICH_WORKER_CACHE=<scratch> MICH_WORKER_HOST=127.0.0.1 MICH_WORKER_PORT=8180 .venv/bin/python -m mich_worker serve`; API with `MICH_COMPOSER_DIR=<scratch> MICH_WORKER_URL=http://127.0.0.1:8180`).
  A backtest takes 10-40 s. In browser_exec, bring the tab to the front (`Page.bringToFront`) before measuring: a hidden tab never fires ResizeObserver, so charts stay 0 px wide. After `next build` restart `next start` by the PID that holds the port (the old server serves chunks that no longer exist and every page breaks).

## Sentiment page (private: `/options/sentiment`, `mich_api/sentiment.py`; branch feat/sentiment)

Which way futures trend and how funds are positioned, from `~/data/mich/futures/sentiment.json` (built by `histdata/futures`). Same Access gate as the rest of `/options` (fourth tab, `sentiment`; no link from the public site, ever). No warnings, flags,
disclaimers or caveat text in the page or as API fields (owner decision, like the options pages). Design and spec: `~/boss/projects/mich-sentiment/design/spec.md` (the design folder embeds closes: keep it private). Plan: `~/boss/projects/mich-sentiment/plan.md`.

- **API:** `GET /api/options/sentiment`, Access JWT + allowed email, `private, no-store`, unknown query parameter = 422. `SentimentStore` re-reads `$MICH_FUTURES_DIR/sentiment.json` when its stat signature changes (the job renames a new file into place; mount the FOLDER
  read-only, a single-file mount would keep the old inode), validates and **trims** it (`shape()`: only the fields the page uses; the job's `flags`, `identity_basis`, `dataset`, `code`, `text`, `thresholds` are dropped on purpose), and serves the bytes. Missing, over 12 MB
  or malformed = 503 `sentiment_unavailable` (never a 500, never the previous file once the current one is bad). The API container holds no vendor key and never calls the vendor.
- **Page:** `web/components/sentiment/` (`SentimentPage` state and glue, `Summary` rendered twice like the paper page: phone in the page, desktop in the left column, CSS shows one; `MarketGroup`, `MarketRow`, `MarketOpen`, `MarketChart`, `FindSheet`, `TrendMark`), `web/lib/sentiment.ts`
  (types, client, every rule that is not markup: `layout()`, `find()`, formats, chart averages and ticks), `web/app/sentiment.css` (the design's `sentiment.css`, ported as it is). Tests: `web/tests/sentiment.test.ts`; the proxy list in `proxy.test.ts`.
- **Every symbol is reachable (owner requirement).** `layout()` puts each market in exactly one place: a headline row, a row inside its group's "N more" (by subgroup), or under its main market's "Also listed" (a market whose `main` is present and which is not headline; main-of-main chains resolve to the root, a loop keeps its own rows).
  Groups and subgroups the data adds later appear after the known ones. A test runs this on the real file when `~/data/mich/futures/sentiment.json` exists and proves each code finds itself first in search.
- **The page owns its words** (`HEADING`, `SHORT`, `noun`, the facts' labels in `lib/sentiment.ts`); it does not show `summary.text`. The heading is always "Market futures" (owner decision: no verdict words anywhere, aria labels and page title included; a test pins it for every state). State: loading, signed out/offline (`OptionsPanels`), `No data yet` (the API's own 503 code `sentiment_unavailable`; any other 503 is "Can't reach MICH"); with no reading the lean marker is absent and the heading stays.
- **Weight:** the rows of a closed "more" are not rendered, a chart is drawn only for the open market. The payload is one request (0.7 MB, 110 kB gzipped by the API; Next's proxy hop does not compress, Cloudflare does at the edge).
- **Layout breakpoints:** the left column (reading + search) from 960 px, the one-line market row and the chart-beside-facts open market only from 1360 px (the results column is too narrow before; see decisions.md). Phone-row styles serve everything below 1360.
- **Don't break:** the search sheet needs `body.search-open` set before its input is focused (a hidden input refuses focus: `FindSheet` sets it in its own effect); `<details>` for "more" is controlled (`open` + `onToggle`); `.mkt` rows are buttons, an "Also listed" row is a plain div with `id="k-SYM"`.
- **Check it live:** the fake-Access stack of the mich-sim-dev skill with `MICH_FUTURES_DIR=<scratch>` holding a copy of `sentiment.json` (the API picks up a swapped file at once: copy a variant over it to see the mixed and risk markers, no marker, No data yet).

## Conventions and traps

- **Checks: `just check`** (quick, about 1.5 min: api, web, worker, paper and the histdata tools at the same time; leaves out real-data tests, tests over 3-5 s and the paper fuzz files) and **`just check-full`**
  (about 6 min, before handover: adds the real-data and worker gates, every slow test, `next build`; leaves out `paper/scripts/e2e.py`). One area: `just check api` (also `web`, `worker`, `paper`, `histdata`).
  A missing venv, vendor folder, `node_modules` or real data is reported with its fix, never counted as a pass. The logic is `scripts/check.py`; which tests are "slow" is its `slow` lists. Why: `docs/decisions.md` > One check command.
  The Docker images are the reference (`node:22-alpine`, `python:3.12-slim`). Don't run `next build` (also part of `check-full`) while a `next start` from `web/` is running.
- Public API rules: GET only, no write endpoint, no raw prices in responses, no docs/openapi routes, every input validated with a
  422 that names the field, rate limit keyed on `CF-Connecting-IP`, compute cap enforced inside the engine loop (a deadline,
  so a slow run stops instead of piling up threads). Add a test for any new endpoint in `tests/api/test_validation.py`
  (the route list test will fail until you do).
- One uvicorn worker on purpose: rate limiter and result cache are in-process.
- Do not run `pkill -f` with a pattern that also matches your own command line; kill by port.
- Relative periods are resolved to dates before a run, and the URL stores the dates (`p` is only a label).
- Robots: the site is `noindex` and `Disallow: /` until the owner decides otherwise.

## Deploying (done by @system-manager, not from here)

`deploy/compose.example.yaml` has the whole shape: API (non-root uid 10001, read-only root fs, data mounted read-only,
tmpfs `/cache`), web (loopback port, proxies `/api/*`), health checks on `/healthz`, memory 1.5 GB / 384 MB. Roll back
by pointing the compose at the previous commit and `docker compose up -d --build`, or by removing the tunnel ingress
rule and DNS record. There are no secrets and no state to restore.
