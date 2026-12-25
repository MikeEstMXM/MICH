# histdata/futures: the sentiment data job and the contract-price jobs

Daily futures bars (MarketParquet free window; key in `~/sysop/secrets/marketparquet.env`, read inside the process only, never printed) + CFTC weekly positions -> `~/data/mich/futures/sentiment.json`, served by the private `/options/sentiment` page
(`api/mich_api/CLAUDE.md` "Sentiment", `web/components/sentiment/CLAUDE.md`). Commands, steps, outputs and the `sentiment.json` shape: `README.md`; the vendor roll step, spike bars and the identity of the 130 symbols: `docs/decisions.md`.
Merged to main (with the page) and **scheduled**: the systemd user timer `mich-futures.timer` runs `~/sysop/scripts/mich-futures-run.sh` at **06:30 UTC** daily from the main checkout (owned by @system-manager); `mich-futures-watch` alerts on `failed`, a `last_date` more than 4 days behind, or a status file older than 36 h.
Status: `~/data/mich/status/futures_update.json`. Tests: `just check histdata`.

- The API container holds no vendor key and never calls the vendor; it only reads `sentiment.json`. The job renames a new file into place, so the API mounts the **folder** (`api/mich_api/CLAUDE.md`).
- **All vendor symbols flow through; `definitions.py` is the one place** for names, ETF labels, main-market links and CFTC codes. An unknown symbol shows its code as its name.
- The vendor re-bases only about 30 trailing days at a roll, so older bars keep a false step. `bars.py` stores raw values plus a factor `g` per date and compares raw with raw: never compare fresh bars with our adjusted values (it undoes the re-base the next night).
  Vendor garbage exists (spike bars): they are dropped in the build; a spike in the newest bar cannot be caught.
- The vendor's file URLs are presigned and must NOT receive the key: `_NoRedirect` refuses redirects (urllib would forward `Authorization`). Free plan = the last 365 days, one call to `manifest/futures_daily`.
- CFTC: match on the contract market code; current-name codes only have reports since 2022; datasets `gpe5-46if` (TFF) and `72hh-3qpy` (disaggregated); Socrata may answer an error object with HTTP 200; report dates are not always weekly.
- Write order matters: serialise `sentiment.json` in memory before writing anything; `sentiment.json` is written last; read the status file after taking the lock; refuse partial newest days, not only few symbols overall.
- No warnings, flags or caveat text may reach the page: the API trims the job's `flags` and other fields on purpose, and the page shows its own words.

## Yahoo history (`mich_futures/yahoo/`, branch feat/futures-prices; `README.md` "Yahoo history", `docs/decisions.md`)

Front-month series and every listed contract Yahoo still has, saved once to `~/data/mich/futures/yahoo/` (`python -m mich_futures.yahoo`, resumable, ~95 min first run). Unofficial endpoint: sequential, 1.2 s apart, honest `mich-futures/0.1` User-Agent (urllib's default gets 429), stop after 3 rate limits. The mapping to our markets is proven by price (`markets.json`), never by name; ESG is a mismatch.
Partial (09:30 snapshot) bars are kept with a flag and never used for prices. A reviewer subagent must never call Yahoo.

## The contract-price job (`mich_futures/prices/`; nightly command: `python -m mich_futures.nightly` = the v1 job above, then this one)

FinzData (free key in `~/sysop/secrets/finzdata.env`, read in-process, only in the `X-API-Key` header) -> `~/data/mich/futures/finzdata/` (store) and `prices/` (`board.json` + `<version>/<SYM>.json` for the API). Commands, outputs and definitions: `README.md` "Nightly contract prices"; why: `docs/decisions.md` "FinzData and the nightly price job".

- **Terms: personal use only.** The prices are the vendor's data; they stay behind the login. Never a public page or API.
- **Call budget.** The free key really allows about 5 calls an hour once its first ~115 are spent (`docs/decisions.md` "Limits"), whatever `x-ratelimit-remaining` says. A night wants 130 (1.6 s apart). Never loop on 429, never probe by hand during a block (it is in `futures_prices.json` as `finz_blocked_until_utc`), test with `--markets ES,CL --no-backup` and spend tokens on purpose. A reviewer subagent must never call the vendor.
- Free window = 30 days: **the store is written before the build**, so a failing build cannot lose a night's bars. The newest two sessions are `preliminary` (the newest also has open interest 0) and are replaced; a `final` bar is only corrected by a different `final`.
- Join sources on (market, expiry month), never on the vendor's code. Change is against the same contract's previous close only. Most active = highest volume on a contract's own last bar. `expiry` is the contract month (energy contracts stop the month before).
- `board.json` is written last; `<version>/` folders are content hashes (the board names the one to read); `prices/audit.json` (sources per market, conflicts) is not for the API. No flags or warning words in the served documents; the positioning block is cut to the fields the API serves.
- Yahoo is only a backup here (`yahoo/run.py` for markets FinzData failed on) and may never make the job fail.
