# histdata/sp500: S&P 500 membership tag

What the tables are and how to run the build: `README.md`. This file is the traps. The API's use of the tag (`u=sp500`, `members_only`): `api/mich_api/CLAUDE.md`, "Index filter", and `api/mich_engine/CLAUDE.md`.

Build: `cd histdata/sp500 && uv run python -m mich_sp500 build` (also `validate`, `update`), then restart the API. The daily job runs `update` itself and restarts the API when the member list changed. Output: `~/data/mich/sp500/` (`MICH_SP500_DIR` here; the API reads it as `MICH_INDEX_DIR`).
Inputs are the researcher's files, kept unchanged in `source/`. Current numbers (spells, member-days, coverage by year, pending changes applied): `~/data/mich/sp500/BUILD.json`.

- `index_membership_spans.parquet` is the truth: one row per (spell, bars symbol, date range): `index_id, spell_id, symbol, symbol_basis ('bars'|'asof'), from_date, to_date (inclusive, null = still a member), company_name, issuer_cik, flags`.
  `asof` rows are members for which we hold no bars; the API ignores them.
- `index_membership_daily.parquet` is the tag: one row per (symbol, date) that is a member **and has a raw bar**. Join on (symbol, date).
- A member from `added_date` through the day before `removed_date`. About 502-507 members on every session; coverage is 99.8% of member-days overall (99.3% in 2016, 99.99% in 2026).
  Still without bars: STI, SKYD/PARA 2022-2025, FTI, ARNC before 2016-11, TE, SNDK, the first days of a just-added company before its first bar, and one-to-five-day stubs at spell edges. 48 NYSE members were pulled on 2026-12-01 (with six predecessor tickers: `histdata/bars/extra_symbols.csv`) and tied to their spells by `map_overrides.csv`.
- members/session in `BUILD.json` counts ALL spans (including as-of); the tagged daily parquet is a little lower. Say which basis you checked.

## Never join on the as-of ticker

Bars are not stitched across renames or reused tickers: IR before 2020-03-03 is Gardner Denver (Ingersoll-Rand plc sits under TT); KORS has no bars, CPRI holds its history. The tag follows the researcher's symbol map. IR's bars are one continuous series, so IR is tagged from 2020-03-03 only.
Renamed companies are tagged on the successor ticker (FBIN, GAP, BFH, DINO). Corrections to the map live in `map_overrides.csv` (PARA's bars are not Paramount: that spell is tagged on VIAC 2019-12..2022-02 and untagged otherwise); an override that matches nothing fails the build; `validate` flags penny / zero-volume mappings.
The researcher's map can be wrong: check mapped symbols for a zero-volume share or penny prices. After an override, compare `all` vs raw 1-day returns inside each tagged range: a gap above 15% means a mis-applied adjustment (found TGNA: a spin-off booked as a 3:1 reverse split). The audit recipe is the `mich-sp500-override-audit` skill.

## Pending changes

Announced changes are data: `pending_changes.csv`, applied when the build date reaches the effective date (SN replaced AES on 2026-12-02, applied by the daily run on its own). **A new index change = one row in that CSV.** The daily run warns when Wikipedia's list differs from ours (normal for a day or two after a change; if it lasts more than 2-3 days, add the row).
The symbol map ends 2026-11-27, so `extend_open_segments` carries members forward, including ones removed by a pending change: check `BUILD.json` after a change.

## Confidence

Membership dates come from Wikipedia + fja05680 (community sources); 4 events were checked against S&P releases: confidence moderate.
