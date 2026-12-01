# histdata/sp500: S&P 500 membership as a point-in-time tag

Answers "was this stock in the S&P 500 on this day?" for every (symbol, date) of our Alpaca bars, 2016-01-04 onwards,
delisted companies included (no survivorship bias). The API and engine read the result (`MICH_SP500_DIR`); nothing here is deployed.

## Where things are

| Path | What |
|---|---|
| `~/data/mich/sp500/source/` | The researcher's dataset, copied unchanged (722 membership spells, symbol map, missing-bars list, report). `MANIFEST.json` has hashes and row counts. Never edited by the build. |
| `~/data/mich/sp500/index_membership_spans.parquet` | **The truth.** One row per (spell, bars symbol, date range): `index_id, spell_id, symbol, symbol_basis, from_date, to_date, company_name, issuer_cik, flags`. `to_date` is inclusive (the day before removal), null = still a member. `symbol_basis` is `bars` (the symbol our bars use for those dates) or `asof` (member, but we hold no bars: the as-of ticker, informational only). |
| `~/data/mich/sp500/index_membership_daily.parquet` | **The tag.** One row per (symbol, date) that is a member and has a bar in `adjustment=raw`: `index_id, symbol, date, spell_id`. Join it to bars on (symbol, date). 1.33 M rows, about 3 MB. |
| `~/data/mich/sp500/BUILD.json` | What the last build used and found: build date, input hashes, member-days, coverage by year, pending changes. |
| `map_overrides.csv` (this folder, in git) | Corrections to the researcher's symbol map that were checked against the bars (drop / add a stretch of a spell's bars symbol). Applied at every build; one that matches nothing fails the build. |
| `pending_changes.csv` (this folder, in git) | Announced changes not yet in the source data. Applied automatically once the build date reaches `effective_date`. |

The tables are generic: `index_id` is a column (`sp500` today), so another index is another source plus another id.

## Use it

```sql
-- bars of S&P 500 members on each day (DuckDB)
select b.* from read_parquet('~/data/mich/nasdaq/bars/adjustment=raw/letter=*/*.parquet') b
join read_parquet('~/data/mich/sp500/index_membership_daily.parquet') m
  on m.symbol = b.symbol and m.date = b.date and m.index_id = 'sp500';
```

The MICH Sim API takes the same data as `u=sp500` (see the repo README). Always join on (symbol, date): the bars are not
stitched across renames and a ticker can belong to a different company at another time (IR before 2020-03-03 is Gardner
Denver), which is why the tag is attached to the symbol the symbol map names for those dates, never to the as-of ticker.

## Refresh

```bash
cd histdata/sp500
uv sync
uv run python -m mich_sp500 ingest --from <folder with membership.parquet + membership_bars_symbol_map.parquet>   # only for a new source drop
uv run python -m mich_sp500 build [--as-of YYYY-MM-DD]     # ~6 s; default build date = today
uv run python -m mich_sp500 validate                        # member count 500-507 on every session, daily == spans x bars
uv run pytest -q                                            # 27 tests (17 on a synthetic world, 10 on the real tables)
```

The daily update (`histdata/daily`) runs `uv run python -m mich_sp500 update` after the new bars land: it rebuilds into a scratch
folder, validates, and replaces the live tables only when valid and only when their content changed (a failed validation leaves
yesterday's tables and exits 1). It also compares our member list with Wikipedia's constituents table (advisory warning only).
Restart the API afterwards: it reads the tables at start-up.

### Entering a new index change

No free machine-readable source announces changes in time (S&P DJI publishes press releases; Wikipedia's table lags by a day or
two and is only used as a check). Add one row to `pending_changes.csv` and commit:

```
sp500,2026-12-02,AES,SN,SharkNinja Inc.,SN,2026-11-23,"S&P DJI release 2026-11-23: ..."
```

(`index_id, effective_date, remove_ticker, add_ticker, add_company_name, add_bars_symbol, announced, source_note`.) The first
daily run on or after `effective_date` (New York) applies it: the removed company is a member through the day before, the new one
from the effective date. A change the source already contains is skipped, not doubled. The map of a member ends where the
researcher's data ended (2026-11-27); a current member (or one removed by a pending change) is carried forward on the same bars
symbol (`extend_open_segments`). A member that changes ticker after that date needs a row in `map_overrides.csv`; the Wikipedia
check is what shows it.

## Known limits (details in docs/decisions.md)

* Membership dates come from community sources (Wikipedia changes table, fja05680), spot-checked against S&P releases on
  4 events: confidence moderate. The researcher's report is in `source/researcher-report.md`.
* 96.1% of member-days have a bar (91.8% in 2016, 99.6% in 2026). The rest are companies whose bars we do not hold
  (78 spells, 51 with none: AVB, CTRA, K, IPG, HES, DFS ...). They are in `spans` as `asof` rows. Filling them is a separate decision.
* 21 of 722 spells have no CIK; as-of tickers before 2019 for renamed members are the weakest field (unused by the tag).
