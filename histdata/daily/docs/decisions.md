# histdata/daily: decisions

* **Orchestrator, not a script that imports the others.** Each step is a command of its own project (own venv, own tests) run as a
  subprocess with `--result-file`; this package only has the standard library. The orchestrator deletes the result file before each
  step, so yesterday's result can never be read as today's.
* **Step failure rules.** bars and sp500 failing = failed run (exit 1). The universe is metadata and the bars plan already covers
  what Alpaca lists, so a universe failure is a warning; five failures in a row become an error (a source has probably changed).
  sp500 is skipped when bars failed (it would tag a stale window).
* **Status file is the monitor interface.** Atomic write, always written (also on failure), `last_success_utc` kept across failures,
  `sessions_behind` computed from the calendar, not from the clock.
* **One lock for the whole run** (`status/daily.lock`, non-blocking): an overlapping cron run exits 0 and logs it. The bars step has
  its own lock as well, so `mich_bars update` run by hand cannot collide.
* **Warnings are capped (30)** and every list in them is trimmed: the status file stays small enough to read on a phone.
* **Run time 07:00 UTC, every day.** Window end = last session strictly before today in New York (the free plan refuses `end=today`
  and the previous session is long complete). Weekends and holidays are no-ops by the calendar. Daily rather than weekdays-only so
  a missed Friday run heals on Saturday.
* **No Docker, no scheduling, no API restart in here.** Out of scope on purpose (deploy is @system-manager's); the README says the API
  needs a restart after new data.
* **Found in the first real run:** the membership map (researcher's source) ends on 2026-11-27, so the pending AES -> SN change, applied
  with a build date of 2026-12-02, would have dropped AES's last two member sessions (count 502, inside the validator's 500-507 range,
  so silent). Fixed in `extend_open_segments` (members removed after the map's end are carried to the day before removal) with a test;
  checked on the real data with `--as-of 2026-12-02` into a scratch folder: 503 members on 2026-11-30, identical to the live table.
* **Review of the first real run, orchestrator part (fixed):** the step timeout killed only `uv` and left python holding the pipe (each step now runs in its
  own process group, the group is killed); a typo in `--only` ran nothing and reported ok (now an argument error); `--dry-run` with other steps ran them
  for real (now refused); a failed bars step kept yesterday's `sessions_behind` (now null); an exception inside the orchestrator left yesterday's ok status
  (now a failed status and exit 1); the universe-failure counter counted runs, not days. Not changed: the two membership tables are published one after
  the other (a crash between them heals on the next run); `MICH_ROOT` only moves the status folder (data folders have their own variables).
