# histdata/futures: the sentiment data job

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
