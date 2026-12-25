# MICH Sim: decisions, dead ends, known limits

What was chosen and why. Facts about the data are in the root `CLAUDE.md`, rules per folder in each folder's `CLAUDE.md`; this file is for choices.

## Repo restructure

- `main` had none of the `histdata/` work (it sat on four unmerged branches that build on each other). The archive move
  assumes `histdata/` is in the tree, so `main` was fast-forwarded to `histdata/report` (it contains universe, bars,
  crosscheck and report; `main`'s old head is its ancestor, so nothing was rewritten) and **then** the archive commit was
  made on its own: `git mv` of everything except `histdata/`, `.git`, `.gitignore` into `archive/dashboard/`.
- The old dashboard's `.gitignore` entries were anchored at the repo root, so a second set was added for
  `archive/dashboard/`.
- The design folder from @fancy was copied to `docs/design/` after the archive commit (docs/ is new, so the directory
  rename could not drag it into the archive).

- `CLAUDE.md` was first kept as `docs/CLAUDE.md.draft` (the write to the root file was blocked); with the owner's standing permission it now lives at the repo root and the draft is gone.

## Engine

- **Pure Python, stdlib only.** Worst case (50 holdings, 2,742 sessions, monthly rebalance, benchmark included) takes
  about 0.7 s end to end, so numpy/pandas would add weight and no needed speed. Keeping it free of imports also keeps
  it testable without data and lets another front end reuse it.
- **Strategy = class with declared parameters + `on_day(ctx) -> orders`.** A `Param` spec (choice/int/float with bounds)
  is the single source for validation, the `/api/meta` listing and the web form, so a new strategy touches one file.
  The context exposes only today and the past (`history(id, n)`), so look-ahead needs deliberate effort.
- **Order kinds**: target weight, signed shares, signed value. Target weight is what allocation and most signal
  strategies need; the other two are there so nothing needs a new order type later.
- **Fractional shares.** Whole shares would make a $100 portfolio of 50 stocks meaningless and adds nothing to the maths.
- **Initial allocation fills at the first session's open** (`on_start`). Otherwise "next open" would mean the run
  silently starts a day after the date the user picked.
- **Costs apply to delisting sales too.** A liquidation is a sale; pretending otherwise flatters bankrupt names.
- **After a delisting the security is `ended` for the rest of that session**, not just from the next one. Found by the
  property tests: a same-close rebalance bought a just-liquidated stock back.
- **IPO after the start date: the share waits in cash** and is bought on the first bar. Redistributing it would change
  the weights the user chose; blocking the run would make most real tests impossible. Shown as an event and a note on the row.
- **Delisted before the start or only starting after the end: the API refuses** (422 `holding_out_of_range`) and the UI
  blocks Run with the reason, as the design asks.
- **Gaps**: carry the last price forward, no trading, flagged. Pending orders wait for the next bar.
- **Benchmark runs through the same engine** with the same fill rule and costs, so the comparison is like for like
  (one entry cost, same slippage). It must have a bar at the first session of the period (422 `benchmark_starts_late`).
- **Sharpe uses a 0% risk-free rate** and 252 sessions a year; printed under every result.

## Data handling

- **Returns use `adjustment=all`** (total return: dividends verified, see the root CLAUDE.md, "Data facts"); real prices are read from `raw` for
  display only.
- **Securities, not symbols** (see `api/mich_api/CLAUDE.md`, "Ticker reuse"). Rejected alternatives: clip by the universe's `list_date` and
  `delist_date` (the first is "first snapshot that saw the symbol", wrong for ~31% of single-row symbols per the
  completeness report) and the `bars_asof/` era re-pull (covers only 886 rows and is a weak test per its own notes). Bars
  are what gets simulated, so the bars decide where a life starts and ends; the universe only supplies names and official dates.
- **Catalogue built at startup, cached by data signature** (file sizes and mtimes): about 16 s and 0.5 GB peak cold, under a
  second warm. A write to the data folder cannot happen (mounted read-only); a refresh shows up at the next restart.
- **DuckDB over the Parquet, no database.** A 20-stock 5-year read takes about 0.1 s because only the letter files of the
  requested symbols are opened and pushdown does the rest. Nothing needs indexing or loading.
- **Adjusted series with non-positive prices (3 symbols) are refused**, not repaired. Rebuilding them from raw plus
  corporate actions is possible but out of scope.

## API

- **GET for the run, not POST.** Same parameter names as the shareable web URL, cacheable by the browser and the edge, and
  "no write endpoints" holds literally (the route list is asserted in a test). A 50-holding run is under 1 KB of query string.
- **Compute cap inside the engine loop** (a deadline checked every 32 sessions) rather than a thread timeout: Python threads
  cannot be killed, so a timed-out thread would keep burning CPU. DuckDB reads are bounded by the 50-symbol cap and measured
  at ~0.1-0.2 s, so they are not interruptible by design.
- **Rate limit**: in-memory token buckets per IP, keyed on `CF-Connecting-IP` (validated as an IP; anything else falls back
  to the socket address so a made-up header cannot pick its own bucket). Runs: burst 10, 20/min. Search/range/meta: burst
  60, 240/min. Over the limit: 429 with `Retry-After`, which the UI shows as a countdown. Three runs may compute at once; a
  fourth waits 2 s, then gets 503. One worker, so the numbers are exact. **The limit is only as good as the header**: the API
  must not be reachable except through the web container / tunnel (compose publishes only the web port, on loopback).
- **Result cache** (64 entries, in process) plus `Cache-Control: public, max-age=300` so repeats are free.
- **No `/docs`, `/openapi.json`.** Less surface; the API is documented in the README.

## Index membership (S&P 500)

- **Tag lives in its own tables, not in the bars.** Bars are the master and get rewritten by every pull; the tag is a separate
  source with its own refresh. `index_id` is a column so another index is another source and id. Details and reasons:
  `histdata/sp500/docs/decisions.md`.
- **API reads only the spans file**, kept in memory (a few hundred rows), clipped to one security's life, so a reused ticker is
  tagged only in the life that was the member. Rows without matched bars (`symbol_basis='asof'`) are ignored. Open-ended membership
  of a security that still trades stays open ("a member now"). The signature of the file is part of `data_version`, so cached results
  never outlive a new membership file.
- **`u=<index>` limits *buying*, not holding.** The engine refuses a purchase of a security that is not a member on the fill day
  (point in time, checked at the fill, not at the decision), emits one `order_rejected` per stretch, and the strategy keeps that
  share in cash until the stock joins (same path as a late listing). Rejected: forcing a sale when a holding leaves the index
  (an index-tracking rule, not a filter; it would also make buy-and-hold stop being buy-and-hold) and dropping non-members from
  the weights (silently changes what the user chose). Either can be added as a strategy option if the owner wants it.
- **The benchmark is never limited** (QQQ is not in the S&P 500, a limited benchmark would be cash).
- **Optional data folder.** `MICH_INDEX_DIR` is a second read-only mount; without it the feature is off and nothing else changes.
  It is read with its own short-lived DuckDB connection at start-up, so the bars connection's `allowed_directories` lock-down is untouched.
- **No bulk endpoint.** Constituent lists are not served (the API's "no bulk export" rule); a security's own membership ranges are in
  `/api/symbols` and `/api/securities`.
- **Not in the web UI yet.** `u` works through the API (and the same-origin proxy passes it); a toggle in the builder and a row in
  the results are a design task for @fancy.

## Web

- **Hand-rolled SVG charts** ported from the mock instead of uPlot (the design's recommendation, with SVG as the named
  fallback). The mock's drawing code already matches the design exactly, 2 x 2,750 points draw instantly, and it saves a
  dependency; scrubbing, log scale, shared cursor, delisting markers and keyboard stepping (left/right/Escape) are in.
  Revisit if charts ever need zoom or many series.
- **Tailwind** is configured with the design tokens as colours/fonts/radii, preflight off. The components use the mock's
  `sim.css` classes (the design's reference CSS) and Tailwind for utilities; two styling systems is the price of porting the
  design faithfully.
- **Same-origin proxy** (`app/api/[...path]/route.ts`) so the browser talks to one host: no CORS, one tunnel ingress rule.
  It allows five paths, GET only, forwards `CF-Connecting-IP` and passes `Retry-After` through.
- **URL is the state.** Names match the API's. Relative periods are resolved to `from`/`to` before a run and the URL stores
  the dates (`p` is a label), so a shared link keeps meaning after a data refresh. `r=1` marks "this link is a run": opening
  it lands on results and runs. Edit on a landing run replaces the history entry instead of going back out of the site.
- **`noindex` + `Disallow: /`** until the owner decides: a share URL per portfolio would otherwise become thousands of
  crawlable near-duplicates.
- **Cohesion style (batch 1, branch `cohesion/batch1`).** The page wears the family's app bar, separator dot and sign-off from
  `web/ds` (vendored from design-system, commit in `web/ds/VERSION`; update by copying `styles.css`, `tokens/`, `fonts/` and
  `components/{thread,app-bar,sign-off,theme}`).
  - Bar: name `MICH`, "home" to `https://g1zoolu.com`, actions Share and the Day/Dusk toggle. On phones the old Edit/Results
    header became two tabs, **build** and **results** (`<button aria-pressed>` in `.appbar-tabs`, since they switch
    `body[data-view]`, not pages). **results** is disabled until a run exists; pressing it pushes the run's URL again, so
    Back still returns to the builder. Desktop shows both panes, so the tabs are hidden.
  - Sign-off: one `<SignOff />` as the last child of `.app`. Phone: it follows whichever view shows. Desktop: it sits under the
    results column (grid row 2). It is last on the page, so it comes **after the footnote on Results** (the spec said "after
    the stats grid", which would have left the events, contribution table and footnote below the sign-off) and after the
    Run bar on Build. Motto text is read from `ds/components/sign-off/motto.json` (`current`); Latin only, no translation
    in any attribute or comment. A test pins that the current entry exists.
  - Separator dot: `lib/meta.ts` `joinMeta(parts)` puts ` <span class="sep-dot">·</span> ` between parts (spaces matter:
    the dot has `font-size: 0`, so its `em` margin is nothing without them) and skips empty parts. Ratios ("3 / 50") and
    arrows are not separators and stay.
  - Own Day/Dusk script kept (`mich-theme` in localStorage); `ds/components/theme/theme.js` is vendored but not loaded.
  - The DS draws the app-bar name link 30px tall; `.appbar-title` gets 7px vertical padding in `sim.css` to reach the 44px
    target without moving the name. Worth fixing in the design system itself.
  - Big figure (`.headline .big`) uses `--display-soft-figure` plus lining/tabular numerals; every other Fraunces title gets
    soft + wonky from the token rules (no `font:` shorthand sets Fraunces in `sim.css`).
- **The strategy list comes from `/api/meta`**, so adding a strategy needs no UI change. The design's "More strategies later"
  placeholder was dropped for launch.

## Independent review (two fresh subagents: engine maths, public exposure)

Fixed because of it (each has a regression test): several orders for one security in a batch could sell twice or buy double
(now one net change per security); an order retried over a data gap and ordered again could short the position; `fill=close`
filled gap-delayed orders at an open; CAGR on short runs printed absurd numbers and overflowed to a 500 (now `null` under a
year); volatility and Sharpe skipped the first session's move; no validation of fee/slippage bounds or non-positive/NaN prices
in the engine; strategies could see the future calendar and edit engine state; a rebalance on a gap day traded against a stale
price; IPv6 visitors could rotate /64 addresses to dodge the limit, and a flood of new keys reset limited visitors; no global cap
and no per-visitor concurrency limit (a few IPs could starve the site: the process is GIL-bound); cached answers echoed the
first requester's parameters; the 10 s clock started after queueing; gzip at level 9 ran in the event loop; raw unadjusted
closes were returned for any 2-session window (no UI use, so removed); non-ASCII digits and trailing junk passed the
regexes; repeated parameters were only rejected on `/api/backtest`; the trailing-slash redirect used the Host header;
DuckDB could read any file (now locked to the data folder) and would have spilled to a read-only path; `/_next/image` was live.

Left open on purpose, and said plainly:
- **Adjusted closes can still be rebuilt from legitimate runs** (one holding at 100% plus a benchmark gives two full histories
  per request, rate-limited to ~20 runs/min/visitor and 240/min site-wide, i.e. ~21k securities take days, not minutes).
  Equity curves are the product, so this cannot be closed without quotas the owner has to choose; it matters mostly if the data
  licence forbids redistribution (not checked). Cheap further steps: daily per-visitor quota, minimum window of ~20 sessions
  (also hides open prices), allow-list for the benchmark.
- One worker means the site tops out at roughly 3-6 worst-case runs a second of CPU; the global cap keeps it responsive, not fast.
- No CSP/Permissions-Policy (the theme script is inline), base images are not pinned by digest, dependencies were not audited
  against advisories newer than the lock files.
- Delisting at the last printed price may overstate or understate what holders really got.

## Options section (private, citronix pre-run)

- **Pre-run on the host, not on request.** The full run is ~6 min on 4 cores (a single HMM run over 14 years is ~1 min); citronix needs numpy/scipy/pandas
  and 1.1 GB of data. The script runs in citronix's own venv and writes JSON; the API container stays stdlib + DuckDB + PyJWT and mounts the results read-only.
- **Citronix main, unmodified, clean tree required.** The manifest records the commit. Same commit + same script/metrics code = rerun is a no-op (`--force` overrides);
  result files carry no timestamp, so a forced rerun is byte-identical (checked).
- **Separate run per period, not slices of one run.** Warm-up check (boss's question): the HMM governor (`CitronRegimeGovernor._resolve_point_in_time_spots`) preloads up to
  `lookback + 40` = 859 sessions *before* the first session from the data store (strictly earlier dates, no look-ahead): measured 859 for a 2020 start, 0 for a 2010 start
  (no earlier data exists). So 2016-2023, 2020 and 2022 start with a trained model; 2010 cold-starts inherently. The SMA-based strategies (TREND_PUT_SPREAD 50, CONDITIONAL_BXMC 50)
  only see sessions inside the run, so a sub-period starts without a trend signal for its first 50 sessions: that is also what citronix's own CLI does for any `--start`, so it was kept.
- **Stats by MICH's metrics, on NAV scaled to $10,000** (citronix starts at 100,000; the scale does not change a stat). First point = NAV after the first session, like MICH.
- **CAGR on ~1-year periods.** MICH blanks CAGR under 1 year (`metrics.py`, public simulator: untouched). 2020 and 2022 are 0.997 years, so for `years >= 0.95` (2020 = 0.997 y, 2022 = 0.988 y) the same
  formula is applied in the script and `stats.*.cagr_under_year` is `true`, so the web page can show the number. A 100-session run still gets `null`.
- **Manifest is the authority for the API.** Names are matched against its lists; file names must match a strict pattern and `<strategy>__<period>.json`; no symlinks; size and sha256 checked
  (a half-rewritten set answers 503). Re-read on change, no restart after a rerun.
- **JWT check copied from courses-annotations** (`mich_api/access.py`): fails closed, 24 h stale-key grace, one forced key refetch per 30 s. 403 for a valid token of another person.
  Unconfigured (no `CF_ACCESS_*`) = 503, never open. A partial or malformed setting is logged at start-up and disables the options routes (503); it does not stop the public site.
- **Dead end / risk:** the live compose puts the API on an `internal: true` network (no outbound route), so it cannot fetch Cloudflare's signing keys. The options routes would answer 503
  until the API gets an egress network (see `deploy/compose.example.yaml`). The task text says the API is on the shared `web` network; the compose in `~/docker-stack/mich-sim` shows it is not.
- **Publishing is all-or-nothing and touches only its own files.** The summary, JSON encoding (`allow_nan=False`) and manifest are built in memory first; then result files, then the
  manifest; only names matching `<STRATEGY>__<period>.json` are ever deleted; a non-empty directory with no manifest and foreign files is refused; `--out` inside citronix is refused; an
  `flock` on `<out>/.run.lock` stops two runs interleaving. "Current" means the same commit, same code, a clean citronix, and every file's sha256 matches the manifest.
  Not part of the idempotency key: the 1.1 GB options data itself (a data change without a commit would not trigger a rerun; use `--force`).
- Params shown as display text per the design spec (sentence-case labels, units in words); plumbing (seed, iterations, bins, sub-window) is left out. Strikes that are hard-coded in citronix
  (95/110, 80% put leg, 108% call, 40% overwrite) are not constructor params, so they are only in the strategy `description`.

## Options page (web)

- **Built to `~/boss/projects/mich-options/design/spec.md`** (mock + `options.css` copied as `web/app/options.css`, imported by the options page only, so `/` does not carry it).
- **Shared parts, not a copy of Results.** `Headline`, `ChartBlock`, `StatsGrid` (`web/components/ResultParts.tsx`) were cut out of `Results.tsx`; both pages use them.
  `ChartBlock` takes `benchDrawdown` (the second drawdown line and the `SPY −x.x%` readout) and `hint` (the drag hint); `/` passes neither, so it is unchanged.
  The API's public `series.benchmark_drawdown` exists on `/` too, which is why the flag is explicit: a first version drew it there (caught in the browser, fixed).
- **CAGR on a calendar year:** `StatsGrid minYears={0.95}` on the options page (1 on `/`): 2020 and 2022 show their CAGR.
- **Own fetch client** (`web/lib/options.ts`), not `lib/api.ts`: that one turns 503 into "simulator is busy" and 401 into "server error"; here 401 = signed out, everything else = can't reach.
  `redirect: "manual"`: when an Access session lapses Cloudflare answers a script's request with a redirect to the login host, which cannot be followed cross-origin; it comes back as an
  opaque redirect and is treated like 401. Not tested against the real Access (no tunnel here): the 401 path and the opaque-redirect path are unit-tested.
- **Phone sheet = history entry.** Opening the picker pushes a history entry so the back gesture closes it; closing by any other route calls `history.back()`. The URL is only rewritten while the
  sheet is closed, otherwise the replace would land on the wrong entry. On ≥ 960 px there is no sheet (the title is plain text).
- **Results are cached in memory per visit** (key `strategy|period`), the previous result stays up until the new one arrives, the skeleton only after 250 ms.
- **Settings are the strategy's constructor params** as the API gives them (flat, in API order; the API's `group` is not shown). The mock's strike rows ("Put strike 95% of spot") are not
  available: those are hard-coded in citronix. The delta settings of the 95/110 collar are dropped by the script when strikes-by-delta is off (they do nothing then).
- Vitest compiles TSX through its own `oxc.jsx.runtime: automatic` (tsconfig keeps `jsx: preserve` for Next).

## Options section: known limits

- **The `SPY_BUY_HOLD` benchmark is citronix's, not a total-return index.** It buys whole shares once; dividends go to cash that earns the 4.5% cash rate and is never reinvested (its description
  says "reinvestment"; the code does not do it), so its exposure drifts with the start date: SPY 2010-2023 CAGR 11.8% but 2016-2023 12.6%, and the 2010-2023 curve is not the same as the 2016-2023 one
  over their shared years. All strategies use the same share/cash accounting, so strategy-vs-benchmark is like for like inside citronix, but SPY numbers here do not match the stock side's SPY.
  Citronix is not edited; the benchmark could instead be computed in MICH from adjusted SPY prices if the owner wants it comparable.
- The SMA-based strategies' sub-period runs have no trend signal for their first 50 sessions (see above).
- **"Failed to update prerender cache for /options/meta ... mkdir /app/.next/server/route-cache" in the web log is not the API proxy being cached.**
  The proxy (`app/api/[...path]/route.ts`) is `force-dynamic` and fetches with `cache: "no-store"` (tests pin both); the API answers options with
  `private, no-store`. Real `/api/options/meta` requests never log it (checked in the deployed image on a read-only rootfs). The line comes from a
  *probe*: `GET /api/%2e%2e/options/meta` (an encoded dot-segment) resolves to `/options/meta`, matches no route, and Next serves its prerendered
  404 page with `s-maxage=31536000` and tries to store it on disk. It is only the public 404 page, no user data, and the failed write is harmless.
  Silencing it would need a writable `/app/.next/server/route-cache` (a tmpfs in compose) or a middleware that 404s encoded dot-segments; neither is worth it.

## Paper trading (private, `paper/`, branch paper/v1)

Why it is built this way, and what was found while building it. How it runs: `paper/README.md`.

- **Code and REST execute; the MCP only inspects** (spike `~/boss/projects/mich-options/mcp-vs-code.md`, accepted by the owner). Only citronix's *strategy classes* are used, at the pinned
  commit (`paper/CITRONIX_COMMIT`, vendored by `paper/build.sh` with `git archive`, so the image does not depend on the checkout). Not reused: `AlpacaPaperTradingEngine`, its data adapter, its
  order routing (random client ids, no fills, assumed expiry, silent synthetic-chain fallback).
- **Targets by diffing a strategy instance.** The strategies simulate their own fills, so each run loads the book into a fresh instance, calls `on_step` on the live chain and takes the *difference*
  in shares and positions as the request. Everything the strategy does to its own cash is thrown away: a book's cash moves only by real fills. Expiry, assignment and exercise are never modelled
  by us: they come from account activities. Positions at/after their expiry date are closed explicitly at the run (the strategy rolls on that date), never left to its model.
- **Books keyed by an id**, not the strategy code: the same strategy can run twice with different settings (part 2C). Each book keeps the strategy code, the effective settings, the citronix commit.
- **Net per symbol, send only the net, split back pro rata** to each book's request in whole units (largest remainder, ties by lower book id), every book at the same fill price. Later fills of
  the same order are split on what each book still wants. An order that both reduces and then exceeds the account's position becomes two orders (close and open) because Alpaca needs the intent.
- **Single-leg orders only.** Collars and spreads go out as separate legs, in phases (A option closes, B shares, C1 long opens, C2 short opens), each waited for, so a short call is never sent before
  its shares are in the account and a short put never before its long put. The cost: a leg can fill and its partner not. The book is then not "entered": the next run unwinds and re-enters.
- **Client order ids** `mich-<day>-<inst>-r<run>-<phase>-<n>[b]`, written to the DB before the order is sent. `inst` (4 hex chars, random at initialisation) exists because a real run showed that a
  fresh database restarts run numbers at 1 and a same-day id was already taken at Alpaca: the 422 path fetched the *old* order and booked it. Now `inst` makes ids unique across re-inits, and a
  duplicate id whose symbol/side/qty differ from what we meant to send is an `error` event and is not booked.
- **Coverage = each book's own shares**, checked on the plan, on the netted account, and again before each phase with live positions (share sales are cut while short calls still need the shares;
  new short calls are cut to what the book itself holds).
- **Reconciliation tolerance.** Paper charges small fees that are not in the activities (observed: about 5 cents per round trip of one collar). Cash drift within $2 + 5 cents per fill is moved to
  unallocated cash with an `info` event; larger, or any position difference, is `out_of_sync`. `out_of_sync` clears itself at the next reconcile that passes.
- **Stop while out of sync** is allowed only if closing the book cannot strand another book's short calls (the others still covered by their own shares, Alpaca really holds what the book would
  close, account coverage holds afterwards). Otherwise refused, with a `critical` event for @ledger.
- **Reset detection:** account number or `created_at` changed, or the last order we sent no longer exists at Alpaca (history wiped). `needs_reinit` stops everything, including Stop. Re-init
  (`POST /api/options/paper/reinit`, or `send reinit`) is only accepted in `needs_reinit` or `out_of_sync`, needs the account flat, copies `books.db` to `archive/` first and starts again with all cash unallocated.
- **Hand-off by files, not a shared database** (why: no keys and no database file in the internet-facing container, no SQLite locking across containers, a compromised API can only drop small JSON
  files into one directory). Details in `paper/mich_paper/commands.py`. The API also refuses cross-site POSTs (JSON content type + same Origin), since the Access cookie rides along on those.
- **Schedule: 10:00 ET** (30 minutes after the open: the opening auction is over and SPY option quotes are two-sided and tight; 5.5 hours before Alpaca's 15:30 expiry-day cut-off for retries and
  fills), **end-of-day mark close + 20 minutes** (SPY options trade to 16:15). SPY's close is stored with every NAV row, so "SPY since start" does not depend on another feed.
- **Minimum allocation = what the strategy itself needs**, found by running it on a fresh book and searching the amount (geometric scan, then bisection; a strategy that only opens its hedge by rounding luck, TREND_PUT_SPREAD,
  has no reliable minimum and cannot be started). It includes a 3 % SPY-rise buffer (a Start in the evening trades at the next 10:00; the real HMM-collar run bought 99 shares, not 100, and no hedge, when SPY ticked up after Start) and a 2 % cash cushion (`entry_reserve_pct`) that the strategy never sees: citronix strategies spend every dollar on shares, and a collar's put costs more than its call
  pays, so a book funded at the bare minimum could open one collar and never afford the next roll (found in testing). Start also probes the chosen amount (some amounts open nothing) and accepts 0.5 % under the
  minimum because it moves with SPY between the page and the click.
- **A new book that cannot open a leg waits.** If, at the first run, the strategy would only buy shares (SPY moved), nothing is sent and the book says so; it enters at the first run where a leg opens.
- **Order rounds.** 25 s per round (paper fills a marketable order in seconds; the indicative option quotes lag the market, and a short call sold at the displayed bid sat unfilled twice in the second real run while SPY fell):
  mid-to-touch, then the touch, then a hair through it (at most 1 % of the mid, never 2 %). Orders of a run are all settled before the next phase and before the next run.
- **Internal crosses.** Requests of two books that cancel on one symbol (one sells what the other buys) are booked between them at the mid and never sent; a mixed-sign net that only partly fills crosses the
  opposite-side books in full. Books that end up long and short the same contract (opposite sides, net sent) exist: at an assignment or exercise Alpaca moves only the net, so such pairs stay in the books until the contract expires.
- **Independent review (fresh subagent, 12 minutes, against the fake):** found one critical and four high problems, all reproduced then fixed with regression tests (`tests/test_review_fixes.py`): a failed run left orders working and the next run
  doubled the position; fills of an unconfirmed order were booked twice (once as a foreign fill); the split raised on mixed-sign partial fills and wedged every later sync; a stopping book could sell shares its own calls needed because another
  book held spare ones; plus medium/low items (stop vs working orders, one unreadable activity blocking all syncing, undeletable spool entries and FIFOs, non-finite settings, init event storm, key-id allow-list and redirects, double Start).
- **Not observed yet (stated plainly):** the field layout of OPASN / OPEXP / OPEXC / OPTRD rows on this paper account (no such event has happened), whether paper simulates expiry-day liquidation, and
  assignment. The handlers follow Alpaca's documented fields; a wrong guess ends in `out_of_sync`, not in silently wrong books. The first held expiry (the first collar expires 2027-01-15) is the real test.
- **Dead ends:** an LLM or the MCP in the execution path (see the spike); one multi-leg order for a collar (legs get random ids, no way to cap per-leg coverage, closes via `close_position` cannot carry an id).
- **Second and third independent reviews (fresh subagents, fake Alpaca).** Second: a cap that flipped an order's direction, Stop's share sale handed to another book while its calls were open, short-call/put caps not cumulative per phase,
  an unknown submit outcome marked rejected, unreadable activities never retried, blocked/refused runs never retried, NaN amount, `stopped` orders treated as terminal. Third (of the second's fixes): an internal cross booked a short call before
  its shares existed (a Stop plus a new entry on the same collar left the new book with a short call and no shares; the fuzz hit it in 6 of 400 seeds), a 429 after a 5xx on the same submit read as a definite refusal while the order was working,
  put cover ignored the cash already securing existing shorts / shorts at higher strikes / the long's expiry (now `put_cash_needed`: greedy matching per strike and expiry), `done_stops_only` ended the day's trading, one activity without a
  stamp stopped all ingestion, `sync_orders` kept polling every `done_for_day` order. All fixed with regression tests (`tests/test_review2.py`, `test_review3.py`, `test_fuzz_*.py`). Left as they are, on purpose: an immediate run (Start/Stop)
  that ends `no_data`/`open_orders`/`error` is not retried until the next scheduled 10:00 run; strategy state is saved only at the end of a successful run (looks idempotent, not proven on the real strategies).
- **A fill is booked once: held, not guessed (fix/paper-double-booking, 2026-12-24).** Cause: an order was accepted and filled but the submit answer was lost, so the order row had no Alpaca id. At the next sync the lookup by
  client_order_id failed once; ingestion saw a FILL whose order id was unknown and booked it as a *foreign* fill (to the books holding the position), and when the lookup worked the order booked the same shares again as `run`. The books ended at 100
  shares, Alpaca at 200. Fix (`engine._identify_fill`, `lifecycle.process(identify=)`): a FILL with an unknown order id is only called foreign when no order of ours in that symbol could be it. If one could (no Alpaca id yet, still working,
  or filled but not booked), the trader asks Alpaca for the order the fill belongs to and compares its `client_order_id` with our unresolved orders: ours -> the order is linked and its fills are booked at once from the order (so `booked_qty`
  keeps it to once); not ours -> it still waits until our own fills in that symbol are booked, because a foreign fill is split over what the books hold *at that moment*; the lookup failing (any error, `not found` too) -> the fill is **held**
  (`activities.handled='held'`, payload kept, retried from the stored payload at every sync however old, asked again within the same sync after the orders settle, counted in `last_reconcile.held_fills`, which makes the books `out_of_sync` with
  the reason, `fill_held` warning then `critical` after an hour). No `books.db` schema change: `handled` is a free text column. `Store.tx()` now nests (savepoints) so an order can be booked inside the ingest transaction. `_open_orders()` also
  returns filled-but-unbooked orders, so a run, Stop or a release of a stopping book waits for them. Stop and the decide run call `_heal()` after settling (retry held fills, reconcile), so a flag caused only by a held fill that settling cleared does
  not refuse the Stop or cost the run. An `unsent` order (Alpaca said not found for two minutes) keeps its book from being released and can hold a fill for one day only (ours are day orders; `sync_orders` still asks for it for two days).
  **Accepted limits:** a fill with no order id that was held stays held for good (Alpaca's rows always carry one); OPASN/OPEXC/OPEXP are not subject to the hold; a NotFound answer for a fill's own order counts as a failed lookup, so while an
  `unsent` order is under a day old a genuine foreign fill in that symbol waits (visible, self-ending); `check_identity`'s one `get_order` call is still not guarded against a 5xx (a sync then raises before it books anything, nothing is booked wrongly).
- **A book's value = its NAV (same fix).** `snapshot.py` valued shares with no stored mark at 0 (options fell back to entry price), so a $200,000 book showed $130,000 while the NAV was right. One rule now in `valuation.py` for both: no usable mark
  (missing, zero, NaN) -> the book's own entry price, for shares and options alike, and the symbol is listed in the book's new `marks_missing` (empty when all are marked); the position's own `mark`/`value` stay `null`. `_marks` no longer
  writes an entry-price fallback into the stored marks (it looked like a real mark on the page). `state.json` stays schema 1: only that one key was added to each book and `last_reconcile.held_fills`; the API serves the file as it is and the page reads typed
  fields only. The page does not show `marks_missing` (no wording asked for).
- **Fourth, fifth and sixth independent reviews (fresh subagents, fake Alpaca; this fix).** First: four high (a foreign fill booked against holdings that still included our unbooked sale, also when bigger than our lost order; Stop releasing a book whose
  identified fill was not booked, and that fill then dropped by `fill_for_stopped_book`) and two lesser (empty option snapshot valued 0, NaN mark in a position row). Second (of those fixes): one high (a known order whose fills had not been read yet counted as settled)
  and two lesser (a never-created order holding foreign fills for two days, a held fill not retried inside the same sync). Third: no critical or high; Stop/decide run refused or degraded by a flag their own settling clears, an unsent order not keeping
  its book, settling cancelling a filled order, all fixed. Tests: `tests/test_fill_identity.py` (the cases), `test_fill_identity_review.py`, `_review2.py`, `_review3.py` (the reviewers' failing tests, randomised outage runs included).

## Paper pages (web, branch paper/v1)

Design: `~/boss/projects/mich-options/design/paper/` (spec.md, mocks, shots). Build screenshots: `build-shots/` next to it. How it runs: `paper/README.md`; the rules and traps: `paper/CLAUDE.md`.

- **Two pages, real links.** `backtest` and `paper` tabs on `/options` and `/options/paper` (`OptionsBar`); the tabs row shows on desktop too (`paper.css`). The app bar was re-vendored from design-system 825b991 and MICH's `.appbar-title` side padding dropped, as the spec asked.
  `/` gets the same app-bar CSS and measured identical except the MICH link's tap target (76 -> 52 px wide, the name did not move). Nothing public links to either page.
- **Start sends the strategy and the amount only.** The spec said to send the page's settings. The page's settings are display strings ("45 days"), not parameters, and the trader starts from citronix's defaults, which are what the
  backtest ran. So the settings on the page are what starts, but the page does not echo them back. 2C (editable settings) will need to send real values.
- **Default and floor = the strategy's minimum rounded up to $100** (to the next dollar when the $100 step would not fit the free cash); cap = free cash rounded down. TREND_PUT_SPREAD has no reliable minimum, so its Start reads "Not available".
  The API's own check (0.5 % slack) and the trader's re-check still apply: the page only avoids sending what they would refuse.
- **Stop while out of sync stays enabled** (the trader refuses it by itself only when it would strand another book's calls). **Re-initialise** is a button on the paper page, behind an inline confirm.
- **Same Access handling as /options.** `fetch` with `redirect: "manual"`; an opaque redirect or 401 shows "Signed out"; anything else "Can't reach MICH". Paper API down: `/options` leaves the Start block out and works as before.
  The POST proxy (`web/app/api/[...path]/route.ts`) passes only `options/paper/{start,stop,reinit}`: JSON content type, same origin (Origin/Host check, `Sec-Fetch-Site`), 4 KB body, token forwarded.
- **Command answers.** Only the API's own `accepted`/`pending` counts as sent; a 200 from anything else is "down". After an accepted Stop the section reads "Stopping" until the book says so; after Re-initialise the button is replaced by a line until the state changes.
  The page polls every 30 s while visible; a slow older answer never overwrites a newer one.
- **Two books of the same strategy** (2C) are told apart by their start day in the list, the title and the Stop confirm. Trade rows merge the partial fills of one order by day, instrument, direction and source; two separate orders on one day in one direction also merge (known, rare).
- **Web independent review** (fresh subagent, real browser at 390/1440, mock API): 14 findings, none critical. Fixed: "Started" toast on a refused Start, a non-JSON 200 read as success, `$1,234.56` pasted as 123,456, same-strategy books looking
  identical, a partial snapshot crashing `/options`, non-OCC option legs vanishing from the table, midnight-UTC fills dated a day early, focus lost after a failed command, double submit within one task, stale refresh, malformed `#hash`, body-size check before reading.
  Not changed: Return and SPY can be from different instants during the trading day (value is live, SPY is the last close); an unknown book status hides the book.

## Composer (private: spec, compiler, worker, API; branch composer/v1)

Plan `~/boss/projects/mich-options/composer-plan.md`; design `~/boss/projects/mich-options/design/composer/spec.md`. Contract: `docs/composer-spec.md`.

- **A spec, not code.** One versioned JSON document, validated strictly (unknown keys are errors, bools are not numbers, every bound stated, every problem reported with its field path and leg
  index). The hash is of the normalised spec without its name, so a rename keeps results and the same strategy under two names is refused (`already_saved`).
- **Days to expiry is one setting per strategy** (boss, from the design): legs that expire on different days have no single "payoff at expiry". The compiler still keeps a "next due" date per leg
  (a leg that exits early waits for its cycle's expiry), but every leg picks the same expiry. **`risk_budget_pct` is for bought legs only** and means a *yearly* premium budget
  (`capital x pct x dte/365` each cycle over the ask of one contract): a sold leg's risk is not its premium, and the design's stepper says "% a year". Sold legs are sized per 100 shares.
- **Safety rules refuse, they do not fix.** Naked short calls (cover = shares held + bought calls, per 100) and naked short puts (needs a bought put at least as large) are 422s; paper level 3 allows neither.
  A leg that cancels another is refused too (`Cancels leg 1`: the design shows it as a quiet fact, but a package with the same contract twice could never trade, and silently doing nothing is worse).
- **The compiler copies the built-ins' arithmetic instead of improving it**, because the gate says "same result". Same expiry window (2/3 to 11/6 of the target = 20..55 days for 30), same
  `argmin` expiry choice, same strike choice (`nearest`, and `down`/`up` for the collar's "put at or below 95%, call at or above 110%"), the matcher for the combined net price, fees per contract,
  cash payoff at expiry, interest/dividends/replenish in the built-ins' order. Where the built-ins disagree with each other it is a spec field, not a guess:
  `execution.slippage` (the collar fills at the mid, the others pay 5% of the half spread) and `execution.no_quote` (`skip` / `use_last` / `use_last_or_zero`: what each built-in does with a contract that
  has no bid or no ask; the put-spread collar sells a no-bid call at about half its ask, which is optimistic; the default for new specs is the cautious `skip`).
- **Correctness gate** (worker/tests/test_gate.py; `worker/scripts/gate_table.py`; real data 2010-2023, the same engine and data for both sides, stats by MICH's own metrics):

| strategy | period | built-in CAGR | composed CAGR | built-in max DD | composed max DD | max NAV gap ($ on 100,000) |
|---|---|---|---|---|---|---|
| SPY_30D_95_110_COLLAR | 2010-2023 | 0.089628 | 0.089628 | -0.338434 | -0.338434 | 0.00 |
| SPY_30D_95_110_COLLAR | 2010-2015 | 0.096171 | 0.096171 | -0.140849 | -0.140849 | 0.00 |
| SPY_30D_95_110_COLLAR | 2016-2023 | 0.105473 | 0.105473 | -0.219932 | -0.219932 | 0.00 |
| SPY_30D_95_110_COLLAR | 2020 | 0.125117 | 0.125117 | -0.154830 | -0.154830 | 0.00 |
| SPY_30D_95_110_COLLAR | 2022 | -0.212956 | -0.212956 | -0.256791 | -0.256791 | 0.00 |
| PARTIAL_COVERED_CALL | 2010-2023 | 0.117771 | 0.117771 | -0.294557 | -0.294557 | 0.00 |
| PARTIAL_COVERED_CALL | 2010-2015 | 0.119954 | 0.119954 | -0.179476 | -0.179476 | 0.00 |
| PARTIAL_COVERED_CALL | 2016-2023 | 0.126597 | 0.126597 | -0.318309 | -0.318309 | 0.00 |
| PARTIAL_COVERED_CALL | 2020 | 0.159517 | 0.159515 | -0.338032 | -0.338032 | 0.24 |
| PARTIAL_COVERED_CALL | 2022 | -0.191401 | -0.191401 | -0.244903 | -0.244903 | 0.00 |
| SPY_PUT_SPREAD_COLLAR | 2010-2023 | 0.097570 | 0.097570 | -0.234193 | -0.234193 | 0.00 |
| SPY_PUT_SPREAD_COLLAR | 2010-2015 | 0.086776 | 0.086776 | -0.130227 | -0.130227 | 0.00 |
| SPY_PUT_SPREAD_COLLAR | 2016-2023 | 0.105303 | 0.105303 | -0.216820 | -0.216820 | 0.00 |
| SPY_PUT_SPREAD_COLLAR | 2020 | 0.122429 | 0.122429 | -0.221320 | -0.221320 | 0.00 |
| SPY_PUT_SPREAD_COLLAR | 2022 | -0.194033 | -0.194033 | -0.241183 | -0.241183 | 0.00 |

  Tolerance: **2010-2023 exact** (every one of the 3,491 daily NAVs equal to the cent; test asserts equality), the other periods within 1e-5 on CAGR and max drawdown. The one gap: **partial covered call, 2020 only**.
  Its built-in charges no interest on a small negative cash balance (-$90 after one roll's settlement), the composed strategy charges the collar's rate (risk-free + 2%), so the NAV differs by $0.24 on $100,000
  (CAGR 0.159517 vs 0.159515). Not matched on purpose: matching it would mean a spec switch for free borrowing, which no one should want. It never shows in 2010-2023 because cash never goes negative on that path.
  The first compiled put-spread collar was wrong (CAGR 9.96% vs 9.76%) because it skipped cycles in which the 108% call had no bid; the built-in sells it at about half its ask. That is why `use_last_or_zero` exists;
  the collar, run with that rule, is wrong the other way (it skips those cycles). Both rules are exact for their own strategy.
- **Preview** is pure arithmetic in the API (no citronix): Black-Scholes at 20% volatility, 4% rate, 1.3% yield (stated in the response). The curve is exact in shape and estimated in height. Strikes are resolved
  to whole dollars (SPY's grid) with the leg's snap rule; delta legs by bisection. Minimum capital is the paper trader's guard in closed form (whole 100-share blocks, SPY up to 3% higher, 2% cash cushion,
  $25 never spent, contracts = round(blocks x ratio)): 73.6k for a collar and 147.2k for the 0.4 call at $700 against the paper trader's own 73.9k and 147.8k (it uses live quotes). SPY's price is the last real close in the bars
  (`BarStore.last_close`), refreshed hourly; without it the preview still answers (strikes on a 100-dollar SPY, no minimum).
- **Worker = a child process behind a queue.** The timeout is enforced by killing the runner process (a thread cannot be stopped); the next job starts a fresh one (6 s). One job at a time; a person's own Run (`priority: user`)
  goes before the pre-runs a save queued (nothing running is interrupted); identical waiting jobs are joined; results are cached on disk keyed by (citronix commit, code version, spec hash, from, to). The key has one more part than
  the plan's: the **code version** (hash of compiler, runner, spec rules, result shape, MICH metrics), because without it a fix to the compiler would keep serving old numbers.
- **The API keeps no job state.** Pre-run status lives in SQLite; `reconcile` (on any read, at most every 2 s) sends what is pending, collects what finished, and re-sends what a restarted worker forgot (the cache makes that instant for finished work).
  Results of saved strategies are fetched from the worker's cache by hash and dates, and wrapped with the strategy's name: the worker stores no names.
- **Save overwrites by id**, no save-as (design note 9): a rename keeps the results, a changed spec drops them and queues the five periods again. 50 saved strategies at most.
- **Network shape for deploy:** a new `internal: true` network `composer` shared by the API and the worker only (the API also stays on `internal` for the web container). The worker has no route out, no published port, no secrets.
- **Run times** (this host, warm file cache, worker child already started; first start 5.5 s to index the data): collar 16 s, partial covered call 15 s, put-spread collar 22 s, a four-leg strategy with exits and both conditions 36 s, collar 2020 1.6 s,
  2010-2015 6 s, buy-and-hold 0.1 s (all 2010-2023 unless noted). A save's five pre-runs take about 40-70 s of worker time. Peak memory 450 MB. Timeout 240 s per job. A cold file cache (first run after a reboot) reads 1.1 GB and is slower.
- **Independent review** (a fresh subagent, 19 findings, none left unanswered). Fixed with a test each: the cover rules counted ratios but the compiler rounds per leg, so two 0.5 calls on 3 blocks sold 4 (now trimmed, and bought legs that can exit early no longer count as cover);
  a bought leg of up to 5 per 100 shares could buy several times the account (a package may now cost at most the cash plus 5% of the account); a one-sided quote was priced at half; a done run whose worker cache vanished was never re-queued; a save racing a reconcile could write
  a stale result into the new spec's rows (now guarded by the spec hash; save is one transaction); raw worker errors in the strategies list; ids with a trailing newline, JSON integers too big for a float, DEL in names and look-alike names (NFKC, no invisible characters) gave 500s or twins;
  pre-runs could fill the worker queue and refuse a person's own Run (pre-runs may take two thirds of it); a deleted or overwritten strategy's waiting pre-runs are cancelled (`DELETE /jobs/<id>` on the worker); worker HTTP got a read timeout, a 500 handler and a connection close after refusing an unread body; take-profit/stop-loss of 100%
  (could never fire) refused; the timeout default in the code now matches the docs (240 s).
  **Left as known limits:** (1) two legs that name different strikes but resolve to the same listed contract on a day (95% and 95.1% puts) are accepted; the compiler does not trade that cycle, and the preview warns when they coincide today; (2) a pre-run that fails for a transient reason (runner killed, timeout) stays `failed` until
  the strategy is saved again, nothing retries it; (3) strikes in the preview snap to whole dollars but the chains list 0.5 to 10 dollar steps depending on the year; (4) 100,000 of capital is fixed by the result shape, so ratios round differently when SPY was cheap (3 blocks at 300).
- **Not done here:** paper-trading a composed strategy (same spec, next step). The proxy and the screen came with the UI card (next section).
- **Known limits:** `when.spy_vs_sma` only sees the sessions of the run (no preload, like citronix's SMA strategies), so a 2020 run has no trend signal for its first N sessions. A composed strategy never rebalances its core (nor do the three it reproduces).
  Early closes use the day's mid to decide and the natural side to trade; a contract with no usable quote that day is retried the next. The IV condition uses the 30-day ATM IV whatever the legs' expiry. Exits are not drawn in the payoff.

## Composer UI (web: `/options/compose`, Mine in the picker; branch composer/ui)

Built to `~/boss/projects/mich-options/design/composer/spec.md` (the mock's classes and CSS are ported as they are: `web/app/compose.css`). What the build chose, and where it differs from the design:

- **The draft is the API's spec.** Nothing is translated on the way to `POST /api/options/preview`, `/run` or `/strategies`; the controls keep values inside bounds the API accepts, the API stays the authority (a refusal shows as facts on the rows).
  The sentence, code line, minimum capital, curve, per-leg strike and premium, and the facts all come from the preview (asked 150 ms after the last change, the first one at once; an older answer never overwrites a newer one). The auto name is the one thing the
  page writes itself (the API has none): `autoName` in `web/lib/compose-draft.ts`.
- **The shape while you drag.** The client draws the curve from the last preview's per-leg strike and premium (`localCurve`, pinned to the API's curve by fixtures captured from the live preview: within 0.05% of capital, the gap is the API's whole-dollar strike) and the API's own curve replaces it when it
  answers. The same function draws the shape for a draft the API refuses (the sentence and minimum then stay at half strength: they are the last good ones). Moving a strike keeps the leg's old premium until the answer, so the shape can step a little when it lands; the 220 ms morph hides it.
- **Deviations from the design, and why:**
  1. `Cancels leg 1` blocks Run (the design says it does not): the API refuses a leg that cancels another with a 422, so Run would fail. It shows red like the other blocking facts.
  2. A sold leg's Profit and a bought leg's Loss go to 90, not 500: the API refuses 100 and over for those (they could never trigger). The defaults follow the side (50 for sold profit and bought loss, 100 for the other two); switching the side clamps the number.
  3. Switching a leg's side or type drops its `snap` (back to `nearest`); changing only the number keeps it, so a template's 95% put still snaps down.
  4. The y range of the shape snaps to 10/20/30% as designed and goes on to 50/100/200% for a leveraged shape (the design would clip it flat at 30%).
  5. A fact the API raises for the whole strategy (not a leg), such as `Costs about 6% of capital a cycle ...`, shows as a quiet line under the Legs list; `No legs to switch` stays on the condition row.
  6. A saved strategy's Settings on `/options` are built from its spec in the design's words (`Holding 100% SPY`, `Buy put 90% · 1 per 100`, ...), not from the API's `params` text; the page fetches the saved list once for that.
  7. A saved strategy still being run on its five periods shows the skeleton on `/options` and looks again every 3 seconds; one whose periods failed says `This period did not run` (the design has no such state).
  8. Keyboard focus on opening an editor goes to the first control (Buy, or the strike handle for the holding), as in the mock.
- **Dirty means a different spec hash, not a different object.** `Saved` turns back from `Save` when the draft is the object that was saved or loaded, or when the API's `spec_hash` for it equals the saved one (so undoing an edit counts). Save overwrites the saved strategy (no save-as in v1, as designed).
- **Overlay.** A standard period uses the other strategy's stored result; other dates run it (a saved strategy by id, a built-in only if a template reproduces it: three do), and it needs the very same sessions as the result or it is refused. A built-in with no spec (7 of the 10) is listed but cannot be picked for custom dates.
- **Result handling.** Run keeps whatever result was there while it works; it is dimmed after any change with `Before your last change · Run again`; a run is followed once a second (queue position, then running with a local clock), five failed asks in a row or a job the worker forgot end it. The result is not kept across a reload (only the draft is).
- **Proxy.** One body limit per kind (paper commands 4 KB, composer 16 KB = the API's), the same JSON and same-origin checks for POST and DELETE, DELETE only for `MINE_` plus 8 hex digits, run ids 16 hex digits, GET `options/preview` stays a 404.
- **Dead ends.** A background browser tab never fires `ResizeObserver`, so a chart read 0 px wide until the tab came to the front (a test-harness artifact; real tabs are visible). A first version of the shape's tween handed it a new zero-curve every render while there was no preview yet (an endless re-render): the flat line is one constant.
- **Review (a fresh subagent, 105 steps, own stack on 8205/3205, Chromium at 390/320/1440, Day and Dusk, plus the proxy with curl).** Found: a stored draft with a leg of the wrong shape crashed the page on every reload (`isSpec` now checks every number the page formats, and `error.tsx` drops the draft); a reload lost an unsaved edit of a saved strategy (`chooseOpening`: a stored draft of the same `?id=` wins); a strategy deleted in another tab left Save and Delete stuck (404 now unlinks it, the next Save makes a new one); an offline preview left `Saved` and the old sentence looking current (a failed ask claims nothing and is retried every 3 s); Shift+Tab put focus under the phone's sticky shape (`scroll-padding-top` follows the shape); Run could be pressed before the preview had answered (it waits for it). Also fixed: a failed run's line staying after an edit, `Waiting · 0 ahead`, the overlay restarting after Save/Delete, no sign that an overlay is loading (the select dims, `aria-busy`), the sentence's `aria-live` re-announcing every drag step, the changed-word underline never fading under reduced motion, a failed period shown as the skeleton, the previous strategy's sentence showing for 150 ms after picking a template. Pinned by `tests/compose-state.test.ts` and `compose-draft.test.ts`. Left as is: the `role=radio` buttons are separate Tab stops (the same pattern as the rest of `/options`), and Save is off for a rename-only change (the API's spec hash ignores the name; v1 has no rename). The reviewer could not exercise a failed run, the 50-strategy limit or a screen reader.
- **Not tested:** `ComposePage`, `usePreview`, `useRunner` and `useOverlay` themselves (React effects) have no unit tests; their decisions live in `lib/compose-state.ts` and `lib/compose.ts` (tested) and the page was driven end to end in a browser.

## Composer on QQQ (spec version 2, a symbol-aware engine; branch composer/qqq)

Plan `~/boss/projects/mich-options/qqq-plan.md` (step 2: the engine; the data and the screen are separate cards). One underlying per strategy, SPY or QQQ. citronix stays unedited.

- **Engine path: a MICH-side mixin, no citronix edit, no upstream PR needed.** What citronix hard-codes to SPY (the vendored commit): `HistoricalStrategy.shares` keeps shares under the ledger key `"SPY"`
  (`runner/historical_engine.py` ~618-628); every strategy reads dividends as `InstrumentMaster.get_dividend("SPY", day)`; `_settle_expirations` and `_evaluate_early_assignments` pass `{"SPY": spot}` to
  the lifecycle manager (which then cannot find the spot of a QQQ contract: `MissingExpirySpotPriceError`); `SPYBuyHoldStrategy` is the only benchmark; `DEFAULT_SPY_FIXTURES_DIR`; `InstrumentMaster`'s QQQ table
  starts in 2020 and is partly projected. What is already symbol-neutral: the data store (it reads any folder), the option ledger, `ExecutionMatcher`, `OptionLifecycleManager` (it takes the symbol from each contract's
  OCC code), the metrics. So `worker/mich_worker/underlying.py` is a small `SymbolMixin` (shares key, `_dividend`, the engine's `_evaluate_early_assignments` copied with the symbol as a variable) and
  `SymbolBuyHold`; the compiled strategy and the benchmark use it. Spike first (card comment): on citronix's synthetic QQQ_2024 the unmodified built-in collar dies at its first expiry; the composed QQQ collar and
  citronix's own collar logic with the same plumbing agree on all 252 days.
  **Fragility, stated plainly:** `_evaluate_early_assignments` is a ~35-line copy of citronix's, so a change upstream to that method will not reach us on its own. The real SPY gate cannot catch drift in its assignment branch: no early assignment happens in any of the three
  2010-2023 runs (0, counted). That branch is pinned by `test_the_mixins_early_assignment_is_citronixs_own...` (citronix's collar against the composed collar on a synthetic rally with large ex-dividends: the same assignment events, NAV and shares) and was read line by line against citronix's by the reviewer. **An upstream PR would remove the copy** (not opened, for Boss to decide): give `HistoricalStrategy` a
  `symbol = "SPY"` attribute used by `shares`, the dividend lookups, `_settle_expirations` and `_evaluate_early_assignments`, add a `BuyHoldStrategy(symbol)` next to `SPYBuyHoldStrategy`, and keep `SPYBuyHoldStrategy`/the SPY built-ins as `symbol="SPY"` subclasses.
- **Per-symbol data (`worker/mich_worker/symbols.py`).** SPY exactly as before (citronix's fixtures, `CITRONIX_HISTORICAL_DATA_DIR`). Any other symbol: `$MICH_OPTIONS_DIR/<SYM>/*.parquet` (default `/data/mich/options`, mounted read-only; the same per-session
  schema as SPY's). No folder = the symbol is not served (the API sees it missing in `/healthz`). `DGS3MO.csv` is shared and handed to each store explicitly: citronix finds it two folders above the data
  folder, which `~/data/mich/options/QQQ` does not have, and without it every QQQ run would silently use a flat 4.5% (a test pins that QQQ's rates are SPY's). The first and last session of each symbol are read from the data
  and reported in `/healthz` (`runner.symbols`); the API validates dates against them (`spec.check_dates(from, to, symbol, known)`); the last day is never later than 2023-12-29. Data reaching past 2023 is refused for any
  symbol (it is citronix's synthetic set): the worker does not start, as it did for SPY.
- **QQQ dividends: a sourced, documented series.** `worker/mich_worker/data/dividends/QQQ.csv` (50 ex-dates, 2012-03-16 to 2023-12-27), rebuilt by `worker/scripts/fetch_dividends.py` from two free public sources with no
  key: **Nasdaq** (`api.nasdaq.com/api/quote/QQQ/dividends`, five decimals, the issuer's amounts; from 2012-06-15) and, for the three 2012 dates Nasdaq lacks (03-16, 09-21, 12-21), **Yahoo Finance** (chart API,
  3 decimals). Where both have a date they agree to 0.002 (the script stops otherwise). Checks done when it was made (2026-12-15): Yahoo's SPY series equals citronix's hand-kept SPY table on all 48 ex-dates 2012-2023
  to 0.000 (so the method and the date convention are right; `fetch_dividends.py SPY --check` repeats it); **Alpaca's corporate-actions feed** (paper keys, read path) agrees with the QQQ file on the 32 dates it has
  (2016 onward: it has nothing before 2016, lists 2022-09-19 twice, and differs by 0.002 on 2018-06-18 where Nasdaq and Yahoo agree). Alpaca alone was not enough (no 2012-2015); citronix's own QQQ table was not used
  (it starts 2020). Includes the 2023-12-27 distribution (0.21584; cash paid to holders, flagged special by Alpaca). The series is installed into citronix's instrument master in the worker's runner process
  (`InstrumentMaster.register_instrument`); SPY keeps citronix's table, so no SPY number can move. The file is part of the cache's code version, so a corrected series invalidates stored results.
- **Benchmark = buy and hold of the same symbol** (`SymbolBuyHold`: the same lines as `SPYBuyHoldStrategy`, dividends kept as cash at the T-bill rate, so QQQ's benchmark is not total return either, same as SPY's).
  For SPY it equals citronix's `SPYBuyHoldStrategy` on every one of 3,491 days (a test). Result header: `QQQ_BUY_HOLD` / "QQQ buy and hold".
- **Spec version 2.** `underlying` (SPY | QQQ, default SPY), `core.pct`, `when.vs_sma`. Version 1 is read as SPY in memory, every time; saved strategies are never rewritten. Two consequences handled in code:
  the hash of a version 1 spec is now the hash of its migrated form, so the `spec_hash` column of old saved rows differs from what the code computes; the API therefore never looks anything up or compares by that column (it hashes the spec it
  reads: `Composer._hash`), and a save of the same strategy is still refused as `already_saved`. Old worker cache entries are unreachable anyway (the code version changed) and are re-run on demand.
  The API answers version 2 only, so the web client was renamed to match (mechanical: `core.pct`, `when.vs_sma`; a draft in `localStorage` from the old page is migrated on read). No new screen: the picker, QQQ templates and wording are the UI card.
- **API.** Validation, sentence, code line, settings label, preview (own volatility and yield assumptions per symbol, stated in the response; the spot is the symbol's last close in the MICH bars) and the benchmark follow the symbol.
  A QQQ run is checked against the worker's QQQ window (422 `from`/`to`; 422 `underlying` when the worker has no QQQ data; 503 when the worker cannot say). `/api/options/meta` > `composer.symbols` says what can run today.
  A saved QQQ strategy's standard periods are clipped to its data (the "2010-2015" run starts at QQQ's first session; a period with no data fails with a reason, the rest still run). The period label on the page is not changed here (UI card).
- **Gate A (SPY unchanged).** The three built-ins still equal their specs: 2010-2023 exact (every daily NAV), other periods within 1e-5 (output in the card's report). Stronger: the composed NAV curves of the three templates over the five standard periods are
  byte-identical to those of main before this branch (sha256 of 15 curves), and the preview of the three captured fixtures is unchanged except `spec`, `spec_hash`, `underlying`.
- **Gate B (QQQ collar through the composer = citronix's collar on the same data): harness ready, real data pending.** citronix's "parameterized collar" (`strategies/collar.py`, takes `underlying_symbol`) is not a strategy the engine can run: it writes orders with
  made-up OCC ids and `round(spot * 0.95, 1)` strikes, not listed contracts. So the reference is the collar citronix does run, `SPYCollar95_110Strategy`, with its `on_step` untouched and only its three "SPY" spots pointed at the symbol
  (`worker/tests/gate_kit.py: reference_collar`; the dividend name is aliased for the length of the run). `worker/tests/test_gate_b.py`: on a made-up stand-in for QQQ (the synthetic QQQ_2024 moved into 2023, tests only, never served) NAV is identical on all 90 days;
  on real QQQ it parametrises the five standard periods and skips until `~/data/mich/options/QQQ` exists; `worker/scripts/gate_b_table.py` prints the table for the report. What this proves: the plumbing and the composer's collar logic on the symbol. What it cannot prove: the data.
- **Independent review** (a fresh subagent, 16 findings, none left unanswered). Fixed with a test each: one bad QQQ folder stopped the whole runner and took SPY down (now an unusable non-SPY folder is reported in `/healthz` > `runner.problems` and left out; SPY alone
  is still required); a folder holding another symbol's files, or data that starts before the dividend series, was served as QQQ (now refused); a stray `DGS3MO.csv` two folders above the data would have replaced SPY's rates (the rates are now always read from SPY's file);
  a stored spec this version cannot read made the list, meta and every save a 500 (now skipped and logged); a QQQ strategy saved while the worker had no QQQ data was accepted and its five periods failed for good (now 422 on save, and a worker that cannot say what it has leaves pre-runs pending instead of failing them);
  a clipped period of under 30 days is "no data in this period", not a worker error; `/api/options/result` said 404 "failed" instead of 503 while the worker was restarting; `/healthz` lost the symbols during a runner restart; the result screens labelled
  QQQ numbers "SPY" (the benchmark's name now comes from the result); version 1 error messages used version 2's words.
  **Left, stated:** (1) the engine is built with citronix's default `dividend_yield` 0.015 for every symbol; it only prices a held contract that is missing from that day's chain (about 1.3% of the mark for QQQ) and is the same on both sides of Gate B, so it was left (SPY must not move).
  (2) Gate B's reference shares the mixin with the code under test, so a QQQ-only bug in the mixin would cancel; the mixin is checked against citronix's own code on SPY (Gate A, `SymbolBuyHold` vs `SPYBuyHoldStrategy`), not on QQQ. (3) The three 2012 rows of the dividend file that come from Yahoo are rounded to three decimals (error under 0.0005 a share, about 0.04% of that year's yield).
  (4) The web still says "SPY" in the composer's own words (Holding, "SPY only", the shape's axis, conditions): that is the UI card's; the result screens' benchmark name already follows the result.
- **Risks and limits.** (1) No real QQQ data was available, so nothing here has run on it: every QQQ result so far is on synthetic chains. The ingest card must check the OCC symbols (SPY's data has no padding: `QQQ240209C00346000`; the synthetic set pads to `QQQ   240209C00346000`, which both parse),
  the `underlying_price` column, bid/ask sanity, and the first/last session (the API's QQQ window comes from the data). (2) `InstrumentMaster` is process-wide: the install happens in the runner child only; the paper trader is another process and unaffected.
  (3) The preview for QQQ uses today's price ($630-ish: one block is $63k), the backtest the price of each day (QQQ cost $25-$100 in 2012-13): as for SPY, the minimum capital is for today. (4) Preview assumptions for QQQ (25% volatility, 0.6% yield) are round numbers, stated in the response, not fitted.
  (5) Two stores are indexed at start (SPY 3,491 files, about 6 s, plus QQQ's); memory is one column of spots per store.

## QQQ data and screen (branch composer/qqq-data-ui)

Plan `~/boss/projects/mich-options/qqq-plan.md` step 4. Design: `~/boss/projects/mich-options/design/composer/qqq/spec.md`. Build screenshots (390 and 1440, Day and Dusk): `.../design/composer/qqq/build-shots/`.

- **Ingest (`worker/scripts/ingest_optionsdx.py`).** OptionsDX QQQ end-of-day files (144 monthly .txt in 20 .7z, one row per strike with C_ and P_ columns side by side) become citronix's per-session parquet
  (`~/data/mich/options/QQQ/<date>.parquet`, the SPY schema, 16:00 New York as 20:00/21:00 UTC). It **reuses citronix's own `KaggleSPYIngestor`** (vendored, unedited) for the writing, OCC symbols and quarantine, so the files match the SPY set
  by construction; the script adds the vendor-specific part (split calls/puts, the rules below). Rules, each counted in `docs/qqq-ingest-days.csv`:
  R1 a quote date that is not an NYSE session is dropped whole (12 dates: Sandy 2012-10-29/30, 2018-12-05, nine 2022 holidays);
  R2 bad strike/spot or a repeated (date, expiry, strike) row is dropped;
  R3 a side is written only if ask > 0 and ask >= bid (one-sided, bid 0, is kept);
  R4 empty IV/greeks get citronix's defaults (IV 0.20, delta +-0.50), as in the SPY set, vendor IV <= 0 kept;
  R5 nothing else is invented.
  Result: 3,005 sessions of 3,018 NYSE sessions 2012-2023 (13 days the vendor has no file for; SPY's set from the same vendor lacks the same 13), 99.46% of contract quotes written. Report: `docs/qqq-data-quality.md` (regenerate with the script's `report`).
  Run: `ingest --replace --days-csv docs/qqq-ingest-days.csv` takes about 3 minutes; it stages inside `--out`, verifies the files against the rules, refuses to publish nothing or fewer sessions than the folder it replaces (`--allow-shrink`), and keeps the old folder as `QQQ.prev`.
  The raw archives are kept, so a re-run reproduces the folder (a second run produced 3,005 files equal to the installed ones). Tests: `worker/tests/test_ingest_optionsdx.py` (rules on a small month, a whole 7z-to-parquet run, DST, the refusals; needs `7z`).
- **Chain price vs official close.** The chain's `underlying_last` is the 16:00 quote, not the close: against MICH's bars (from 2016) the median gap is 0.009%, the largest 0.88% (2020-03-13). The engine uses the chain's price everywhere (as for SPY); nothing is adjusted.
- **The strike a leg gets.** A leg is "a percent of spot"; where the chain has no strike on the right side of the target in the expiry the engine picks, `pick_row` takes the nearest listed one, so a "110% call" can be further out.
  The data-quality report has a table per year (how often and how far); the early years have sparse far-out strikes. It is in the report only, not on the screen (no warnings in the UI: owner decision).
- **Dividend window (`worker/mich_worker/symbols.py`).** QQQ's first 2012 ex-date is 2012-03-16, after the data starts (2012-01-03), which the "data starts before the dividend series" refusal read as missing dividends.
  A dividend file may now say `# covers: A..B` (the window it was fetched over; QQQ: 2012-01-01..2023-12-31, written by `fetch_dividends.py`). The window is checked against the file's own ex-dates (an untrue claim is an error) and against both ends of the data.
- **Gate B on real data: exact.** The QQQ collar through the composer equals citronix's collar logic on the same data on all five periods, max NAV gap $0.00, 0 early assignments on both sides (`scripts/gate_b_table.py`): 2012-2023 CAGR 0.158338 / max DD -0.325227;
  2012-15 0.174962 / -0.141928; 2016-23 0.136779 / -0.366694; 2020 0.297943 / -0.208180; 2022 -0.259020 / -0.275574.
  The reference shares the mixin, so `scripts/gate_b_checks.py` adds independent checks (`docs/qqq-gate-b-checks.md`): the benchmark against a series rebuilt from MICH's bars and the dividend file (end value within 0.005%; to the cent with the chain's own price),
  a collar cycle traced by hand against the chain, and the chain's spot against the bars on 20 random days. Gate A (SPY) unchanged: the three built-ins equal their specs (2010-2023 exact; the known cell PARTIAL_COVERED_CALL 2020 is $0.24).
- **Code line leads with the index** (`QQQ · +P95 −C110 · 30d`; SPY too); saved strategies carry `underlying` in `/api/options/meta`, so Mine shows the index quietly.
- **The screen.** Index segment (SPY | QQQ) on Start and in the composer (not drawn when only one index is served); switching keeps the whole spec, clamps custom dates to the draft's own index's data, and relabels the period chips (`2012–23`; the chip keys are unchanged, so pre-runs and links are).
  A saved strategy switched to another index is a draft with **Save as new** (no Delete); switching back reads Saved again. Words follow the index (Holding, benchmark, payoff axis, settings).
  A cross-index overlay (an SPY strategy or SPY buy and hold on a QQQ run) is laid on the run's dates by carrying the other series' last value over a day it has no session; its first and last session must be within 7 days of the run's (each vendor file has its own holes).
  An overlay that cannot be laid over the run's dates stays listed but disabled. The head and the payoff chart take the index from the preview they show, so a switch never shows the new name over the old index's numbers.
  Files: `web/lib/symbols.ts`, `web/components/compose/IndexBlock.tsx`, `useOverlay.ts`, `web/lib/overlay.ts`.
- **Deviations from the design:** (1) disabled overlay options (the design lists them as normal ones; running a strategy with no stored result over those dates takes minutes);
  (2) the Index block is not drawn when only one index is served;
  (3) on a QQQ strategy's `/options` page, SPY rows on a chip that starts before QQQ's data showed a dash instead of their longer-window numbers (design note 3 covers only the other direction, QQQ rows under SPY chips, shown as they are); **replaced by window-matched numbers, see "Window-matched pre-runs" below**;
  (4) `?index=` is honoured with `?t=` (or on Start when no draft is kept), either case.
- **Independent review** (a fresh subagent: 17 findings, 7 deviations). Fixed, with tests where code: the dividend-window change was uncommitted; the ingest wrote the repo's per-day table on every run, kept only the last month's quarantine file,
  could publish an empty or shorter folder, and had no tests; a stale stored result made the overlay fail instead of running; the overlay failed when the other index lacked the run's first or last day; the head showed the new index's name over the old preview;
  the custom-date clamp followed the Start selection, not the draft; `?index=qqq`; a leftover switched draft hijacked `?id=`; a long legend label overflowed at 320 px; SPY rows under a QQQ page's 2012–23 chips; the report did not match the generator and had no strike table.
  **Left, stated:** no hook-level test of `useOverlay` (its rules are pure functions with tests); an overlay run already started is not cancelled on the worker when the person changes the overlay quickly (the answer is ignored; the queue spends 10-40 s);
  `gate_b_checks.py` re-implements citronix's convention for the benchmark, so it checks the arithmetic and the price source, not the convention.
- **Risks.** (1) The vendor says <1% field error and >99% completeness and shows no redistribution licence; the data stays on the host. (2) The IV placeholder (0.2) rows exist in this set as in SPY's (counts in the report): a strategy that reads IV on them sees a placeholder.
  (3) Results from 2012-13 rest on sparse far-out strikes (strike table in the report). (4) Deploy: mount `~/data/mich/options` read-only at `/data/mich/options` on the worker; with no QQQ folder only SPY is offered.

## Window-matched pre-runs (the picker on a QQQ page; branch composer/qqq-matched)

- **Problem.** The chips keep their ids on every index but relabel (`2010-2023` is `2012–23` on QQQ). An SPY row under that chip holds its 2010–23 numbers, so on a QQQ page it sat under a label that is not its own: a dash (the
  deviation above), i.e. an empty list on the first thing you see when comparing. Max drawdown also could not be compared (SPY's 2011 fall is not in QQQ's window).
- **Decision: run the SPY strategies over QQQ's window.** For every index P and every chip that starts before P's data, each SPY strategy (the 10 built-ins, SPY buy and hold, every saved SPY strategy) is run from P's first
  day (taken from the worker's `/healthz`, i.e. from the data) to the chip's end: today `2010-2023` -> 2012-01-03..2023-12-29 and `2010-2015` -> 2012-01-03..2015-12-31, 20 runs for the ten built-ins plus 2 per saved SPY
  strategy (buy and hold comes free with each built-in's run: the same engine run carries it). Chips that start inside both windows (2016-23, 2020, 2022) need nothing.
- **Reverse direction unchanged** (design note 3, spec §8): QQQ rows on an SPY page under `2010–23`/`2010–15` show their own 2012-start numbers, no mark. Not like for like (max DD especially), accepted by the spec; the API gives the web
  everything it needs to change that.
- **Where it runs.** On the worker, as a new job kind: `POST /jobs {builtin: <key>, from, to}` runs citronix's built-in class (default parameters, SPY data, citronix's own SPY buy-and-hold class, one engine for both, as
  `scripts/run_options.py` does: pinned by `test_runner.py`, which compares the worker's 2020 run of two built-ins with the host script's published files, series and stats exactly). A built-in's cache key is `sha256("builtin:KEY")`;
  the job's summary also carries the benchmark's numbers. Saved strategies go through the normal spec path. New priority **`background`**: behind a person's Run and behind a save's own pre-runs (nothing running is interrupted).
  `mich_composer/builtins.py` holds the key -> class list (a test pins it to `run_options.STRATEGIES`; `run_options.py` itself is not edited, its file is part of the host pre-run's "is it current" check and editing it would make the host rerun all 55).
- **API side** (`mich_api/matched.py`, called from `Composer.reconcile`, after the strategies' own runs, one pass at a time under a lock): table `matched_runs(subject, symbol, period, ident, window, version, status, numbers..., attempts)` in
  `composer.db`. A row is stamped with what it is for (the strategy's spec hash or `builtin`, the window, the worker's `<citronix>-<code version>` from `/healthz`); a stamp that no longer matches (spec overwritten, QQQ data changed, new worker
  code) queues it again and the old numbers go at once; a row is only written while its stamp is still what the current plan says, and never over a finished one (a save that lands mid-pass cannot get the old spec's numbers).
  A save that changes a spec drops that strategy's rows in the same transaction (so the old numbers are gone even if the worker is down); a delete or overwrite cancels waiting runs; a rename keeps them. At most 3 are on the worker at a time so a
  save's pre-runs and a Run are never behind a wall of them. A failed run (a timeout, a worker hiccup) is queued again after 10 minutes, 3 tries in all, then stays failed; a 404 for a job (the worker forgot it) sends it again, other worker errors wait (15 minutes without a good answer = a failed try), a 429/5xx on sending waits without using a try.
  A pass plans only from facts it could read (one `/healthz` answer for bounds and version, the manifest for the built-in list): if either is missing the table is left exactly as it is, never emptied. Only one pass runs at a time, and a read that finds one running skips the part (the loop does it), so a page never waits for the worker.
  The numbers served for a saved strategy count only if the row is of its current spec hash.
  **Driven without a viewer:** the app's own Composer is reconciled by a small background loop every 5 s (`main.drive`; `reconcile` is cheap when nothing is open, and also runs on any read, at most every 2 s), so a deploy fills the picker
  without anyone opening the page. The page also asks for the meta again every 5 s while `matched_pending` > 0.
- **What the page reads.** `/api/options/meta` gains `matched: {QQQ: {period: {strategy | SPY_BUY_HOLD: {cagr, max_dd}}}}` (done runs only) and `matched_pending` (how many are still to go). `StrategyList` (`web/components/OptionsPicker.tsx`): when a row's index starts earlier
  than the page's and the chip starts before the page's data, it reads `matched[page index][chip][key]`; no entry = a dash, i.e. **a dash only while the run is pending (or failed)**. Everything else reads `summary` as before.
- **Not done:** the overlay (Composer result) still lists a built-in only from its stored standard-period result, so a built-in cannot be overlaid on a QQQ run of 2012–23 (its window result sits in the worker cache and could serve it; it is
  not wired). Rows are not marked as "re-run over 2012–23": the chip label says so and no mark was designed. A run that failed three times stays a dash with no reason shown.
  SPY buy and hold's window numbers come from the built-ins' runs, so with no built-in listed (or all of them failed) that row is a dash too. A QQQ strategy's page while the worker is down labels its chips 2010–23 (the API reports QQQ unavailable; as before this change).
  An independent review (fresh subagent) found: the page did not drive the runs (now the loop and the poll), an old spec's result could land on a new row and old numbers outlived an overwrite while the worker was down, failed runs were never retried, a stuck poll answer held an in-flight slot for ever,
  `builtins.py` was not in the worker's code version; all fixed with tests. A second pass over those fixes found: one unreadable manifest or health answer could empty the table (now the pass leaves it alone), a worker answering 500 for a job starved the other rows, reads blocked behind a pass, the page's poll restarted the result fetch every 5 s (a poll that finds nothing new keeps the meta object), a save racing a pass could show the old spec's numbers for a moment; all fixed with tests.

## Sentiment page v1 (replaced by the Futures pages v2 below; the page and its route are gone, what still holds is kept)

- **What and why.** A private page that shows which way futures are trending and how big funds are positioned (plan: `~/boss/projects/mich-sentiment/plan.md`; design: `.../design/spec.md`). The data job is `histdata/futures`; the API only reads its `sentiment.json`.
  The plan's scope change (user, 24 Dec: "a ui problem, not a data problem; I want them all available") means all 130 symbols the vendor sent are on the page, none filtered out, and a symbol added later appears with no code change.
- **The API serves a trimmed copy, not the file.** The file carries the job's quality flags (repeats, stale, no volume, bad bars), how each name was identified, the CFTC dataset and code, the last close and the summary's wording. The owner wants no warnings anywhere, so the
  API validates the document (`shape()`), keeps the fields the page uses and drops the rest. A malformed file is 503, not a half answer: the page can trust every field. The check is strict on purpose (a NaN, a duplicate symbol, a chart whose dates and closes differ in length, a headline symbol
  that is not in the data all fail) because the page reads these fields without guarding each one. Cost: when the job adds a field the page should show, `shape()` must list it (a test pins the field set).
- **One request, no `?chart=ES`.** The spec allowed serving charts per market if the page felt slow. 0.7 MB raw is 110 kB gzipped (the API's GZip middleware; the Next proxy hop is not compressed, Cloudflare compresses at the edge). Parsing 0.7 MB is a few ms on a phone and the page then opens any market with no second
  request, so the simple way stayed. If the vendor window grows (252 sessions today) or the count of symbols doubles, revisit: the cut is one line in `shape()` plus one fetch in `MarketOpen`.
- **Light on a phone with 130 rows:** the rows of a closed "N more" are not rendered (110 of 130 sit in them), `<details>` is controlled by state, a chart is drawn only for the open market (one SVG, 3 paths), search runs on the client over data already loaded.
- **Placement rules (`layout()`).** Headline rows come from the `headline` list in its order (not from a market's own `headline` flag: a flagged market missing from the list still gets a row). A market with `main` present and not headline sits only under its main market's "Also listed";
  main-of-main chains resolve to the root and a loop keeps its own rows, so nothing can vanish. Unknown groups follow the known four; unknown subgroups follow the known ones A-Z, `Unidentified` last under the heading `Other`.
- **Search** is the spec's ranking (exact code, exact ETF, code prefix, ETF prefix, a word of the name, the name containing it; ties: main before smaller listing, headline, A-Z). A test proves for every symbol of a synthetic set, and of the real file when present, that its exact code puts it first.
- **Page words.** The page does not show `summary.text`; the heading is the fixed "Market futures" in every state (2026-12-24, owner: the verdict headline "Leaning to safety" read as editorial); the lean marker still shows the reading and is left out when there is none. `No data yet` is shown only for the API's own `sentiment_unavailable` 503; the 503 the Access check gives when it cannot fetch keys is "Can't reach MICH".
- **Small differences from the mock.** Three Iconoir arrows added to `lib/icons.ts`. The two small-phone tab rules (four words on one row down to 320) went into `paper.css` beside `.opt-tabs`, since every options page has the tabs (the spec allowed either); on phones under 375 px the three older tabs get a slightly
  tighter gap. The search sheet is not a history entry (the phone's back gesture leaves the page; Cancel and Esc close it): the existing `/` sheet does the same. Focus returns to the field that opened the sheet, also on a phone where a tap does not focus a button.
- **One-line rows from 1360 px, not 960 (a deviation from the spec, found in review).** The spec switches to the one-line row (trend | name | ETF | Day | Week | Month | Funds | 3 years) at 960. Its columns need about 820 px and the results column is only that wide from about 1360: at 960-1359 the page
  scrolled sideways and names wrapped to four lines over the ETF text. The left column (reading, search) still appears from 960; between 960 and 1359 the rows keep the phone's two-line shape in the wider column, and an open market stacks its chart above its facts (side by side from 1360).
  The design folder's shots are 390 and 1440 only, so nothing it shows changed. If @fancy wants a middle layout (say, hide the ETF and strip columns at 1100), that is a CSS-only change.
- **Not shown, by design:** the job's flags, a stale-price note, the data vendor. Nothing on the page says "estimate" or "may be"; the `last 6 Feb` note on an ended market is ordinary metadata.
- **Refresh.** The page loads once; coming back to the tab after 30 minutes loads again (the data changes once a day). A refresh that fails on the network leaves what is on screen; one answered "signed out" or "no data yet" replaces it (that is the truth now).
- **Deploy shape.** API container: `MICH_FUTURES_DIR` + the folder mounted read-only, no vendor key (the key stays on the host with the job). Mount the folder, not the file (the job renames a new file into place). The folder also holds `bars.parquet` and `cftc.parquet` (vendor data, private);
  the API never opens them.

## One check command (`just check`, `just check-full`; branch chore/check-command)

- **Why.** Checking a change meant assembling the api, web, worker and paper commands (and the vendor and PYTHONPATH settings) from the old single CLAUDE.md. Now: `just check` (quick, while building), `just check <area>`, `just check-full` (before handover). The logic is `scripts/check.py` (standard library only); the `justfile` is two lines on top of it.
- **What quick means was decided from timings** (one suite alone, this 8-core machine): api 150 s, worker 14 min (gates 8 min), paper 150 s, web tests 6 s + tsc 16 s + build 38 s, histdata tools 1-12 s each. Quick leaves out: real-data tests, the worker's gates, tests over 3 s (api) or 5 s (worker; each is a heavy backtest or a worker round trip), and the paper fuzz files (271 seeded sequences, about 100 s). The leave-outs are named lists in `scripts/check.py` (`slow`); no test was edited, deleted or skipped, and `check-full` runs all of them. A new slow test lands in quick until someone adds it to that list.
- **Parallel, and sharded.** The areas run at the same time, and the big pytest suites are split into groups of files that run as separate processes (no xdist: it would need a new dependency in every lock file). One catch-all shard takes every file not named, so a new test file is never missed. Memory peaked at about 6 GB used of 11 GB in the full run. Sequential would be about 4 min for quick and 20+ for full.
- **Timing tests run alone.** Two tests in `tests/api/test_real_data.py` time themselves (limits of 3 s and 1 s) and failed while the other jobs kept the CPUs busy (3.4 s and 1.06 s). The whole file therefore runs last, by itself, in `check-full` (about 30 s). Any other test that times itself will need the same (`quiet` in `AREAS`).
- **A skip is not a pass in full.** `check-full` fails an area if any test was skipped (in practice a skip means a data folder is missing, so the check proved nothing). In quick, skips are listed with their reasons. A missing venv, `vendor/citronix` (or one not at the pinned commit), `node_modules`, citronix's `fixtures/` or real data is reported as MISSING with the fix command, before any test runs.
- **histdata is in.** All seven tools' tests are quick (1-12 s), offline, and use their own venv, so `just check histdata` is part of both commands.
- **Not included:** `paper/scripts/e2e.py` (needs market hours and a real paper account; the full output says so), Docker image builds and any network or browser run.
- **No network, no lock changes.** The Python jobs run `uv run --frozen --offline`: a check never downloads anything or rewrites a `uv.lock`; a stale venv fails with uv's own message and the fix is `uv sync --frozen` in that folder.

## Shared API examples (`api-examples/`; branch chore/shared-examples)

- **Why.** The private API's answers were typed by hand in `web/lib` and built separately in Python, and nothing connected them. The three `compose-preview-*.json` fixtures had been stale since the code line gained its leading index (`SPY · ...`, 49f34c3) and no test noticed. Now one committed JSON file per answer (and per error or waiting state a page depends on) is built by the API's tests from fixed synthetic inputs, loaded by the web's tests, and (for the paper state) matched in shape by the trader's. A field changed on one side fails a test on that side; the API and a page can be built side by side from an agreed example (root `CLAUDE.md`, "Adding a private feature").
- **Exact equality, not "shape and some values".** The API test compares the whole answer after pinning what the API makes up itself (the paper clock and command ids, `created`, `generated_at`, saved strategies' random ids, the worker's job ids, a run's seconds) and rounding floats to 6 places. Simpler than a matcher and nothing slips through; a deliberate change is one `just examples` and a reviewed diff. Python 3.12 (the Docker image) and the host's Python build identical files.
- **A file is `{request, sent, status, body}`**, so the page's address and request body are checked as well as its reading of the answer (`replay` in `web/tests/examples.ts`). Real code paths, no mocks of the API: the real app, the real Access check, a real worker server with a fake runner for runs, a fake trader reply written ahead for the paper commands.
- **Types: `fits<T>(json)`.** TypeScript widens every literal read from a .json file, so `fits` checks the example against `Wide<T>` (same keys, same kinds of value, string unions as strings) at compile time and returns it as `T`: that is the one cast, outside the tests that use it. Which words a union allows stays with the tests that read them. A type that lacks a key the API sends is not an error (extra keys are fine); one that requires a key the API never sends is.
- **Where the folder lives, and the Docker builds.** Repo root, because the API and the web are separate Docker build contexts (`api/`, `web/`) and neither can see the other. Their test stages take it as a named build context (`--build-context examples=api-examples`) and copy it to `/api-examples`, the same place relative to the code as in the repo. The runtime images and the compose files are untouched. The web had no test stage: it now has one (`npm run typecheck && npm test`). Because Next's build type-checks whatever `tsconfig.json` includes, `tests/` moved out of that tsconfig into `tsconfig.tests.json` (`npm run typecheck`): the production build then needs nothing outside `web/`.
- **What the API's Docker test image cannot check:** the composer's run and saved-strategy examples need `worker/` (absent from that image) and are skipped there, like `test_composer_api.py`; a test still fails if any example file has no builder or any builder no file.
- **Found by writing them:** the API's answer to Stop carries the book's own status (`stopping`/`stopped`), not `accepted`, because `paper_reply` spreads the trader's result over its own `status`. The page's `post()` only counted `accepted`/`pending`, so after a successful Stop it showed "Could not reach the paper trader" in the confirm panel. Fixed in the web (`stopPaper` also takes `stopping`/`stopped`); the API is unchanged (an API fix would be `{**result, "status": "accepted"}` plus the book status under another key; not done, as the brief was no API behaviour changes).
- **Left out:** public routes, OpenAPI (decided against earlier), and the hand-built partial `OptionsMeta` objects in `symbols.test.ts`, `compose-ui.test.ts` (they exercise combinations such as QQQ's matched numbers that no example has; `as unknown as` remains there).

## Dead ends

- First idea for splitting ticker lives was "gap of N sessions". Warrants and units go quiet for months at an unchanged price
  (HEWW, BVNSC), so a gap alone gave hundreds of false splits; the price-jump condition is what makes it work.
- Matching a life to a universe row by overlap alone attached SPAC delist dates to the SPAC's successor listing (AACI) and a
  rename's name to an unrelated later FB; the end-date rules in `_pick_row` and `_official_ok` came from those cases.
- `pkill -f <pattern>` killed my own shell (the pattern was in its command line). Kill by port.

## Known limits (stated plainly)

- **Data licence not checked.** The bars come from Alpaca; its terms for showing results derived from its data publicly were
  not read (the histdata report says the same). No raw export exists, which helps, but this is the biggest non-technical
  risk of a public launch and needs a person to read the terms.
- Stock-for-stock mergers are shown as a cash sale at the last price (holders actually received shares).
- Delisted prices are last-trade prices; for bankruptcies the last bar can be far above what holders recovered or below
  what they sold at.
- Not all tickers have names (8.4k Alpaca-only symbols).
- Pre-2016 history does not exist in this source; 33% of dated terminal delistings in the universe fall there.
- A ticker that was reused with no dormant gap or similar prices is not split.
- No app icon / apple-touch-icon yet (@fancy offered to make one).
- Signal strategies should be forced to next-open fills; add that switch with the first one.

## S&P 500 change RKT/TECH was entered 10 days late (2026-12-14)

- S&P DJI release 2026-12-01: Rocket Companies (RKT) replaces Bio-Techne (TECH) before the open on Fri 2026-12-04
  (https://press.spglobal.com/2026-12-01-Rocket-Companies-Set-to-Join-S-P-500). Nobody entered the row in
  `histdata/sp500/pending_changes.csv` until 2026-12-14; RKT was untagged on 2026-12-04..11 (6 sessions). TECH has no bars after
  2026-12-01, so no wrongly tagged bars.
- The process did not miss the change silently: the Wikipedia check warned on every daily run from 2026-12-07 (Wikipedia lagged
  until then; RKT and TECH were both "wrong" in the same way before). But the warning is advisory only (status `warn`), and
  nothing reads that status except a person. Entering announcements is manual by design (no free machine-readable source).
- Not changed in code. Possible fix if it recurs: escalate the status to `error` (or notify) when the same Wikipedia diff
  persists for 3+ daily runs.

## Futures pages v2 (private: `/options/futures` and `/options/futures/trend`; branch feat/futures-prices)

Plan: `~/boss/projects/mich-sentiment/plan-v2.md` (owner, 24 Dec: prices first, trend as its own view with lengths the user tunes). Design and wording: `.../design-v2/spec.md`. Replaces the sentiment page: the safety-risk marker, its nine inputs, `sentiment.py` and `/api/options/sentiment` are gone (the route answers nothing; the page address redirects with a 308).

- **One page, two views.** `futures` is the options bar's fourth tab; Prices and Trend are a switch under the title, two real links that carry the open market in the hash (five tabs do not fit 320 px). The switch changes view without a reload (`replaceState`); a market is the hash, so a link opens it. On a phone a market is its own screen (one pushed history entry: back returns to the list where it was); on desktop it is the right column and the list never moves.
- **Four reads, not one file.** The board (45 KB) is the list, the search and every Prices row, so the first load is small (the page's own JS is 19 KB over the 103 KB Next shares; board 6.6 KB gzipped). A market's document (median 17 KB, largest 190 KB) is fetched when it opens and kept for the page's life; the front-month series (up to 130 KB) when "Front month" is tapped (Boss: loaded only when asked for); the closes (0.67 MB, 104 KB gzipped) when Trend is first shown.
  The API cuts each document to the fields the page uses and checks it as strictly as v1 did; a name in a request is matched against the board's own list and the path is built from the listed name and the board's version.
- **Why `decimals` comes from the job.** The design shows 7,441.50 (quarter-point ticks) and 105.891 (a 64th-point Treasury): the right count depends on the market's last 20 closes, which the board does not carry. Guessing from the one float on a row gives 7,441.5. So the job (`price_decimals`) decides once, tested against the design's table, and the page never infers from a number.
- **Trend maths in the browser.** Simple averages of the closes loaded, nothing fetched when a length moves. Short runs 2 to long - 1, long short + 1 to the fewest closes any listed market holds (249 today; series under 60 closes do not count; it grows each night); a remembered pair that no longer fits is dropped. Two stacked sliders on a square-root scale with steppers (two thumbs on one track collide under a finger). A market with fewer closes than the long length shows a dash and is left out of the tallies.
  Tested: the average against a plain recomputation on every day of an uneven series, the state definition, each limit, the scale's round trip for every length, what is remembered and dropped.
- **Prices vs Trend disagree on a market that just rolled.** Trend uses MarketParquet's roll-adjusted closes, Prices the contract as traded. The page says nothing about it (no notes, owner). Noted for Boss in the card report.
- **Prices just update.** No preliminary/final marker anywhere (Boss, card 22); an older price carries its date as plain metadata. The API drops the job's flags.
- **The job fits the free key.** Main run at 06:30 UTC, then hourly top-ups of at most five calls, none while blocked or when every market is current (`histdata/futures/docs/decisions.md`). The page does not care how a price arrived.
- **Removed with v2:** `sentiment.py`, `/api/options/sentiment`, `web/components/sentiment/*`, `web/lib/sentiment.ts`, `web/app/sentiment.css`, the page and its tests. `futures.css` is the design's only new CSS.
- **Dead ends.** A `Prices | Trend` pair of separate fetches per row (the board is enough); an API-side `decimals` guess from the price (wrong for quarter ticks); a `hashchange`-only back handler (an in-page back fires `popstate`, a typed hash fires both: the handler is idempotent); `next dev` and `next start` from one `web/` (they share `.next`).

