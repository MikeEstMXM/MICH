# histdata/crosscheck — Alpaca bars vs Tiingo

Independent check of Alpaca daily bars against a second source (Tiingo) on 30 hand-picked symbols: 20 delistings and 10 large
caps. Results and what they mean: **[RESULT.md](RESULT.md)** (read that first). Part of the MICH histdata project
(plan: `~/boss/projects/mich-nasdaq-data/plan.md`); sits next to `histdata/universe/` and reads its output.

## Run

```bash
cd histdata/crosscheck
uv sync
uv run pytest -q                          # 35 tests, no network, no real keys
uv run python -m mich_crosscheck sample   # the 30 symbols with their universe facts
uv run python -m mich_crosscheck fetch    # live calls, cached; stops at the first Tiingo 429 (exit code 2)
uv run python -m mich_crosscheck analyse  # cache only: writes the reports below and refreshes the tables in RESULT.md
```

`fetch --only alpaca|tiingo` and `fetch --symbols WFM LK` narrow it. A second `fetch` makes no API calls (everything is cached).

## Where things are

| What | Where |
|---|---|
| Sample + why each symbol was picked | `mich_crosscheck/sample.py` |
| Tiingo client (one request per symbol, 4 s pacing, stops on 429, token in header only) | `mich_crosscheck/tiingo.py` |
| Alpaca client (`feed=sip`, raw + all, paging, Retry-After, `/v2/calendar`) | `mich_crosscheck/alpaca.py` |
| Comparison rules (pure functions) | `mich_crosscheck/compare.py` |
| Fetch/analyse glue | `mich_crosscheck/pipeline.py`, `cli.py` |
| RESULT.md table generation | `mich_crosscheck/report.py` |
| Raw API cache (gzip JSON, no keys inside) | `~/data/mich/nasdaq/raw_api/tiingo/`, `raw_api/alpaca_crosscheck/` |
| Results | `~/data/mich/nasdaq/reports/crosscheck/`: `symbols.csv` (one row per symbol), `days.parquet` (every session, both sources side by side + cause), `disagreements.csv`, `sample.csv` |

Data dir override: `MICH_DATA_DIR`. Keys: `~/data/mich/secrets/tiingo.env` (`TIINGO_API_KEY`) and `alpaca.env`
(`ALPACA_API_KEY_ID`, `ALPACA_API_SECRET`, `ALPACA_DATA_URL`, `ALPACA_BASE_URL`); override the folder with `MICH_SECRETS_DIR`.
Keys are read in code and never printed, cached or committed. No trading calls: only `GET /v2/stocks/bars` and `GET /v2/calendar`.

## Definitions (from the project brief)

- *has bars* = at least one bar returned; *missing day* = exchange session (Alpaca calendar) between a source's first and last
  bar with no bar; *flat fill* = bar with O=H=L=C=previous close and volume 0.
- Close comparison = (Alpaca raw close − Tiingo close) / Tiingo close; "agree" = within 0.5%.
- Adjusted agreement: factor = adjusted/raw in each source, each normalised to its value on the last common day, then the
  ratio of the two factors (so different adjustment base dates don't matter).
- Per-day cause labels are heuristic, first matching rule wins (see `compare.flag_causes`).

Tiingo free limits (about 50 requests/hour, 1,000/day, 500 unique symbols/month) mean this approach does not scale to the full
universe; it is a spot check.
