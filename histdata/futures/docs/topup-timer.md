# Proposal for @system-manager: the hourly top-up timer

Why: the free FinzData key earns about 5 calls an hour once its burst is spent (`decisions.md`, "The free-key allowance"). The 06:30 main run
(`mich-futures.timer`, unchanged) takes what is available and stops at the first 429; this second timer spends each following hour's five.

Command (the wrapper script is yours; the Python part is exactly this, from the main checkout):

```
cd /home/mharm/code/MikeEstMXM/MICH/histdata/futures && uv run --frozen python -m mich_futures.nightly --topup
```

(`python -m mich_futures.prices --topup` is the same step; `nightly --topup` skips the MarketParquet step.) It needs the same `finzdata.env` as the main run, takes the same lock (`futures_prices.lock`: if the
main run is still going it exits 0 and says so) and reads the block from `~/data/mich/status/futures_prices.json`.

Suggested unit pair (names are yours to choose):

```
# mich-futures-topup.timer
[Timer]
OnCalendar=*-*-* *:35:00
Persistent=false
AccuracySec=1min

# mich-futures-topup.service
[Service]
Type=oneshot
ExecStart=<your wrapper> --topup        # the python command above
TimeoutStartSec=300
```

* Every hour at :35, 24 times a day. The 06:35 run comes right after the main run, finds its block and makes no call; there is no need to skip it. A range such as `07..05` is not valid in `OnCalendar`.
* `Persistent=false`: a top-up missed while the machine was off is worth nothing (the allowance of that hour is gone).
* A run makes at most 5 FinzData calls (about 10 s) plus a rebuild of the board (a few seconds); with every market current, or while blocked, it makes none and finishes in under a second.
* Exit code 1 only when the vendor answers with errors (a failed run); a 429, a block, "all current" and "main run still going" are all exit 0.
* Watcher: `futures_prices.json` carries `markets_current`, `markets_not_current[]` and `not_current_finz_only[]` (markets only FinzData has). Suggested alert: `not_current_finz_only` not empty at 06:25 two days running. `finished_utc` only moves when a run asked or published something, so keep the 36 h rule.
