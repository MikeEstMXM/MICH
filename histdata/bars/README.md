# histdata/bars — Alpaca daily bars for the Nasdaq universe

Step 2 of the MICH histdata project (plan: `~/boss/projects/mich-nasdaq-data/plan.md`; step 1 = `../universe`).
This card is the **probe**: it measures how Alpaca's free plan behaves and ships the reusable client the bulk pull will use.
The bulk pull itself is not built yet. **Read `PROBE.md` first**: it holds the measured limits, the surprises (no data before 2016,
ticker reuse, flat fill) and the recommended pull design.

## What is here

| Path | What |
|---|---|
| `mich_bars/client.py` | `AlpacaClient`: key loading, sliding-window rate limiter (150/min), retry/backoff (429, 5xx, network), pagination merge (`get_bars`), gzip response cache, `session_date()` |
| `mich_bars/config.py` | data/secrets paths, env-file parser (keys go into variables, never `os.environ`, never logs) |
| `mich_bars/sessions.py` | trading calendar from `/v2/calendar` → `bars/calendar.parquet` |
| `mich_bars/probe.py` | the probe: one function per question, results in `reports/alpaca_probe_results.json` |
| `PROBE.md` | findings + bulk-pull recommendation |
| `tests/` | unit tests, no network (fake HTTP session and fake clock) |

## Run

```bash
cd histdata/bars
uv sync
uv run pytest -q                              # unit tests
uv run python -m mich_bars.probe              # prints saved results; add --rerun to recompute from the cache (free, no network except q2_recency)
uv run python -m mich_bars.probe q5b_rate_limit q5c_sustained q10b_live_timing   # live-only rate/timing tests (~4 min, hits the API)
```

## Where things live

* Secrets: `~/data/mich/secrets/alpaca.env` (mode 600; `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET`, `ALPACA_BASE_URL`, `ALPACA_DATA_URL`).
  Override the folder with `MICH_SECRETS_DIR`. Never in the repo, logs, cache files or test fixtures (a test checks this).
* Data: `~/data/mich/nasdaq/` (override with `MICH_DATA_DIR`): `raw_api/<source>/<xx>/<key>.json.gz` (every response; request
  params, status, rate-limit headers, body; no auth), `bars/` (calendar now; bar tables later), `reports/`.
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
