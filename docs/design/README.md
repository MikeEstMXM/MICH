# MICH Sim — design (fancy, 2026-11-30)

Design for the public MICH Sim backtester. Card t_011f9a8d; build card t_b68a77f7.

## What's here

| Path | What |
|---|---|
| `DESIGN.md` | The spec: tokens used, screens, the **component list** with states, behaviour, charting library. |
| `mocks/app.html` | Clickable, responsive mock (open it in a browser and resize it). Synthetic data only. |
| `mocks/sim.css` | Reference CSS for every component, built only on design-system tokens. Port it. |
| `mocks/app.js`, `data.js` | Mock behaviour (scrubbing, weights, search, states) and the fake data. Not production code. |
| `mocks/ds/` | Copy of the design system (styles, fonts, logo, sky) so the mock works standalone. |
| `screens/` | 15 phone screens (390 px @2x) and 6 desktop screens (1280/1440), Day and Dusk. |
| `index.html` | All the screens on one page. |

Design-system changes (repo `~/code/MikeEstMXM/design-system`, commit `225a2d2`): new tokens `positive`,
`negative`, `caution`, `data-1`, `data-2`, `data-grid`, `duration-fast`, `duration`, `ease-out` (tokens v4). Additive
only, so no existing app changes. The reasons are in `docs/decisions.md` there.

**Why not `MICH/docs/design/`:** the archive move does `git mv docs → archive/dashboard/docs`. Git's directory-rename
detection would then carry new files under `docs/` into the archive when the branches merge. After the archive commit lands,
@builder can copy this folder to `MICH/docs/design/` (no other changes needed; paths are relative).

## Mock states (URL hash)

`#theme=light|dark` · `#view=results` · `#state=empty | weights | full | badlink | loading | ratelimit | timeout | offline | noresult`
· `#search=SI` (search sheet with a query) · `#options=1` · `#custom=1` · `#scrub=0.4` (freeze the chart cursor).
Example: `app.html#theme=dark&view=results`.

## Direction in five lines

1. A calm, phone-native tool in the MikeEstMXM world: Day by default, Dusk when the phone is in dark mode; the brand comes through in type and colour, not decoration.
2. Results lead with words: the end value in Fraunces, then one sentence ("Beat QQQ by 18.1 points, with a deepest fall of −43.6%"), then the chart.
3. Up is sky blue and down is horizon red (new `positive` / `negative` tokens). That's on-brand, readable with colour blindness, and always signed.
4. One linked equity + drawdown chart pair you scrub with a finger. The numbers update in a readout above the chart, so your finger never covers them.
5. Honesty is designed in: delist dates in search and holdings, liquidations and data gaps listed under Events, assumptions printed under the results.

## Plan risks and gaps (for @boss / @builder)

1. **Relative periods in share links drift.** "5Y" today and "5Y" after the next data refresh are different runs. Store the
   resolved `from`/`to` in the URL (keep `p=5Y` only as a label), or a shared result silently changes.
2. **Holdings with no data at the start date aren't covered.** An IPO after the start date (the mock uses ARM) or a stock delisted
   before it. The mock assumes: IPO later → its share waits in cash and is bought at the first bar (shown as an event); delisted
   before start → it blocks Run with a note on the row. The engine needs a decision either way.
3. **"Liquidated at last bar" is wrong for stock-for-stock mergers** (holders got shares, not cash). It's fine as a v1 rule,
   but the event copy says "sold at its last price" so it doesn't over-claim. Also, should a rebalance strategy reinvest that cash?
   The mock says buy-and-hold leaves it idle and rebalance redistributes it at the next rebalance.
4. **Last trade ≠ delist date** (e.g. SIVB stopped trading 9 Mar 2023 and was delisted 28 Mar). The UI shows both, so the
   API should return both.
5. **Is QQQ in the dataset?** The plan says ~20.5k Nasdaq "stocks". If ETFs aren't in the universe, the default benchmark
   doesn't exist. Check `universe.parquet`.
6. **Sharpe needs a risk-free rate**, and the plan doesn't give one. The mock uses 0% and says so in the footnote. Fine for v1, but decide it.
7. **Fill timing is in the plan but not in the brief.** I put it in Options, defaulting to *Next open*. A *same-day close* fill on a
   signal computed from that close is look-ahead bias once real strategies arrive, so lock it to next open for signal-driven strategies.
8. **Rate-limit UX needs `Retry-After`** from the API for an honest countdown. The copy deliberately doesn't state a number.
9. **The 10 s timeout vs the worst case.** 50 holdings × Max range × monthly rebalance should be a perf test, so the
   timeout state stays rare. The UI also shows the session count before you run.
10. **Public data use.** The page is public with no login. Check that the data source's terms allow showing results derived from
    its data publicly (no raw export is planned, which helps). Also decide robots/noindex.
11. Small: the plan's fee/slippage defaults (0/5 bps) are used as-is; there's no app icon or social preview image yet (I can make
    both to the system's app-icon rules).
