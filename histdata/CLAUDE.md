# histdata: the offline data tools

Seven `uv` projects (each: `README.md`, `docs/decisions.md`, `mich_<name>/`, `tests/`, `uv.lock`; run with `uv run --frozen`). They build and refresh the data the app reads; they run on the host, are **not deployed as containers**, and are not imported by the API.
**Data never goes in git** (`*.parquet`, `data/` are ignored). Tests: `just check histdata` (the tests use no network).

| Project | Package | What |
|---|---|---|
| `universe/` | `mich_universe` | the universe of listed and delisted symbols (`universe.parquet`) |
| `bars/` | `mich_bars` | Alpaca daily bars, raw master + `adjustment=all`, calendar, `symbol_summary` |
| `crosscheck/` | `mich_crosscheck` | compares Alpaca with Tiingo on 30 symbols (`RESULT.md`) |
| `report/` | `mich_report` | the completeness report: recomputes every number from the Parquet, offline, no keys (`uv run python -m mich_report --date YYYY-MM-DD`; writes to `~/bot-work/default/` with CSVs next to it, copies in `~/data/mich/nasdaq/reports/completeness/`) |
| `sp500/` | `mich_sp500` | S&P 500 membership as a (symbol, date) tag: `histdata/sp500/CLAUDE.md` |
| `daily/` | `mich_daily` | the daily update that runs universe, bars and sp500 in one go: `histdata/daily/CLAUDE.md` |
| `futures/` | `mich_futures` | the futures jobs (closes + CFTC positions, and the nightly contract prices behind the Futures pages): `histdata/futures/CLAUDE.md` |

## Findings to keep in mind (from the completeness report)

- Never join bars on symbol alone: tickers are reused, and 811 of 1,869 renamed pairs return the same history under both tickers (Alpaca duplicates a rename under old and new symbol).
- End each series at its last bar **with volume > 0**, not at the delist date. There are no bars before 2016-01-04.
- `list_date` is only the first snapshot that saw a symbol: never clip bars at it; use it only to split companies on a reused ticker.
- `status=delisted` includes renames and transfers: consumers must use `terminal_delisting`; join bars on (symbol, date range), never `security_id`.
- Alpaca `adjustment=all` has negative or absurd prices for a few names (JTAI, LDTC, PRSR; reverse-split chains such as BINI) and rounds volume to 0 after reverse splits; raw is the master.

## Working on live data

- Before touching live parquet, copy `adjustment=raw|all`, `_state` and `sp500` to `~/data/mich/backup-<date>*`; the bars store is repaired with `store.read_letter` / `write_atomic`. A test or a review must never write the live folder (tell reviewers it is read-only).
- duckdb and pandas are not in the system python: run analysis scripts with `uv run python file.py` inside a project folder.
- Wanted symbols outside the universe go in `histdata/bars/extra_symbols.csv` (any day; a full-history backfill follows).
