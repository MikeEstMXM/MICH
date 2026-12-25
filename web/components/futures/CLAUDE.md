# web/components/futures: the futures pages (`/options/futures` Prices, `/options/futures/trend` Trend)

A price board of real futures contracts (ES Mar 2027 at 7,441.50) and, as a second view of the same markets, a trend view: price against a short and a long average that the user tunes.
Private like the rest of `/options` (rules in `web/CLAUDE.md`: no link from the public site, no warnings, flags, disclaimers or caveat text). Fourth tab of the app bar (`futures`); `/options/sentiment` redirects (308, `next.config.mjs`).
Data: `GET /api/options/futures*` (`api/mich_api/CLAUDE.md` "Futures"), written by `histdata/futures` (`histdata/futures/CLAUDE.md`). Design and exact wording: `~/boss/projects/mich-sentiment/design-v2/spec.md` (the folder embeds vendor prices: keep it private). Plan: `.../plan-v2.md`. Decisions: `docs/decisions.md` > Futures pages v2.

## Files

Here: `FuturesPage.tsx` (state and glue: board, closes, lengths, the open market and the history), `Rows.tsx` (`PriceRow`, `TrendRow`, `TrendMark`, `Group`), `MarketScreen.tsx` (an open market on Prices and on Trend), `Charts.tsx` (`LineChart`, `CurveChart`, `Readout`), `Lengths.tsx` (the two sliders), `FindSheet.tsx`; `app/options/futures/{page,error}.tsx`, `app/options/futures/trend/page.tsx`.
**In `web/lib/`:** `futures.ts` (types, clients, `layout()`, `find()`, number and date formats, the words), `futures-trend.ts` (averages, trend state, lengths and their limits, the slider scale, what is remembered), `futures-chart.ts` (gridlines, axis labels, x ticks). CSS: `web/app/futures.css` (the design's, ported as it is). Tests: `tests/futures.test.ts`, `tests/futures-trend.test.ts`, the proxy rows in `proxy.test.ts`, the shared examples in `tests/api-examples.test.ts`.

## Rules

- **Every market and every live expiry is reachable (owner requirement).** `layout()` puts each market in exactly one place: a headline row, a row inside its group's "N more" (by subgroup), or under its main market's "Also listed" (a market whose `main` is on the board and which is not headline; main-of-main chains resolve to the root, a loop keeps its own rows).
  Groups and subgroups the data adds later appear after the known ones. Above 15 expiries the first 12 show and a button shows all of them (`expiryRows`). Tests run both on the real folder when it is on the machine (`MICH_FUTURES_REAL` or `~/data/mich/futures`).
- **The page owns its words** (`HEADING`, `noun`, `who`, the facts' labels). The heading is always **"Market futures"** (owner: no verdict words anywhere, aria labels and the page title included). **No** "preliminary", "final", source names or notes about quality: prices just update. A price a session older than the board's carries its date as ordinary metadata.
- **Decimals come from the data** (`decimals` on every board row and detail; the job decides, `price_decimals` in `histdata/futures`): the page never guesses from a float. Change, expiry prices, averages and readouts use the market's own.
- **Averages are computed here, never fetched** (`futures-trend.ts`): a length changes every row, tally and chart at once from the closes already loaded. Short runs from 2 to long - 1, long from short + 1 to the **fewest closes any listed market holds** (series under 60 closes do not count), and a remembered pair that no longer fits is dropped, not bent (`localStorage["mich.futures.lengths"] = "20,50"`).
  The two sliders are stacked on purpose (two thumbs on one track collide under a finger) and use a square-root scale; the steppers give exact days. `Lengths` holds no state, so a drag keeps its thumb while the numbers around it move.
- **Trend uses MarketParquet's roll-adjusted closes, Prices uses the contract as traded**, so the two can differ for a market that just rolled. The page does not explain it (spec: no notes).
- **Light on a phone:** the board is 45 KB (6.6 KB gzipped); a market's own document is fetched when it opens (median 17 KB); the front-month series (up to 130 KB) only when "Front month" is tapped; the closes (0.67 MB, 104 KB gzipped) only when Trend is first shown. The rows of a closed "more" are not rendered.
  The Next proxy hop does not compress; Cloudflare does at the edge.
- **History:** a market opens as its own screen on a phone (one pushed entry, so back returns to the list at the same scroll place; the button does `history.back()`), and in place on desktop (replace). The hash is the open market and is carried across the Prices | Trend switch; after a back, the address follows the view shown.
  Hash changes by hand fire `popstate` and `hashchange` both: the handler is idempotent (`shownNow`).

## Don't break

- The search sheet needs `body.search-open` set **before** its input is focused (a hidden input refuses focus): `FindSheet` sets it in its own effect, which must run before the focus call.
- `<details>` for "more" is controlled (`open` + `onToggle`). The lengths' sliders are controlled inputs whose onChange applies a **functional** update (`onChange((cur) => ...)`): holding a stepper repeats from the latest value.
- Synthetic mouse drags on a range input in a CDP session need `button: "left"` on every move (and touch emulation off); a touch drag needs `Input.dispatchTouchEvent`.

## Checking live

The fake-Access stack (`web/CLAUDE.md`, "Checking pages live") with `MICH_FUTURES_DIR=<scratch>` holding `prices/` and `sentiment.json` (the API picks up swapped files at once; delete `prices/` for "No data yet"). A scratch folder with a board that has `decimals` can be rebuilt from the stored bars with the job's own functions (no vendor call). `next start` and uvicorn do not reload: restart both after a build or an API edit; never run `next dev` and `next start` from one `web/` at once (they share `.next`).
In a worktree `next build` can write a stray `MICH/` dir at the worktree root: delete it, and never `git add -A` at the root.
A fresh-subagent review found real problems in the layout and the API checks of the first version: repeat it after layout or `futures.py` changes.
