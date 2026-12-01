# histdata/universe — Nasdaq listed + delisted symbol universe

Step 1 of the MICH histdata project (plan: `~/boss/projects/mich-nasdaq-data/plan.md`). Builds one table of Nasdaq
securities, current **and** delisted, from free public sources, with provenance on every row. Later steps feed it to
Alpaca daily-bar pulls and a completeness report. It does **not** need any API key.

## What it produces

Data never lives in git. Default location `~/data/mich/nasdaq/` (override with `MICH_DATA_DIR`).

| Path | What |
|---|---|
| `universe/universe.parquet` | one row per security (see columns below) |
| `universe/universe_source_rows.parquet` | one row per raw source row (≈1.1M), linked to `security_id` where it could be joined |
| `raw_api/<source>/<xx>/<key>.json.gz` | every HTTP response, cached as `{url, fetched_at, status, body}`. Re-runs are free; delete a file to refetch |
| `reports/` | generated report (`report` command) |

`universe.parquet` columns — the plan's schema first, then extras:

`security_id, symbol, name, cik, exchange, status {active|delisted|unknown}, list_date, delist_date,
delist_reason {merger|bankruptcy|moved_otc|voluntary|noncompliance|unknown}, successor_symbol, prior_symbols[], sources[], confidence`

Extras: `terminal_delisting` (False for symbol changes, exchange transfers and "symbol continues" rows: use this for "ended"), `security_type` (common/adr/etf/warrant/unit/right/preferred/note/test/when_issued), `list_date_basis`, `delist_date_basis`, `status_deletion_date`, `name_match_strict`,
`delist_detail` (e.g. `symbol_change`, `transferred_to_NYSE`), `delist_reason_source`, `first_seen_date`, `last_seen_date`,
`first_absent_date`, `form25_filed_date`, `form25_effective_date`, `form25_rule`, `form25_class`, `form25_accessions[]`,
`cik_basis`, `ipo_year`, `symbol_hint`, `symbol_basis`, `all_names[]`.

## Run it

```bash
cd histdata/universe
uv sync
uv run python -m mich_universe refresh          # DAILY: today's public files + new Form 25s, then rebuild (~2.5 min, no Wayback); see refresh.py
uv run python -m mich_universe fetch-wayback    # ~210 Wayback snapshots of the symbol directory (slow: 1.2 s/request)
uv run python -m mich_universe fetch-current    # today's files, nasdaq.com screener, status updates 2024+
uv run python -m mich_universe fetch-form25     # EDGAR form index 2001+ and ~9k Form 25 filings (8 req/s)
uv run python -m mich_universe fetch-extra      # submissions API for every CIK + SEC fails-to-deliver files
uv run python -m mich_universe build            # merge -> universe.parquet (+ source rows), ~1 min
uv run python -m mich_universe report           # numbers for the completeness write-up (+ spot checks + Quotelinks check)
uv run python -m mich_universe sources          # per-source measurements (rows, spans, coverage)
uv run python -m mich_universe validate         # recall vs Quotelinks $1B+ delisting list (needs raw_api/validation/quotelinks_delisted_companies.csv, CC BY 4.0)
uv run pytest                                   # unit tests (no network)
```

Network etiquette: SEC calls use the User-Agent `harmlab-mich research gossip-bot.system920@passfwd.com` and are throttled
to 8 req/s (limit is 10). Wayback is throttled to ~1 req/s. Nothing needs a login, key or paid plan.

## Sources (what each one gives — measured numbers are in `docs/decisions.md`)

1. **Nasdaq Trader symbol directory** (`nasdaqlisted.txt`, `otherlisted.txt`, `nasdaqtraded.txt`): symbol + security name,
   *current only*. Historical state comes from **Wayback Machine** captures of the same URLs (distinct-content snapshots
   via the CDX API, 2008-01 → today, uneven: dense since 2015, only ~8 captures across 2009-2014).
2. **Nasdaq "Security Status Updates"** (`nasdaqtrader.com/Trader.aspx?id=nasdaq-security-status-updates`, date range query):
   Nasdaq's own daily list of additions / **deletions** / suspensions / name+symbol changes, with exact effective dates.
   Only goes back to 2024-01-01. Page text says Nasdaq events data is provided without restriction.
3. **nasdaq.com screener + symbol-change API**: current symbols with IPO year; symbol changes for the last ~6 months only.
4. **SEC EDGAR**: `company_tickers_exchange.json` (current ticker → CIK), submissions API (former names, 8-K item codes,
   later filings), quarterly form index → **Form 25 / 25-NSE** filings (delisting notices; filer The Nasdaq Stock Market LLC).
5. **SEC fails-to-deliver files** (2009-07 →): symbol + CUSIP + abbreviated name. Used only as a fallback to find the symbol
   of a Form-25 issuer that no symbol-directory snapshot saw. Public domain.

Not used (stated in the report): Nasdaq Daily List (paid subscription), Alpaca and Massive (no keys yet; follow-up card).

## Merge rules (the part to read before trusting a row)

**Era.** From the snapshots, one *era* = one symbol listed continuously by one issuer. Walk each symbol's sightings in date
order; the era continues while the security name stays similar (`names.similarity >= 0.6` on distinctive tokens, ignoring
"Inc/Corp/Common Stock/Class A…"). A clearly different name starts a new era.

**Ticker reuse.** Two eras on the same symbol with different issuers are two rows. `security_id` =
`<SYMBOL>:<CIK or nocik>:<first_seen_year>`, so reuse never collapses. `first_seen_year` is the year of `list_date`
(first snapshot where seen, or IPO year when the first snapshot is the oldest one we have); for Form-25-only rows without a
symbol it is the delisting year. Warning: `first_seen_year` changes if an older source is added later. A duplicate id gets `#2`.
Alpaca is queried by symbol + date range, so the join key for bars is `(symbol, list_date..delist_date)`, not `security_id`.

**Era end.** A symbol missing from a (complete) snapshot between two sightings ends the era: re-listings become new rows.

**In-place rename.** Same symbol in consecutive snapshots with a changed but overlapping name (`similarity >= 0.3`, e.g.
Aoxin Tianli → Renmin Tianli, ticker ABAC) is merged into one row; if names share nothing (Facebook → Meta Platforms) rows are merged
once both have the same CIK (from the SEC `formerNames`).

**Rename chain (symbol change).** An ended row *without* a Form 25 is linked to a later row of the same issuer under another
symbol when: same CIK (or, if the old row has no CIK, near-identical name), same security type, the new row starts after the
old one ended, gap ≤ 400 days. Result: old row `successor_symbol = new`, new row `prior_symbols` includes old, old row
`delist_detail = symbol_change`. Issuer CIK for renamed tickers comes from the SEC `formerNames` of the current issuer
(Facebook, Inc. → CIK of Meta), so renames that change the name are still caught.
Rows with a Form 25 are never chained: a delisting is a delisting.

**Share classes.** Separate symbols → separate rows with the same CIK (GOOG/GOOGL). Warrants, units, rights, preferred and
ETFs are kept as rows with `security_type` set; filter on it. A Form 25 names one class ("Class A Common Stock",
"Warrants"); it is attached only to a row of compatible security type, with a "Class X" tie-break.

**Exchange transfers.** An ended Nasdaq row whose symbol appears in `otherlisted.txt` within 400 days afterwards under a similar name
gets `delist_detail = transferred_to_<exchange>` and `successor_symbol = same symbol`. The plan's `delist_reason` enum has no
"transfer" value: the reason stays whatever the Form 25 says (or `unknown` if there is none). `terminal_delisting` is False for these.

**Form 25 → security.** Each Nasdaq Form 25 / 25-NSE (amendments, and an issuer 25 + the exchange's 25-NSE for the same event, folded
into one) is one *event* (CIK, classes, date, rule). A filing naming several classes ("Class A Common Stock & Warrants") attaches to the
best row of each class. Matching: the symbol-directory row (era) whose name matches any of the issuer's names (current, at-filing, former
names from the submissions API, or the fund name for ETF trusts; similarity ≥ 0.85, order-sensitive), whose last sighting is ≤ 20 days
after and ≤ 1500 days before the event date, of compatible security type. CIKs are assigned to rows first (company_tickers for active
symbols; unique name match against the former-name lists otherwise) and in-place renames merged, so a late Form 25 lands on the merged
security. Events that match nothing become extra rows; their symbol is looked up in the fails-to-deliver files (issuer name + date window;
never for trust/fund filings, never a symbol listed today; an ended same-company row without a Form 25 absorbs the event), else `symbol`
stays null (`UNRESOLVED:<cik>:<year>`) with `symbol_hint` = tickers the SEC currently lists for that CIK. An issuer-filed Form 25 that names
no exchange is kept only if it joins to a Nasdaq listing. A Form 25 for an old registrant while the same symbol keeps trading under a
successor (inversions, holding-company reorganisations) is flagged `symbol_continued_after_delisting`.

**Dates.**
- `delist_date`: the Form 25 legal effective date when a Form 25 exists — filing date for Rule 12d2-2(a) removals (mergers,
  redemptions), filing date + 10 days for (b)/(c) (Rule 12d2-2(d)(1)) and for issuer-filed forms whose ticked box could not be
  read — else Nasdaq's status-update deletion date (2024+, also kept separately in `status_deletion_date`). An upper bound on the
  last trade: exchange-initiated delistings stop trading earlier (suspension first).
- Rows with no Form 25 and no status update have `delist_date` null but `last_seen_date` / `first_absent_date` bound it.
- `list_date`: first snapshot where seen (a *late* bound: true listing could be up to one snapshot gap earlier), or IPO year start
  when the first snapshot is the oldest one (2008-01-05) and the screener gives an earlier IPO year; `list_date_basis` says which.

**Reason** (`delist_reason`, coarse; `delist_reason_source` says why):
- Form 25 rule 12d2-2(a)(3) (securities converted by operation of law / cash-out) → `merger`; (a)(1)/(a)(2) (redeemed/matured) → `unknown`
- 12d2-2(c) (issuer-initiated) → `voluntary`; 12d2-2(b) (exchange-initiated) → `noncompliance`
- an 8-K with Item 1.03 within 550 days before / 30 after the effective date (120 days before for a merger rule) → `bankruptcy` (overrides)
- `noncompliance` and the company still files 10-K/10-Q ≥ 180 days after the delisting → `moved_otc`
- no Form 25 → `unknown`. Treat `moved_otc` as "probably", `noncompliance` also covers some bankruptcies we could not see.

**Confidence** is a heuristic 0–1, not a probability: 0.9 active+CIK, 0.85 Form 25 joined to a symbol-directory era (+0.1 with an exact
status-update date), 0.5 ended with no delisting evidence, 0.3 delisting with no symbol.

## Known limits

- **No Nasdaq Form 25 before 2006-07-31.** Nasdaq only became a registered exchange then; before that its delistings are
  not on EDGAR as Form 25 (2001-2005 "25" filings on EDGAR are empty paper placeholders). Pre-mid-2006 delistings are only
  visible if a snapshot (earliest 2008-01) saw the symbol — i.e. essentially not at all.
- Delistings between 2006-07 and 2008-01 have a Form 25 but no snapshot → symbol resolution relies on fails-to-deliver (starts 2009-07),
  so most of these have **no symbol**.
- Snapshots are sparse in 2009–2014; short-lived listings between snapshots exist only via Form 25 (+ FTD for the symbol).
- Names are the only join between Form 25 (no ticker) and the symbol directory (no CIK); abbreviations and heavy renames can fail.
- `nasdaqlisted.txt` contains ETFs, warrants, units, rights, test symbols; they are kept, flagged with `security_type`.
- Same-symbol rows with overlapping dates (11 pairs) exist where an old registrant's Form 25 and its successor's listing overlap.
- `status = delisted` includes symbol changes and transfers: filter with `terminal_delisting`.
- Symbols are exactly as the sources print them (no `BRK.B` / `BRK-B` normalisation).
