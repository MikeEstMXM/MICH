# web/components/compose: the composer screen (`/options/compose`, Mine in `/options`)

Private like the rest of `/options` (rules in `web/CLAUDE.md`: no link from the public site, no warnings or editorial text). Phone first. Spec: `~/boss/projects/mich-options/design/composer/spec.md` (screenshots in the same folder, build shots in `build-shots/`);
decisions and deviations: `docs/decisions.md` > Composer UI. The API and spec behind it: `api/mich_api/CLAUDE.md`, `api/mich_composer/CLAUDE.md`.

## Files

- Here: `ComposePage.tsx` (state and glue: boot, draft, preview, run, save/delete, overlay), `PayoffChart.tsx` (the shape: tween, scrub, drag a bend), `Blocks.tsx` (Holding, Legs + editors, Only when), `PriceLine.tsx` (strike and holding lines), `IndexBlock.tsx` (SPY | QQQ), `Stepper.tsx`, `Seg.tsx`, `PeriodBlock.tsx`,
  `ComposeActions.tsx` (Run/Save and their states), `ComposeResult.tsx` (result + overlay select), `StartFrom.tsx`, `ComposeHead.tsx` (title, sentence with its changed words, minimum); hooks `usePreview.ts`, `useRunner.ts`, `useOverlay.ts`; `app/options/compose/error.tsx` drops the kept draft if the page ever crashes.
- **Pure parts, in `web/lib/`** (a file there will not load these notes): `compose.ts` (types + client + `pollRun`), `compose-state.ts` (which draft opens, Save vs Saved, what the preview state claims), `compose-draft.ts` (every editing rule, the auto name, the words, `localCurve`, stored-draft parsing), `overlay.ts` (overlay alignment), `symbols.ts` (the strategy's index).
- CSS: `web/app/compose.css` is the design mock's, ported as it is (class names final); `/options` imports it too (Mine, overlay line). `Options.tsx`, `OptionsPicker.tsx`, `OptionsResults.tsx`, `OptionsBar.tsx`, `ResultParts.tsx`, `Charts.tsx` carry the Mine group, the saved strategy's Settings and an optional overlay series.

## Rules

- **The draft is the API's spec** (version 2; a stored version 1 draft is migrated on read, `migrateV1`): there is no translation layer. `localStorage` key `mich-compose-draft` keeps `{spec, savedId, period, custom}`; `?id=MINE_...` always loads the server's version, `?t=collar|cc|psc|blank` a template.
- **The preview (150 ms debounce, the first at once) is the only source** of the sentence, code line, minimum, curve, per-leg strike/premium and facts; an older answer never overwrites a newer one. The page writes the auto name itself.
- The screen follows the strategy's index: any wording that names it comes from `sym` or the result, never a literal "SPY". The code line starts with the index; Mine reads `underlying` from meta.

## Don't break

- `usePreview` compares `for === spec` by **object identity**: every edit makes a new spec object.
- `PayoffChart`'s tween inputs must stay the same arrays between renders (a fresh array per render loops forever).
- The Stepper takes a typed value on blur/Enter and the parent clamps it; `exitRange` keeps a sold leg's profit and a bought leg's loss at 90 or less (the API refuses more).
- `localCurve` is pinned to the API's curve by the shared preview examples `api-examples/composer/preview-*.json` (within 0.05% of capital).

## Tests and live checks

- `web/tests/compose-draft.test.ts` (rules, words, `localCurve` against the shared preview examples), `compose-state.test.ts` (opening, dirty, preview state), `api-examples.test.ts` (every composer answer against the types and the client), `compose.test.ts` (client, polling, overlay alignment), `compose-ui.test.ts` (markup of the parts and states), `proxy.test.ts`.
  The previews are refreshed by `just examples` (the API's tests build them from a made-up SPY and QQQ price). `ComposePage`, `usePreview`, `useRunner` and `useOverlay` (React effects) have no unit tests: their decisions live in the tested lib files.
- Live: the fake-Access stack (`web/CLAUDE.md`, "Checking pages live") plus the worker: `worker/` venv, `PYTHONPATH=worker:worker/vendor/citronix:api CITRONIX_HISTORICAL_DATA_DIR=<citronix>/options_backtester/fixtures/options_data/SPY MICH_WORKER_CACHE=<scratch> MICH_WORKER_HOST=127.0.0.1 MICH_WORKER_PORT=8180 .venv/bin/python -m mich_worker serve`;
  the API with `MICH_COMPOSER_DIR=<scratch> MICH_WORKER_URL=http://127.0.0.1:8180`. A backtest takes 10-40 s; a Save queues 5 pre-runs.
