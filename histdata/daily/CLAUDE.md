# histdata/daily: the daily data update

Commands, inputs, outputs and the status-file fields: `README.md`. This file is who runs it and the traps.

`cd histdata/daily && uv run --frozen python -m mich_daily`. It runs from the systemd user timer `mich-daily.timer` at **07:00 UTC** every day, through `~/sysop/scripts/mich-daily-run.sh` (owned by @system-manager), which **restarts the API container itself when new data arrived**
(new bars or a changed member list). `mich-daily-watch` (a Hermes cron) alerts on `failed`, more than 2 sessions behind, or a status file older than 36 h. About 3 min on a quiet day (mostly the universe refresh), about 7 min with a new session.
It runs the universe refresh, the bars update (raw master + `all` kept in step) and the S&P 500 membership rebuild, and writes `~/data/mich/status/daily_update.json` (`state` ok|warn|failed, `last_date`, `rows_added`, `warnings`) plus one line in `~/data/mich/nasdaq/logs/daily_update.log`. Exit 1 = a real failure.
**`warn` is normal on many days** (jumps with no announced split, Alpaca revising history, Wikipedia's member list differing for a day or two after an index change).

- **Idempotent:** a re-run changes no file. The data's last session is whatever the status file says, never a fixed date and never the calendar's last row.
- Alpaca re-adjusts `all` for every new dividend or split, so the update re-pulls the full `all` history for symbols with a new action or a moved overlap-day close. `raw` rows are never overwritten. `raw` and `all` must keep identical (symbol, date) sets.
- Alpaca `all` adjusts ahead of the ex-date and can return SHORTER history after a reorganisation (PBK) or wrong history (a TGNA spin-off): never replace blindly. Corporate-action field names differ per type (`spin_offs` has `source_symbol`; `unit_splits` has `old/new_symbol` + `effective_date`).
- Renamed tickers are duplicated under the old and the new symbol at Alpaca; tag the successor (`histdata/sp500/CLAUDE.md`).
- Reproduce a bug without network: a scratch pytest file importing `tests/test_update.py` (`FakeAlpaca`, `seed`, `new_world`, `run`); the 80% bar-count gate needs `force=True` when a test drops one of three symbols.
- A fresh-subagent review found real bugs in both rounds (live data damage in round 1): always run one on this pipeline, and tell it the live data is read-only.
- Details: `histdata/bars/README.md` ("Daily update"), each project's `docs/decisions.md`.
