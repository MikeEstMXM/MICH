# web: Next.js + Tailwind

The public simulator at `/`, the private `/options` section (results, paper, composer, futures), and the same-origin proxy to the API. Design comes from `~/code/MikeEstMXM/design-system`, vendored in `ds/` (commit in `ds/VERSION`), and the mock in `~/boss/projects/mich-sim/design/`; `app/sim.css` is the mock's reference CSS, ported.
Tests: `just check web` (vitest + `tsc`, which also type-checks `tests/`: `tsconfig.tests.json`; the production build's `tsconfig.json` leaves `tests/` out so the Docker build needs nothing outside `web/`).
The API's answers are tested against the shared examples in `../api-examples/` (`tests/api-examples.test.ts`, helpers in `tests/examples.ts`): load them there instead of hand-building an answer, and add the example first when a page needs a new one (root `CLAUDE.md`, "Adding a private feature"). `fits<Type>(json)` is the one place a cast happens, after the compile-time check. Why things are as they are: `docs/decisions.md` > Web (and its Options, Paper pages, Composer UI, Futures pages v2 sections). Other notes: `components/compose/CLAUDE.md`, `components/sentiment/CLAUDE.md`.

## Rules

- **`/` must stay unchanged** (byte-identical). `ResultParts.tsx` (`Headline`, `ChartBlock`, `StatsGrid`) and `Charts.tsx` are shared with `/options`; everything the private pages add (`benchDrawdown`, `hint`, the overlay series and its props) is an **optional prop that renders nothing when absent**. A test pins the stats grid and headline.
  After touching them, run "Big Tech five" on `/` and compare `.results` innerHTML with main (once `dd-bench` leaked onto `/` because the public API also returns `benchmark_drawdown`).
- **Private pages**: no link to them from the public site; no warnings, disclaimers or editorial text; formats from `lib/format.ts`, separators via `joinMeta` (`lib/meta.ts`). A 401 or an Access redirect = "Signed out" + a Sign in button (reload); any other failure = "Can't reach MICH" (`OptionsPanels.tsx`).
- **Cohesion style** (`docs/decisions.md` > Web): an app bar (name MICH; build/results tabs on phones), `joinMeta()` separator dots, and one `<SignOff />` **last child of `.app`**. The motto text is read from `ds/components/sign-off/motto.json` (Latin only): never type it into a template, never add a translation in any attribute or comment.
  `.sep-dot` has `font-size: 0`, so `joinMeta` must keep spaces around the span or the dot has no margin.
- No new colours or type: use the design system's tokens and fonts (`ds/`). CSS: `app/sim.css` (public), `options.css`, `paper.css`, `compose.css`, `futures.css` are the design mocks' CSS ported as they are (class names final); `options/page.tsx` imports options, paper and compose CSS, the futures pages add `futures.css`.
- The URL is the state on `/`; names match the API's query parameters (`lib/url.ts`); `r=1` means "this link is a run" and is deleted by the proxy before the API sees it.
- TypeScript stays on 5.x (7 breaks Next's path aliases).

## The proxy: `app/api/[...path]/route.ts`

The browser only talks to this host; the proxy forwards to `API_URL`. It is an allow-list; anything else is a 404. `tests/proxy.test.ts` pins the list, and a new private route needs the same row there and in the API (`api/mich_api/CLAUDE.md`), and its example in `api-examples/` (`tests/api-examples.test.ts` sends every example's request through the real route handlers).

- **GET:** the public `meta`, `range`, `symbols`, `securities`, `backtest`; the private `options/{meta,result,paper,templates,strategies,futures}`, `options/futures/{closes,<SYM>,<SYM>/front}` (a market code: capitals and digits, at most 12) and `options/run/<16 hex>`. It forwards `CF-Connecting-IP` always, and `Cf-Access-Jwt-Assertion` for the private ones only. It neither checks nor strips the token: the API checks it.
- **POST** (private, JSON only, same origin, token forwarded): `options/paper/{start,stop,reinit}` (4 KB) and `options/{preview,run,strategies}` (16 KB). **DELETE:** `options/strategies/MINE_XXXXXXXX`. Nothing public can be POSTed or deleted.
- The file's top comment and the API's route table are the other two places that list these: keep all three equal.

## `lib/`: which file holds what

`web/lib` is where the rules live that are not markup; a file here may be edited without any component's notes loading, so this index is the pointer.

| File | Holds | Notes |
|---|---|---|
| `api.ts`, `types.ts`, `url.ts`, `weights.ts` | client for the public API, its shapes, the URL as state, holding weights | public `/` |
| `format.ts`, `meta.ts`, `icons.ts`, `silhouette.ts`, `useTheme.ts` | number/date formats, `joinMeta`, Iconoir icons, sign-off silhouette, Day/Dusk | shared by every page |
| `options.ts` | `/api/options/meta` and `result` shapes, `OptionsError`, client, selection helpers | below, "Options page" |
| `symbols.ts` | the strategy's index (SPY or QQQ): bounds, chips, overlay groups | wording that names the index comes from here or from the result, never a literal "SPY" (SPY-only paper pages and built-in ids excepted) |
| `paper.ts` | paper snapshot shapes, client, formats | below, "Paper pages" |
| `compose.ts`, `compose-state.ts`, `compose-draft.ts`, `overlay.ts` | composer types + client + `pollRun`; which draft opens, Save vs Saved, what the preview state claims; every editing rule, the auto name, the words, `localCurve`, stored-draft parsing; overlay alignment | `components/compose/CLAUDE.md` |
| `futures.ts`, `futures-trend.ts`, `futures-chart.ts` | types and client of the futures routes, `layout()`, `find()`, formats, the words; the averages, the two lengths and what is remembered; chart ticks and labels | `components/futures/CLAUDE.md` |

## Options page (`/options`)

`components/Options.tsx` (state), `OptionsPicker.tsx` (the strategy list), `OptionsResults.tsx`, `OptionsBar.tsx` (the app bar's tabs: backtest, paper, compose, futures; real links), `OptionsPanels.tsx` (signed-out / offline), `ResultParts.tsx`, `lib/options.ts`, `app/options.css`.
The simulator's results screen with a strategy picker instead of the builder (a sheet on phones, the left column from 960 px; every strategy's CAGR and max drawdown for the period, the benchmark last as the comparison). The picker reads window-matched runs for rows of an earlier-starting index on a later-starting index's page (a dash = not done yet).
Design spec: `~/boss/projects/mich-options/design/spec.md`.

- A cancelled fetch rejects `res.json()` with AbortError: do not map it to "offline".
- A keyboard chart cursor survives a result swap: key `ChartBlock` per result and clamp the cursor.
- The phone sheet's `history.pushState` needs an always-on `popstate` listener; Esc/Tab handling belongs on `document`, not on the sheet root.
- Saved (composer) strategies appear as the Mine group; their Settings show Edit, the sentence and facts, and no Start block.

## Paper pages (`/options/paper`, the Start block on `/options`)

Files: `components/Paper*.tsx`, `StartBlock.tsx`, `ConfirmPanel.tsx`, `OptionsBar.tsx`, `lib/paper.ts`, `app/paper.css`; tests `tests/paper.test.ts`, `tests/proxy.test.ts`. Spec: `~/boss/projects/mich-options/design/paper/spec.md`. The trader's side: `paper/CLAUDE.md`.

- The Start block comes after Settings on `/options`; `/options/paper` shows the account and each running strategy. State lines are plain text.
- Start sends `{strategy, amount}` only (the page's settings are display strings). Only the API's own `accepted`/`pending` answer counts as sent; a non-JSON 200 is not success, a refused Start shows no "Started" toast.
- A snapshot missing `trader`, `minimums.strategies`, `unallocated` or `status` is treated as offline: the Start block disappears, `/options` still works.
- Reviews: one independent web pass so far (14 findings). Repeat after large changes to `lib/paper.ts`.

## Checking pages live

- The fake-Access stack of the `mich-sim-dev` skill: fake certs, the API with `CF_ACCESS_*`, `ALLOWED_EMAILS` and the data folder for the page (`MICH_OPTIONS_DIR`, `MICH_PAPER_DIR=<scratch>`, `MICH_COMPOSER_DIR` + `MICH_WORKER_URL`, `MICH_FUTURES_DIR`), then `API_URL=http://127.0.0.1:<port> npx next start`.
  Paper: `public/state.json` in the scratch dir (schema 1 as `paper/mich_paper/snapshot.py` writes it; `generated_at` under 10 minutes old or the trader counts as dead) plus a tiny loop answering `inbox/*.json` with `public/commands/<id>.json` `{status: accepted|refused}`.
- **After `next build` restart `next start`** by the PID that holds the port: the old server serves chunks that no longer exist and every page breaks. Do not build while `next start` runs from `web/`.
- In browser_exec, set the Access token with `Network.setExtraHTTPHeaders` AFTER `new_tab` (a new target loses it), bring the tab to the front (`Page.bringToFront`: a hidden tab never fires ResizeObserver, so charts stay 0 px wide), and note the API's `Cache-Control: max-age=300` serves an identical Run from the browser cache.
- vitest compiles TSX only with `oxc: { jsx: { runtime: "automatic" } }` (`vitest.config.mts`; tsconfig keeps `jsx: preserve`); tests are `.ts` files using `createElement` + `renderToStaticMarkup`.
