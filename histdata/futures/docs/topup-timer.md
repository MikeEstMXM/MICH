# Proposal for @system-manager: the hourly top-up timer

Why: the free FinzData key earns about 5 calls an hour once its burst is spent (`decisions.md`, "The free-key allowance"). The 06:30 main run
(`mich-futures.timer`) takes Yahoo's group first and then what FinzData has available, and stops at the first 429; this second timer spends each following hour's five: FinzData's own markets first, then the markets that missed the session, then the Yahoo group in rotation (re-checks).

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
* A run makes at most 5 FinzData calls (about 10 s) plus a rebuild of the board (about 12 s on the real data: the groups are worked out twice); while blocked it makes none and finishes in under a second; with every market current it still spends the hour's calls on the Yahoo group's rotation, once a day per market. It makes no Yahoo request.
* Exit code 1 only when the vendor answers with errors (a failed run); a 429, a block, "all current" and "main run still going" are all exit 0.
* Watcher: `futures_prices.json` carries `markets_current`, `markets_not_current[]` and `not_current_finz_only[]` (markets only FinzData has). Suggested alert: `not_current_finz_only` not empty at 06:25 two days running. `finished_utc` only moves when a run asked or published something, so keep the 36 h rule.

## The main run after the source split (card 26)

The main run now includes about 20 minutes of Yahoo requests (651 live contracts at 1.5 to 1.7 s each, measured; plus discovery and the front series), so:

* the wrapper's `timeout` (`mich-futures-run.sh`, 25 min) must go to **55 min**, and `mich-futures.service`'s `TimeoutStartSec=30min` to **60 min** (the job's own budgets add up to 47 min at worst: Yahoo refresh 22, front series 15, FinzData 10; normally about 22). **Until then the main run shapes itself to end inside 24 minutes** (`MAIN_DEADLINE_S`: Yahoo's refresh gets what is left minus 6 minutes, about 18 of its 22, the front series and FinzData's calls the rest; whatever the refresh did not reach, the stalest contracts, it does first the next night). After the timers are raised, set `Environment=MICH_FUTURES_MAIN_DEADLINE_S=3000` in `mich-futures.service` (50 min) to give the refresh its full 22 minutes;
* a top-up that fires while the main run is going exits 0 ("another futures price run is going"): nothing is lost, the hour's allowance is the one the main run spends at the end of its run;
* nothing else changes: same commands, same status files. `futures_prices.json` gains `groups`, `yahoo_daily`, `yahoo_waiting`; the watch's `not_current_finz_only` now means "not current and only FinzData can supply it".
