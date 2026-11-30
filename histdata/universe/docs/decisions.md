# decisions.md — histdata/universe (what was chosen, why, dead ends, measured numbers)

Built 2026-11-30 on branch `histdata/universe`. All numbers below are from the real run (raw cache 843 MB, universe 62 MB under
`~/data/mich/nasdaq/`); regenerate with `python -m mich_universe sources|report|validate`.

## Sources measured

| Source | Rows | Date span | Gives | Misses | Ticker reuse |
|---|---|---|---|---|---|
| Nasdaq Trader `nasdaqlisted/otherlisted/nasdaqtraded.txt` (live) | 5,606 / 7,701 / 13,307 | today only | symbol, security name, market category, ETF, test flag | no dates, no CIK, no history | n/a (current) |
| Same files via **Wayback CDX** (distinct-content captures) | 209 snapshots (108 / 76 / 25), 529,653 Nasdaq rows, 14,653 distinct Nasdaq symbols | 2008-01-05 → today; per year 3,1,1,7,2,3,3,10,10,14,32,20,19,5,6,1,6,9,17 (2008…2026) | who was listed on each capture date | gaps: 573 d (2009-02 → 2010-09), ~280 d several times; nothing before 2008 | same symbol, different name over time = new era |
| **Nasdaq Security Status Updates** (nasdaqtrader.com, date-range query, 50 rows/page, paginated) | 18,384 rows, 1,991 "Issue Deletions" | 2024-01-02 → today (nothing earlier exists) | symbol, name, event (additions, deletions, suspensions, name/symbol changes, FSI), exact effective date | no CIK; only ~2 years | each row is symbol+date |
| nasdaq.com screener API | 7,372 | today | symbol, name, IPO year, sector | no delisted | n/a |
| nasdaq.com symbol-change API | 175 | 2026-06-01 → today only | old/new symbol, date | rolling ~6-month window | gives rename pairs |
| **SEC company_tickers_exchange.json** | 10,400 (4,353 Nasdaq) | today | ticker → CIK, exchange | current only (no delisted) | one ticker per CIK |
| **SEC submissions API** | 10,716 CIK records (3,806 with a non-empty `tickers`, 3,991 with `formerNames`) | all history per CIK | former names + dates, 8-K item codes, later filings | `tickers` is current-only and mostly empty for delisted issuers | n/a |
| **SEC form index → Form 25 / 25-NSE** | 38,575 index rows 2001-2026 (exchange and issuer each appear, ≈ half distinct); Nasdaq: 5,948 25-NSE filings + 1,114 issuer-filed 25s naming Nasdaq → 6,973 events | **Nasdaq from 2006-07-31** | issuer CIK + name, class of security, rule provision (reason), filing date | **no ticker**; no Nasdaq Form 25 before Nasdaq registered as an exchange; 2001-2005 "25" rows on EDGAR are paper placeholders (1,760 rows) naming no exchange | one filing per class, CIK-keyed, so reuse is not an issue — but there is no symbol to reuse |
| **SEC fails-to-deliver files** | 409 files, 77,544 (symbol, description) pairs, 60,266 symbols | 2009-07 → 2026-11 (older archive no longer on sec.gov) | symbol + CUSIP + abbreviated name per settlement date | only names with ≥10k shares failing; all exchanges | none: (symbol, description) pairs |

Other free lists found (not merged): **Quotelinks `us-delisted-companies`** (CC BY 4.0; $1B+ delistings Oct 2021 – Oct 2026; 473 rows, 224 Nasdaq) — used as an
**independent validation set** (below). `YLiu95/delisted-equity-data` (~515 US rows, curated; licence not checked), `financebroski` death registry (licence not stated),
`royelee/delist-detection` (code that rebuilds the same SEC data), two Apify actors that resell Form 25 lists (pay-per-result: excluded). **Nasdaq Daily List** (has everything since 1999)
is a paid monthly subscription: excluded. Alpaca and Massive: not touched (no keys).

## Result (universe.parquet, 17,030 rows)

- Status: 5,606 active, 11,424 delisted, 0 unknown. By type, delisted: common 7,179, ADR 30, ETF 356, warrant 1,521, unit 1,012, preferred 611, note 284, right 278,
  test symbols 98, when-issued 55. Active: common 3,351, ETF 1,183, warrant 356, preferred 279, unit 251, other small.
- Delisted rows: **10,298 have a symbol, 8,384 a delist_date, 6,376 a reason other than unknown, 8,052 a Form 25.** Common+ADR only (7,209): 6,563 symbol, 5,386 date, 4,929 reason, 5,337 Form 25.
- Reasons (all delisted): merger 3,614, voluntary 1,013, noncompliance 729, moved_otc 565, bankruptcy 455, unknown 5,048.
- Source overlap (securities): Form25+symbol-directory 4,912 · symbol-directory only 4,320 · EDGAR-tickers+screener+symbol-directory 4,228 (all active) ·
  Form25+status+symbol-directory 1,635 · Form25 only (no symbol found) 1,126 · Form25+FTD (symbol from fails data) 355 · status+symbol-directory 311 · others < 100.
  Source rows kept: 1,146,715 (symbol-directory 1,100,766; status 18,384; submissions 8,596; screener 7,372; Form 25 7,069; EDGAR tickers 4,353; symbol changes 175); 547,192 linked to a security_id.
- Form 25 events per year (dated, authoritative; 2006 is Aug-Dec): 2006 153 · 2007 400 · 2008 329 · 2009 326 · 2010 298 · 2011 281 · 2012 289 · 2013 232 · 2014 214 · 2015 230 · 2016 291 · 2017 272 ·
  2018 262 · 2019 296 · 2020 285 · 2021 412 · 2022 444 · 2023 588 · 2024 439 · 2025 512 · 2026 (to Nov) 420.
  Common/ADR Form 25 rows with a symbol: 0 of 454 for 2006-2007 (no snapshot, no FTD); 4,691 of 4,883 (96%) from 2008 on (per-year table: `reports/delistings_by_year.csv`).
- Independent check against Quotelinks (Nasdaq, 224 names delisted Oct 2021–Oct 2026): **224/224 found as delisted, 224 have a Form 25, 222 within 20 days of their stated date.**

Spot checks (details in `python -m mich_universe spotcheck`):
- **WFM** (Whole Foods): `WFM:865436:2011`, delisted 2017-08-28, merger (rule 12d2-2(a)(3)), prior symbol WFMI. ✔
- **SHLD** (Sears Holdings): `SHLD:1310067:2008`, delist_date 2018-11-25 (= Form 25 filed 2018-11-15 + 10 d; trading was suspended earlier, mid-Oct 2018 — from memory, not verified in this data), **bankruptcy** from 8-K Item 1.03. ✔ Also the ticker-reuse example: `SHLD:1547580:2020` is a VictoryShares ETF. ✔
- **OTC move**: **LK** (Luckin Coffee ADS): 25-NSE rule (b), delisted 2020-07-11 (filing + 10 d), reason `moved_otc` (it kept filing 20-F/6-K afterwards). ✔
- **Rename** FB → META: row `FB:1326801:2012` (Facebook → Meta Platforms, merged by CIK) has `successor_symbol=META`, `delist_detail=symbol_change`; `META:1326801:2022` has `prior_symbols=['FB']`. ✔ (Rename date itself is not recorded: between last/first snapshot.)
- **Merger** XLNX: delisted 2022-02-14, merger. ✔
- Where it goes wrong: see Known problems.

## Choices, with reasons

- **Era model on Wayback snapshots, Form 25 as the dated authority, joined by name + date.** No free source gives ticker+CIK+delist date together. Form 25 (SEC) has CIK/date/class but no ticker; the symbol directory has ticker but no CIK/date.
- **Form 25 effective date**: filing date for Rule 12d2-2(a) removals (merger/redemption), +10 days for (b)/(c). Status-update "Issue Deletions" overrides when present (2024+). Last trade is earlier than this for exchange-initiated delistings.
- **Reason from the ticked rule + 8-Ks**, not guessed: (b) noncompliance; (c) voluntary; (a)(3) merger; Item 1.03 within 550 d before → bankruptcy; (b) + still filing 10-K/10-Q/20-F/6-K ≥180 d after → moved_otc. Coarse: treat noncompliance as "exchange-initiated, cause unknown".
- **All Nasdaq security types kept** (warrants, units, rights, ETFs, preferred, notes, test symbols, when-issued) with `security_type`; the bars step can filter. Dropping them would lose information about why a symbol vanished.
- **Multi-class Form 25s** ("Class A Common Stock & Warrants") attach to each class's row separately (SPACs otherwise lost their common stock).
- **Test/dev**: names.py tokens drop corporate suffixes ("Group", "Holdings"…) for recall; strict similarity (keeps them) is stored as `name_match_strict` and lowers confidence to 0.7 if < 0.85.
- **Pandas/pyarrow/requests only**, no DB: Parquet is the contract.

## Dead ends / things that did not work

- Form 25 index for 2001-2005: only 1,760 paper stubs, no exchange named. Nasdaq was not a registered exchange until 2006-07-31, so there are no electronic Nasdaq Form 25s before then.
- `submissions.tickers` is the current ticker list; useless for delisted names (3,806/10,716 non-empty).
- Nasdaq symbol-change API: only ~6 months. Nasdaq Trader "symbol change history" page: URL 404s. Daily List: paid.
- Status-updates page caps 50 rows per page; the first pass silently lost rows on 16 busy days until pagination (`&page=N`) was added.
- Quarterly form index lists each 25-NSE twice (issuer row + exchange row); and form types starting "25" also include Reg A (253G2) forms. Filter exact types.
- Fails-to-deliver files before 2009-07 are no longer served; ticker resolution for 2006-07 → 2007-12 delistings is therefore impossible with these sources.

## Known problems (stated plainly)

1. **Nothing before 2006-07 for Nasdaq delistings, and no symbols for Aug 2006 – Dec 2007 delistings (518 security rows from 553 Form 25 events, 454 of them common/ADR: no snapshot, no fails data).** Their rows exist with `symbol` null and `symbol_hint`.
2. **1,126 rows have no symbol (all Form-25-only; 518 are the 2006-2007 block above, 608 are later: names matched no snapshot / FTD entry).** Banks/thrifts regulated by FDIC/OCC file no Form 25 at SEC; they appear only if a snapshot saw them (and then without CIK/date/reason).
3. **Snapshot gaps**: delist dates for rows without Form 25 or status update are windows, not dates (`last_seen_date` / `first_absent_date`), up to 573 days wide in 2009-2010; one 2010 snapshot only. 3,040 delisted rows have no `delist_date`.
4. **list_date is a late bound** (first snapshot seen): 12,137 rows `first_snapshot_seen`, 3,064 `on_or_before_first_snapshot` (already listed in the oldest capture, 2008-01-05), 303 `ipo_year_start` (screener IPO year), 1,526 no list_date (Form-25-only rows).
5. **Names are the only join** between Form 25 and the symbol directory. Overlapping same-symbol pairs (11) and the odd mismatch exist (e.g. AGNCP preferred Series A/B, COGO/ENDP where the old registrant's Form 25 is attached to the pre-rename row; ENDP/COGO flagged `symbol_continued_after_delisting` where detected).
6. Renames are only found when the old row has no Form 25, the CIK is known (EDGAR registrants only) and gap ≤ 400 days or adjacent snapshots. Date of the rename is not known.
7. `delist_reason` is null/unknown for 5,048 delisted rows (renames, exchange transfers, ETFs, rights, expirations, banks). The enum has no `transfer`/`symbol_change`; the information is in `delist_detail`.
8. Confidence is a heuristic, not a probability.

## Plan risks (for Boss)

- The plan assumes delistings can be reconstructed back to the Form 25 era; **before 2006-07-31 no free source exists for Nasdaq** (Daily List is paid). A pre-2006 completeness test needs a paid source or a different approach.
- `security_id` embeds `first_seen_year`, which changes whenever an older source is added (and equals 2008 for everything already listed in the first capture). Join bars on (symbol, date range); if ids must be stable, freeze an id mapping file at first build.
- `delist_reason` enum lacks `transfer` (Nasdaq → NYSE etc.) and `symbol_change`.
- Alpaca symbol format for class shares (`BRK.B` vs Nasdaq `BRK-B`/`BF.B`) is not normalised here; `symbol` is exactly as the source printed it.
- Row counts include ETFs/warrants/units/rights/test symbols; the completeness denominators in the report must filter by `security_type`.
