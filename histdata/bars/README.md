# histdata/bars — Alpaca daily bars for the Nasdaq universe

Step 2 of the MICH histdata project (plan: `~/boss/projects/mich-nasdaq-data/plan.md`; step 1 = `../universe`).
Two jobs: the **probe** (how Alpaca's free plan behaves; read `PROBE.md` first) and the **bulk pull** (every symbol that could have traded
on Nasdaq, 2016-01-04 → last completed session, `adjustment=raw` and `all`, feed=sip). **Results of the pull: `BULKPULL.md`.**
Alpaca has nothing before 2016-01-04, so delistings before 2016 are not served by this source.

## What is here

| Path | What |
|---|---|
| `mich_bars/client.py` | `AlpacaClient`: key loading, sliding-window rate limiter (150/min), retry/backoff (429, 5xx, network), pagination merge (`get_bars`), gzip response cache, `session_date()` |
| `mich_bars/config.py` | data/secrets paths, env-file parser (keys go into variables, never `os.environ`, never logs) |
| `mich_bars/sessions.py` | trading calendar from `/v2/calendar` → `bars/calendar.parquet` |
| `mich_bars/probe.py` | the probe: one function per question, results in `reports/alpaca_probe_results.json` |
| `PROBE.md` | findings + bulk-pull recommendation |
| `mich_bars/symbols.py` | symbol plan: universe symbols ∪ Alpaca active ∪ inactive assets → `bars/symbol_manifest.parquet` (origin, tier, flags, skip reason), batches of 200 |
| `mich_bars/pull.py` | resumable puller: unit = (batch, adjustment); journal + one parquet part per unit; unit that fails is split in halves |
| `mich_bars/compact.py` | parts → `bars/adjustment=raw|all/letter=X/part-0.parquet` (typed schema, sorted by symbol, date) |
| `mich_bars/validate.py` | post-pull checks → `reports/bars_validation.json` and `bars/symbol_summary.parquet` |
| `mich_bars/eras.py` | re-pulls reused tickers with `asof` inside each universe era → `bars_asof/`, `bars/reuse_eras.parquet` |
| `mich_bars/cli.py` | `python -m mich_bars plan|pull|status|compact|validate|eras` |
| `BULKPULL.md` | numbers and caveats of the finished pull |
| `tests/` | unit tests, no network (fake HTTP session and fake clock) |

## Run

```bash
cd histdata/bars
uv sync
uv run pytest -q                              # unit tests
uv run python -m mich_bars.probe              # prints saved results; add --rerun to recompute from the cache (free, no network except q2_recency)
uv run python -m mich_bars.probe q5b_rate_limit q5c_sustained q10b_live_timing   # live-only rate/timing tests (~4 min, hits the API)
```

## Bulk pull: run it

```bash
cd histdata/bars
uv run python -m mich_bars plan                 # symbol plan + window (frozen in bars/_state/run.json on first use)
uv run python -m mich_bars pull                 # ~36 min for 398 units; kill/restart is safe, finished units are skipped (journal) and pages come from the cache
uv run python -m mich_bars status               # progress from the journal (no network)
uv run python -m mich_bars compact              # parts -> bars/adjustment=raw|all/ (add --dataset asof for the era re-pull)
uv run python -m mich_bars eras                 # asof re-pull for reused tickers (~6 min)
uv run python -m mich_bars validate             # report: reports/bars_validation.json
```

Run `pull` in the background; progress goes to `~/data/mich/nasdaq/logs/bars_pull.log` every 30 s (no keys). To refresh to a later date,
delete `bars/_state/run.json`, `journal*.jsonl` and `bars/_parts/` (new window = new cache keys) and run again (compaction now ignores parts the journal does not call ok); raw is the master, `all` moves when new
splits/dividends appear, so re-pull both together.

Reading the data: `pandas.read_parquet("~/data/mich/nasdaq/bars/adjustment=raw")` or DuckDB `read_parquet('.../adjustment=raw/**/*.parquet')`.
Columns: symbol, date (NY session date, date32), open/high/low/close (float64), volume, trade_count (int64), vwap. **Join on (symbol, date range)**
using the universe's `list_date`/`delist_date` and `bars/reuse_eras.parquet` for reused tickers, never on symbol alone.

## Where things live

* Secrets: `~/data/mich/secrets/alpaca.env` (mode 600; `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET`, `ALPACA_BASE_URL`, `ALPACA_DATA_URL`).
  Override the folder with `MICH_SECRETS_DIR`. Never in the repo, logs, cache files or test fixtures (a test checks this).
* Data: `~/data/mich/nasdaq/` (override with `MICH_DATA_DIR`): `raw_api/<source>/<xx>/<key>.json.gz` (every response; request
  params, status, rate-limit headers, body; no auth), `bars/` (calendar, symbol manifest, bar datasets, manifests, `_parts/` and `_state/` working files), `reports/`.
* Only read-only GETs are made: market data (`/v2/stocks/bars`, `/v1/corporate-actions`) and, on the paper host,
  `/v2/assets` and `/v2/calendar`. No trading endpoints are used or wrapped.

## Client in 10 lines

```python
from mich_bars.client import AlpacaClient
cl = AlpacaClient(source="alpaca_bars")             # reads ~/data/mich/secrets/alpaca.env
res = cl.get_bars(["WFM", "AAPL"], "2016-01-04", "2026-11-27", adjustment="raw")   # all pages, merged per symbol
res.bars["WFM"][0]      # {'t': '2016-01-04T05:00:00Z', 'o':..., 'h':..., 'l':..., 'c':..., 'v':..., 'n':..., 'vw':...}
res.pages, res.cached_pages, res.n_bars
```

`end` must be a completed session (see PROBE.md §2: `end=today` is a 403 on the free plan).

## Deployment

None. This is an offline data tool run by hand on the host; nothing here is deployed or exposed.
