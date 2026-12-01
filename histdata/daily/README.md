# histdata/daily: the daily MICH data update

One command keeps the MICH data current: new bars, the universe, the S&P 500 membership tag.

```bash
cd /home/mharm/code/MikeEstMXM/MICH/histdata/daily
uv run --frozen python -m mich_daily            # the whole update (cron runs exactly this)
uv run --frozen python -m mich_daily --dry-run  # bars only: window and pending corporate actions, writes nothing
uv run --frozen python -m mich_daily --only bars,sp500
uv run --frozen python -m mich_daily --today 2026-12-02   # pretend it is that New York date
uv run --frozen python -m mich_daily --force    # accept a session with far fewer bars than the day before
```

It needs `~/data/mich/secrets/alpaca.env` (the existing Alpaca key setup, nothing new), outbound internet, and room for a rewrite of the bars
folder (2.5 GB; letter files are replaced atomically, so allow a few hundred MB extra). Peak RAM was not profiled; the catch-up
run (1.2 M rewritten rows) ran fine on this host. Run it from this folder as the same user that owns `~/data/mich`.

**When:** once a day at **07:00 UTC**, every day of the week. The window ends at the last session strictly before today in New
York, which is complete by then; weekends and holidays are no-ops (the calendar decides; no pull for the window). A day with
nothing to do takes about 2.5 min (nearly all of it the universe refresh); a day with one new session about 7 min.

## What it runs (each step is also a command of its own project)

| step | command | what it does | failure means |
|---|---|---|---|
| universe | `histdata/universe`: `python -m mich_universe refresh` | today's public listing files into the cache, new Form 25 filings, rebuild `universe.parquet` (no Wayback) | warning; error only after 5 days in a row |
| bars | `histdata/bars`: `python -m mich_bars update` | new sessions into `adjustment=raw` (master) and `all`; corporate actions; flags | **failed run** |
| sp500 | `histdata/sp500`: `python -m mich_sp500 update` | rebuild membership into a scratch folder, validate, publish only if valid; pending changes; Wikipedia cross-check | **failed run** (skipped if bars failed) |

Details and reasons: `histdata/bars/README.md` ("Daily update") and `docs/decisions.md` of each project.

## Outputs, for the monitor

* **Status file `~/data/mich/status/daily_update.json`** (`MICH_STATUS_DIR`): `state` (`ok` | `warn` | `failed`), `last_date` (last
  session stored), `expected_last_session`, `sessions_behind`, `sessions_added`, `rows_added` {raw, all}, `membership_as_of`,
  `warnings` (max 30), `errors`, `steps` (per-step numbers), `finished_utc`, `last_success_utc`, `duration_s`. Written atomically,
  also on failure. Suggested alert: `state == "failed"`, or `sessions_behind > 2`, or `finished_utc` older than 36 h.
* **Log** `~/data/mich/nasdaq/logs/daily_update.log` (rotating) and stdout: step output plus **one summary line**, e.g.
  `MICH daily WARN: last_date=2026-11-30 sessions_added=0 rows_added raw=0 all=0 universe=ok members=503 warnings=1 errors=0 in 141s`.
* **Exit code** 0 = data is current (state ok or warn), 1 = real failure.
* Per-day flag details: `~/data/mich/nasdaq/bars/_daily/flags_<date>.csv`; per-step raw results: `~/data/mich/status/steps/`.

`warn` is normal on most days (e.g. the S&P change still waiting for its date, a few price jumps to eyeball). Warnings are
advice, not alarms.

## Idempotent and resumable

Re-running the same day changes no data file (checked: identical file list, sizes and mtimes, same membership and universe hashes).
One run at a time (`~/data/mich/status/daily.lock`; a second run exits 0 and says so). A crash leaves yesterday's consistent state;
the next run redoes the missing window from the response cache. Missing several days (outage) needs nothing special: the window is
every missed session.

## After a successful run: restart the API

The MICH Sim API reads the bars, universe and membership at start-up (catalogue cached by file signature). New data is not seen
until the container restarts. This command does not touch Docker; whoever schedules it adds the restart (e.g. only when
`rows_added.raw > 0` or `steps.sp500.changed` is non-empty in the status file).

## Entering an S&P 500 change

There is no free machine-readable source for announcements (S&P DJI publishes press releases). Add a row to
`histdata/sp500/pending_changes.csv` (columns in the file: `index_id,effective_date,remove_ticker,add_ticker,add_company_name,
add_bars_symbol,announced,source_note`), commit it. The next daily run applies it as soon as the New York date reaches
`effective_date`. Membership starts on `effective_date`; the daily tag only holds days that have a bar. The daily run also compares
our member list with Wikipedia's constituents table: a difference that lasts more than 2-3 days after an effective date is a warning
that a change was missed. See `histdata/sp500/README.md`.

## Tests

`uv run --frozen pytest -q` here (orchestrator, fake steps), and in `histdata/bars`, `histdata/sp500`, `histdata/universe` for the
steps (no network needed).
