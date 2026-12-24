# web/components/sentiment: the sentiment page (`/options/sentiment`)

Which way futures trend and how funds are positioned, from `~/data/mich/futures/sentiment.json` (built by `histdata/futures/`, served by `api/mich_api/sentiment.py`; see their `CLAUDE.md` files).
Private like the rest of `/options` (rules in `web/CLAUDE.md`: no link from the public site, no warnings, flags, disclaimers or caveat text). Fourth tab of the app bar.
Design and spec: `~/boss/projects/mich-sentiment/design/spec.md` (the design folder embeds closes: keep it private). Plan: `~/boss/projects/mich-sentiment/plan.md`. Decisions: `docs/decisions.md` > Sentiment.

## Files

Here: `SentimentPage.tsx` (state and glue), `Summary.tsx` (rendered twice like the paper page: phone in the page, desktop in the left column, CSS shows one), `MarketGroup.tsx`, `MarketRow.tsx`, `MarketOpen.tsx`, `MarketChart.tsx`, `FindSheet.tsx`, `TrendMark.tsx`; `app/options/sentiment/{page,error}.tsx`.
**In `web/lib/`:** `sentiment.ts` (types, client, every rule that is not markup: `layout()`, `find()`, formats, chart averages and ticks, the page's words). CSS: `web/app/sentiment.css` (the design's, ported as it is). Tests: `web/tests/sentiment.test.ts`, the proxy list in `proxy.test.ts`.

## Rules

- **Every symbol is reachable (owner requirement).** `layout()` puts each market in exactly one place: a headline row, a row inside its group's "N more" (by subgroup), or under its main market's "Also listed" (a market whose `main` is present and which is not headline; main-of-main chains resolve to the root, a loop keeps its own rows).
  Groups and subgroups the data adds later appear after the known ones. A test runs this on the real file when `~/data/mich/futures/sentiment.json` exists and proves each code finds itself first in search.
- **The page owns its words** (`HEADING`, `SHORT`, `noun`, the facts' labels in `lib/sentiment.ts`); it does not show `summary.text`. The heading is always **"Market futures"** (owner decision: no verdict words anywhere, aria labels and page title included; a test pins it for every state).
- States: loading; signed out / offline (`OptionsPanels`); `No data yet` (the API's own 503 code `sentiment_unavailable`; any other 503 is "Can't reach MICH"); with no reading the lean marker is absent and the heading stays.
- **Weight:** the rows of a closed "more" are not rendered, a chart is drawn only for the open market. The payload is one request (0.7 MB, 110 kB gzipped by the API; Next's proxy hop does not compress, Cloudflare does at the edge).
- **Breakpoints:** the left column (reading + search) from 960 px; the one-line market row and the chart-beside-facts open market only from **1360 px** (the results column is too narrow before; decisions.md). Phone-row styles serve everything below 1360. The design's own 960 px switch overflowed.
- Gridline labels need decimals chosen from the step.

## Don't break

- The search sheet needs `body.search-open` set **before** its input is focused (a hidden input refuses focus): `FindSheet` sets it in its own effect, which must run before the focus call (a parent's effect runs after the child's).
- `<details>` for "more" is controlled (`open` + `onToggle`). `.mkt` rows are buttons; an "Also listed" row is a plain div with `id="k-SYM"`.

## Checking live

The fake-Access stack (`web/CLAUDE.md`, "Checking pages live") with `MICH_FUTURES_DIR=<scratch>` holding a copy of `sentiment.json`. The API picks up a swapped file at once: copy a variant over it to see the mixed and risk markers, no marker, and "No data yet" (delete the file). `next start` and uvicorn do not reload: restart both after a build or an API edit.
In a worktree `next build` can write a stray `MICH/` dir at the worktree root: delete it, and never `git add -A` at the root.
A fresh-subagent review found real problems in the layout and `shape()`: repeat it after layout or `shape()` changes.
