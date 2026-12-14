# MICH Sim: decisions, dead ends, known limits

What was chosen and why. Facts about the data are in `CLAUDE.md`; this file is for choices.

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

- **Returns use `adjustment=all`** (total return: dividends verified, see CLAUDE.md); real prices are read from `raw` for
  display only.
- **Securities, not symbols** (see CLAUDE.md "Ticker reuse"). Rejected alternatives: clip by the universe's `list_date` and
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

## Paper pages (web, branch paper/v1)

Design: `~/boss/projects/mich-options/design/paper/` (spec.md, mocks, shots). Build screenshots: `build-shots/` next to it. How it runs: `CLAUDE.md` > Paper trading.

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
