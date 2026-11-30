# MICH Sim — design spec

The look comes from the MikeEstMXM design system (`~/code/MikeEstMXM/design-system`, tokens v4). This file doesn't
redefine it. It says how MICH Sim uses it, plus the app's own layout, components and behaviour.
**`mocks/sim.css` is the reference CSS** for every component below. Port the values and don't re-derive them.

- Mock: `mocks/app.html`. Open it in a browser and resize it; everything is clickable. States switch with the URL hash
  (list in `README.md`). All prices in the mock are synthetic.
- Screens: `screens/` (phone at 390 px @2x, desktop at 1280 and 1440).

## 1. Principles

1. **It's a tool, so it should feel calm.** The brand shows in the type, the colour and the sky moments: the first-visit card and
   the loading disc. It doesn't come from decoration. Familiar patterns: an iOS-style top bar, a bottom action bar, a search sheet, segmented controls.
2. **Say what happened in words, then show the numbers.** Results open with the end value and a one-line verdict
   ("Beat QQQ by 18.1 points, with a deepest fall of −43.6%."), then the chart, then the stats.
3. **Be honest in the open.** Delisted stocks carry their delist date everywhere they appear. Liquidations and data gaps
   are listed under Events, next to the stats rather than in a footnote. The assumptions (adjusted prices, fees, 0% risk-free rate) sit
   under the results.
4. **Phone first.** One column, thumb-reach Run button, 44 px targets, no hover-only affordances. Desktop is
   the same parts arranged as builder on the left and results on the right.

## 2. Tokens used

| Need | Token | Notes |
|---|---|---|
| Page / panels | `surface`, `surface-raised` | Desktop builder column = `surface-raised` 45% over `surface`. |
| Text | `ink`, `ink-muted` | `ink-muted` never below 14 px; 13 px Lekton uses `ink` (at 78% opacity for dates in lists). |
| Hairlines | `border` | Decorative only. |
| Primary button, selected segment | `accent-fill` / `on-accent` | Day: silhouette ink. Dusk: amber glow. |
| Focus ring, links, text buttons | `accent` | 2 px outline, 2 px offset. |
| Gains / losses | `positive` / `negative` | **New in v4.** Sky blue / horizon red, not green/red. Always with a sign. |
| Warnings, delisted, events | `caution` | **New in v4.** Tag background = 14% tint. |
| Portfolio line | `data-1` | **New in v4.** Day: zenith; Dusk: glow. 2 px. Area fill = `data-1` at 16% → 0. |
| Benchmark line | `data-2` | **New in v4.** 1.5 px, no fill. Graphic contrast ≥3:1. |
| Gridlines | `data-grid` | 1 px. |
| Motion | `duration-fast`, `duration`, `ease-out` | **New in v4.** |
| Radius | `radius-sm` controls/tags, `radius-md` panels, `radius-lg` sky card | No pills anywhere. Circles only for radio dots and the loading disc. |

App-level layout values (in `sim.css :root`): builder column 420 px on desktop; control height 44 px; row height 56 px;
chart 240 px tall on phone and 360 px on desktop; drawdown 112/140 px; desktop breakpoint 960 px; two-column results lower section at 1360 px.

**Type.** Fraunces only for the page title (32 Light), section titles (20 Regular), state-panel titles (24 Regular) and
the result headline figure (44 Light phone, 56 desktop). Figtree for everything people read or press. Lekton for every
number, symbol, date and count: tickers, weights, money, percentages, axis labels, the range readout. Lekton is monospaced, so
columns line up without extra work. Inputs are **16 px or larger** (Lekton inputs 17 px) so iOS doesn't zoom on focus.

**Number formats.** Real minus sign `−` (U+2212). Returns always signed (`+135.3%`); volatility and drawdown unsigned
or negative only. Money as `$23,531` (no cents) except prices (`$106.04`). Contribution in percentage points: `+46.6 pp`.
Dates `29 Nov 2021` (en-GB order, three-letter month); axis years `2024`, short ranges use months.

## 3. Screens

### Phone (390)
**Builder** (`phone-01/02`): top bar (mark + "MICH Sim", theme toggle) → "New simulation" + one-line data note →
**Portfolio** (count `5 / 50`, search field, holdings list, Equal weights + total, starting amount) → **Period**
(8-way segmented control, resolved range readout `29 Nov 2021 → 27 Nov 2026 · 1,305 sessions`, Custom dates toggle) →
**Options** disclosure (collapsed; its summary line shows current values: `Buy and hold · vs QQQ · 0+5 bps`) →
sticky **action bar** with Run. If Run is disabled, the reason sits right above it in `caution`.

**Search** (`phone-03`): a full-screen sheet with the field focused, Cancel on the right, and a match count. Rows show the symbol, the name, and
either `Data from 2016` or a `Delisted 23 Mar 2021` tag. Already-added rows are dimmed with a check. Keyboard: arrows +
Enter on desktop. When the portfolio is full the sheet shows a caution note and rows can't be added (`phone-07`).

**Options open** (`phone-04`): Strategy as radio cards. A selected card reveals its own parameters (Rebalance →
Monthly | Quarterly). Future strategies plug in the same way: one card, a one-line description, a parameter block. Then
benchmark (opens the same search sheet), Fees and Slippage in bps with a one-line explainer, and Trades fill at (Next open | Same-day close).

**Results** (`phone-09/10`): the top bar becomes `‹ Edit · Results · Share · Theme`. Then the headline (amount and range in Lekton,
the end value in Fraunces, the portfolio return with the benchmark return beside it, the verdict sentence) → readout + Lin/Log → equity
chart → drawdown chart → stat grid → Events → What drove it (contribution table) → footnote.

### Desktop (≥960)
Builder pinned on the left (scrolls on its own, Run at its foot); results on the right (`desktop-01/02`). Before the
first run, the right side shows the sky card "Results show up here" (`desktop-03`). Search is a popover over the field
(`desktop-04`). Stats sit in one row of five. At ≥1360 px, contributions and events sit side by side.

## 4. Components

Each one must have default, hover, focus-visible, active, disabled and (where relevant) loading and error states. The CSS class names are in `sim.css`.

| Component | Class | Notes |
|---|---|---|
| Top bar | `.topbar` | Sticky; hairline appears once scrolled. Phone results: back `Edit`, centred title, share. Safe-area top padding. |
| Icon button | `.icon-btn` | 44 px target, needs `aria-label`. |
| Text button | `.text-btn` | `accent` colour; for Edit, Custom dates, Cancel, Show all. |
| Primary button | `.btn-primary` | 52 px, full width in the action bar. Loading: spinner + "Running…". Disabled at 40% opacity, with the reason shown above. |
| Secondary button | `.btn-secondary` | Equal weights, quick starts, state-panel actions. |
| Input | `.input` (+ `.num`, `.amount`, `.invalid`, `.disabled`) | Prefix/suffix affixes in Lekton (`$`, `%`, `bps`). |
| Segmented control | `.seg` (+ `.small`, `.sans`) | Period, Lin/Log, frequency, fill timing. Selected = `accent-fill`. Square-ish corners (3 px), never pills. |
| Tag | `.tag-delisted`, `.tag-error` | Lekton 13, 14% tint background. Always includes the date when it's a delisting. |
| Symbol search | `.sheet`, `.result-row` | Sheet on phone, popover on desktop. Debounce 150 ms; exact symbol first, then prefix, then name matches; listed and delisted mixed in. |
| Holdings list | `.holdings`, `.holding` | Shows 8 rows, then 6 + "Show all N". Row notes: *starts later* (caution), *delisted before start* (caution, blocks run), *unknown symbol* (error tint). |
| Weight total | `.total` | Check icon when it's 100%, otherwise a warning icon + `caution`, plus a line saying how much is left or over. Tolerance ±0.005. |
| Equal weights | button | Splits 100 into 2-dp weights and puts the rounding remainder on the first holding (3 → 33.34 / 33.33 / 33.33). When you add a stock to an equal-weighted portfolio, it re-equalises; otherwise the new holding starts at 0% and the total shows what's left. |
| Range readout | `.range-readout` | Always shows the resolved first and last session and the session count, for presets too. |
| Custom dates | `.custom-dates` | Use native `<input type="date">` (iOS wheel picker), min 2016-01-04, max = latest session. Snap to the nearest session and show the snapped dates in the readout. |
| Options disclosure | `.options` (`<details>`) | Collapsed by default; the summary line shows the current values. |
| Strategy picker | `.choice` (radio cards) | Has a `.params` slot for each strategy's own settings. "More strategies later" is a dashed, inert placeholder (drop it at launch if you'd rather). |
| Action bar | `.actionbar` | Sticky bottom on phone with safe-area padding; foot of the builder column on desktop. |
| Result headline | `.headline`, `.verdict` | The verdict is generated: beat/trailed + points + deepest fall + strategy + count. |
| Chart readout | `.readout`, `.legend` | Shows end values by default and the cursor values while scrubbing. Takes the place of a floating tooltip, so a finger never covers the number. |
| Equity chart | `.chart` | Portfolio + benchmark, area fill under the portfolio, right-hand Lekton axis, year ticks (month ticks under ~2 years). Liquidations marked with a `caution` triangle on the x-axis and a dotted rule. Lin/Log toggle. |
| Drawdown chart | `.chart.dd` | Underwater area in `negative` 14%, line `negative`; dot at the deepest trough. The header shows the current drawdown or "At a high". |
| Scrubbing | — | Press or drag anywhere on either chart; both charts share one cursor. `touch-action: pan-y` so vertical swipes still scroll the page. Release returns to end values. Mouse: hover scrubs. Keyboard: ←/→ moves the cursor one session at a time when the chart is focused (to build). |
| Stat grid | `.stats`, `.stat`, `.stat.wide` | One panel with hairline-divided cells (not floating cards). Each stat shows its value with the benchmark below. Max drawdown is wide: value, peak → trough dates, recovery date and session count, or "Not recovered by the end". CAGR shows "—" with "Under a year" for runs shorter than a year. |
| Events list | `.events`, `.event` | Icon + title + one sentence explaining it + dates. Delisting: "sold at its last price $X for $Y; the cash stayed uninvested". Gap: "missing N sessions; last price carried forward". Empty: "Nothing unusual". |
| Contribution table | `.contrib` | Desktop: Holding, Weight, Return, End value, Contribution (+ bar). Phone: Holding + Contribution, with weight · return as a sub-line. Sortable by tapping a header; contribution descending by default. A total row at the foot. |
| Share | `[data-share]` + `.toast` | iOS: Web Share API (system sheet). Desktop: copy the link + toast "Link copied. It opens this exact run." Disabled until a run exists. |
| Banner | `.banner.caution`/`.error` | Inline, never modal. Used for a bad share link and offline-while-editing. |
| State panel | `.state-panel` | Rate limited (clock icon, countdown from `Retry-After`), timeout, offline. It always says what to do next, and the inputs are kept. |
| Skeleton | `.skel`, `.loading-line` | The result layout in grey with a shimmer, plus the breathing dusk disc and "Simulating 1,305 sessions…". No centred spinner. |
| Sky card | `.sky-empty` | Desktop first visit only: `sky.jpg` with a glass panel (the one place glass is used, because it sits over the sky image). |

## 5. Behaviour

- **Phone flow:** Run → results view (fade/rise 200 ms) with skeleton → content. Edit returns to the builder with its scroll position
  restored. Browser back does the same (push a history entry for results).
- **URL is the state.** Builder edits update the query string (`replaceState`); Run pushes. Opening a shared link
  runs it straight away and lands on results. Suggested shape (builder owns the final form):
  `?h=AAPL:20,MSFT:20,NVDA:20&from=2021-11-29&to=2026-11-27&p=5Y&a=10000&s=hold&b=QQQ&fee=0&slip=5&fill=open`.
  Strategy parameters are namespaced after `s` (e.g. `s=rebal&freq=Q`). See the risk note on relative periods in README.
- **Limits in the UI:** 50 holdings (counter turns `caution` at 50; the search field becomes a disabled notice); weights must
  total 100%; amount $100 to $100,000,000 (to confirm); range at least 2 sessions.
- **Theme:** follows the system (`prefers-color-scheme`); the toggle overrides it and is remembered in `localStorage`. Set
  `theme-color` for both schemes.
- **Accessibility:** charts are `role="img"` with a label, and the numbers are all in the stat grid and table. Live
  region on the weight total and the results container. Search sheet is a dialog with focus trapped and Escape to close.
  Reduced motion turns off the shimmer, the breathing disc and the view fade.
- **iOS:** `viewport-fit=cover` + safe-area insets on the top bar and action bar; `inputmode="decimal"` for weights and bps,
  `numeric` for the amount; `autocapitalize="characters"` in search; add an apple-touch-icon (an app icon to the system's
  family rules: still to be made).

## 6. Charting library

**Recommendation: uPlot** (MIT, ~50 KB, canvas).
- Draws 2 × 2,750 points (Max range) instantly, even on an old iPhone.
- Log scale built in (`distr: 3`). `cursor.sync` links the equity and drawdown cursors.
- Every colour, font and tick is ours. Read the CSS variables at draw time and redraw on theme change.
- Touch needs ~30 lines: map pointer events to `u.setCursor` and feed the readout from `hooks.setCursor`. The mock's
  `drawCharts()` in `app.js` shows the exact behaviour to match.

Alternatives: **TradingView Lightweight Charts** handles touch out of the box but looks like a trading terminal, needs
TradingView attribution, and linking two charts is manual. **Recharts / Chart.js** are heavier and slower for this. Hand-rolled
SVG (as in the mock) is a workable fallback with no dependency.
