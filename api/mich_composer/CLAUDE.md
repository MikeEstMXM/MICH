# api/mich_composer: the composer spec and everything derived from it

Stdlib only. Used by **both** the API (`mich_api/composer.py`) and the worker (`worker/mich_worker`), so a change here is a change to both:
run `just check api worker`. The contract is `docs/composer-spec.md` (keep it in step); the routes are in `api/mich_api/CLAUDE.md`, the compiler in `worker/CLAUDE.md`.

Files: `spec.py` (validation, migration, hash), `describe.py` (sentence + code line), `preview.py` (payoff curve, minimum capital, per-leg strike and premium), `templates.py`, `shape.py` (result shape), `builtins.py` (the built-in strategies' keys for window-matched runs).

## Spec rules that bite

- `dte` is one setting per strategy (not per leg). `risk_budget_pct` only on buy legs (a yearly premium budget: sizing is `capital x pct x dte/365` a cycle).
- Sold calls need cover (shares + bought calls; a bought leg that can exit early does not count); no naked short puts by share count. The compiler rounds per leg, so cover is checked on the rounded counts (two 0.5 calls on 3 blocks would sell 4: the spec trims them).
- Names are at most 40 characters; the hash ignores the name.
- `exitRange` in the screen keeps a sold leg's profit and a bought leg's loss at 90 or less: the API refuses more.
- **Change the schema = bump `SCHEMA_VERSION`** (now 2), keep reading the old one (`READ_VERSIONS`, `_migrate_v1`), update `docs/composer-spec.md`, the templates and `tests/composer/test_spec.py`.
  Version 1 specs (saved ones too) are read as SPY in memory and never rewritten. Version 2 added `underlying` (SPY | QQQ, one per strategy), `core.pct`, `when.vs_sma`.
- `execution.no_quote` (`skip` by default) exists because citronix's built-ins treat a missing quote three different ways; the worker's compiler honours it exactly (`worker/CLAUDE.md`).

## Preview

Pure arithmetic in the API, no citronix: Black-Scholes at a stated volatility, rate and yield per symbol (SPY 20%, QQQ 25%; the response states them). The curve is exact in shape and estimated in height.
`web/lib/compose-draft.ts` `localCurve` redraws it client-side from the last preview and is pinned to this code by the shared examples `api-examples/composer/preview-*.json` (the API's test fails when the preview changes: `just examples` rewrites them, and the web test then says whether `localCurve` still agrees).

## builtins.py

The keys of the built-in SPY strategies that window-matched runs use; `api/scripts/run_options.py` holds the same list. A test pins that they are equal. Edit this file, not the script, to add one (the script's edit reruns everything on the host).
