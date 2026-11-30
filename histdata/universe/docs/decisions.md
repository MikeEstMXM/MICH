# decisions.md — histdata/universe (what was chosen, why, dead ends, measured numbers)

Built 2026-11-30 on branch `histdata/universe`. All numbers below are from the real run (raw cache 843 MB, universe 62 MB under
`~/data/mich/nasdaq/`); regenerate with `python -m mich_universe sources|report|validate`.

## Sources measured

| Source | Rows | Date span | Gives | Misses | Ticker reuse |
|---|---|---|---|---|---|
| Nasdaq Trader `nasdaqlisted/otherlisted/nasdaqtraded.txt` (live) | 5,606 / 7,701 / 13,307 | today only | symbol, security name, market category, ETF, test flag | no dates, no CIK, no history | n/a (current) |
| Same files via **Wayback CDX** (distinct-content captures) | 209 snapshots (108 / 76 / 25), 529,653 Nasdaq rows, 14,653 distinct Nasdaq symbols | 2008-01-05 → today; per year 3,1,1,7,2,3,3,10,10,14,32,20,19,5,6,1,6,9,17 (2008…2026) | who was listed on each capture date | gaps: **no Nasdaq-listed capture between 2009-02-19 and 2011-01-01 (681 d; the 2010-09 capture is otherlisted only)**, ~240-280 d several times; nothing before 2008 | same symbol, different name over time = new era |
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

## Result (universe.parquet, 16,657 rows)

- Status: 5,606 active, 11,051 delisted, 0 unknown. **Only 9,149 of the delisted rows are terminal** (`terminal_delisting=True`); the other 1,902 are symbol changes
  (1,763 + 301 merged-in-place), exchange transfers (100) or "symbol continues after the old registrant's Form 25" (15) — the symbol did not stop trading. Use `terminal_delisting` for "ended".
- By type, delisted: common 7,058, ADR 282, ETF 356, warrant 1,471, unit 993, preferred 269, note 207, right 261, test symbols 98, when-issued 56.
  Active: common 3,351, ADR 189, ETF 1,183, warrant 356, preferred 105, unit 251, right 103, other small.
- Delisted rows: **9,982 have a symbol, 8,432 a delist_date, 6,468 a reason other than unknown, 8,179 a Form 25.** Common+ADR only (7,340): 6,510 symbol, 5,551 date, 5,089 reason, 5,507 Form 25.
  Terminal common+ADR (5,850): 5,020 symbol, 5,438 date, 4,978 reason.
- Reasons (all delisted): merger 3,659, voluntary 1,033, noncompliance 735, moved_otc 572, bankruptcy 469, unknown 4,583.
- Source overlap (securities): Form25+symbol-directory 5,324 · symbol-directory only 3,899 · EDGAR-tickers+screener+symbol-directory 4,272 (all active) · Form25+status+symbol-directory 1,713 ·
  Form25 only (no symbol found) 1,069 · Form25+FTD (symbol from fails data) 48 · status+symbol-directory 222 · others < 40. Rows with a symbol-directory source: 15,505.
  Source rows kept: 1,146,715 (symbol-directory 1,100,766; status 18,384; submissions 8,596; screener 7,372; Form 25 7,069; EDGAR tickers 4,353; symbol changes 175); 547,195 linked to a security_id.
- Form 25 events per year (dated, authoritative; 2006 is Aug-Dec): 2006 153 · 2007 400 · 2008 329 · 2009 326 · 2010 298 · 2011 281 · 2012 289 · 2013 232 · 2014 214 · 2015 230 · 2016 291 · 2017 272 ·
  2018 262 · 2019 296 · 2020 285 · 2021 412 · 2022 444 · 2023 588 · 2024 439 · 2025 512 · 2026 (to Nov) 420 (6,969 after folding issuer 25 + exchange 25-NSE duplicates).
  Common/ADR Form 25 rows with a symbol: 0 of 457 for 2006-2007 (no snapshot, no FTD); 4,677 of 5,050 (93%) from 2008 on (per-year table: `reports/delistings_by_year.csv`; it counts security rows, so multi-class filings count once per class).
- Check against Quotelinks (Nasdaq, 224 names delisted Oct 2021–Oct 2026): **224/224 found as delisted, 224 have a Form 25, 222 within 20 days of their stated date.** Caveat: partly circular (their date is also a Form 25 date; the match is by symbol OR CIK) — it tests recall of Form 25 events, not that every symbol was attached to the right company.

Spot checks (details in `python -m mich_universe spotcheck`):
- **WFM** (Whole Foods): `WFM:865436:2011`, delisted 2017-08-28, merger (rule 12d2-2(a)(3)), prior symbol WFMI. ✔
- **SHLD** (Sears Holdings): `SHLD:1310067:2008`, delist_date 2018-11-25 (= Form 25 filed 2018-11-15 + 10 d; trading was suspended earlier, mid-Oct 2018 — from memory, not verified in this data), **bankruptcy** from 8-K Item 1.03. ✔ Also the ticker-reuse example: `SHLD:1547580:2020` is a VictoryShares ETF. ✔
- **OTC move**: **LK** (Luckin Coffee ADS): 25-NSE rule (b), delisted 2020-07-11 (filing + 10 d), reason `moved_otc` (it kept filing 20-F/6-K afterwards). ✔
- **Rename** FB → META: row `FB:1326801:2012` (Facebook → Meta Platforms, merged by CIK) has `successor_symbol=META`, `delist_detail=symbol_change`; `META:1326801:2022` has `prior_symbols=['FB']`. ✔ (Rename date itself is not recorded: between last/first snapshot.)
- **Merger** XLNX: delisted 2022-02-14, merger. ✔
- Where it goes wrong: see Known problems.

## Choices, with reasons

- **Era model on Wayback snapshots, Form 25 as the dated authority, joined by name + date.** No free source gives ticker+CIK+delist date together. Form 25 (SEC) has CIK/date/class but no ticker; the symbol directory has ticker but no CIK/date.
- **delist_date = Form 25 effective date** wherever a Form 25 exists (filing date for Rule 12d2-2(a) removals, +10 days for (b)/(c) and for issuer-filed forms whose ticked box could not be read), the same basis for every year. Nasdaq's own "Issue Deletions" date (2024+) is kept in `status_deletion_date`, and used for `delist_date` only when there is no Form 25 (253 rows). The review found the status date is a median 10 days after the Form 25 filing for (a) removals, so mixing them would have shifted 2024+ mergers by 10 days. The last trade is earlier than either date for exchange-initiated delistings: treat `delist_date` as an upper bound.
- **Reason from the ticked rule + 8-Ks**, not guessed: (b) noncompliance; (c) voluntary; (a)(3) merger; (a)(1)/(2)/(4) unknown; Item 1.03 within 550 d before (120 d for a merger rule) → bankruptcy; (b) + still filing 10-K/10-Q/20-F/6-K ≥180 d after → moved_otc. Coarse: treat noncompliance as "exchange-initiated, cause unknown".
- **All Nasdaq security types kept** (warrants, units, rights, ETFs, preferred, notes, test symbols, when-issued) with `security_type`; the bars step can filter. Dropping them would lose information about why a symbol vanished.
- **Multi-class Form 25s** ("Class A Common Stock & Warrants") attach to each class's row separately (SPACs otherwise lost their common stock).
- **Name matching**: company part only (before " - "), corporate suffixes and class words dropped, Roman numerals / number words / word order kept (an independent review found SPAC "II" joined to "I" and "First Security" to "Security First" otherwise), spacing variants ("PC TEL"/"PCTEL") equal; strict similarity is stored as `name_match_strict` and lowers confidence to 0.7 if < 0.85.
- **Fails-to-deliver fallback is guarded** (reviewed): never for trust/fund Form 25s (one filing names many funds), never a symbol listed today, an ended same-company row without a Form 25 absorbs the event instead of a duplicate row. 51 rows still get their symbol from it; treat `symbol_basis=sec_ftd_name_date` as lower confidence.
- **Pandas/pyarrow/requests only**, no DB: Parquet is the contract.

## Dead ends / things that did not work

- Form 25 index for 2001-2005: only 1,760 paper stubs, no exchange named. Nasdaq was not a registered exchange until 2006-07-31, so there are no electronic Nasdaq Form 25s before then.
- `submissions.tickers` is the current ticker list; useless for delisted names (3,806/10,716 non-empty).
- Nasdaq symbol-change API: only ~6 months. Nasdaq Trader "symbol change history" page: URL 404s. Daily List: paid.
- Status-updates page caps 50 rows per page; the first pass silently lost rows on 16 busy days until pagination (`&page=N`) was added.
- Quarterly form index lists each 25-NSE twice (issuer row + exchange row); and form types starting "25" also include Reg A (253G2) forms. Filter exact types.
- Fails-to-deliver files before 2009-07 are no longer served; ticker resolution for 2006-07 → 2007-12 delistings is therefore impossible with these sources.

## Known problems (stated plainly)

1. **Nothing before 2006-07 for Nasdaq delistings, and no symbols for Aug 2006 – Dec 2007 delistings (517 security rows from 553 Form 25 events, 457 of them common/ADR: no snapshot, no fails data).** Their rows exist with `symbol` null and `symbol_hint`.
2. **1,069 rows have no symbol (all Form-25-only; 517 are the 2006-2007 block above, 552 are later: names matched no snapshot / FTD entry).** Banks/thrifts regulated by FDIC/OCC file no Form 25 at SEC; they appear only if a snapshot saw them (and then without CIK/date/reason).
3. **Snapshot gaps**: delist dates for rows without Form 25 or status update are windows, not dates (`last_seen_date` / `first_absent_date`), up to 573 days wide in 2009-2010; one 2010 snapshot only. 2,619 delisted rows have no `delist_date`.
4. **list_date is a late bound** (first snapshot seen): 12,138 rows `first_snapshot_seen`, 3,061 `on_or_before_first_snapshot` (already listed in the oldest capture, 2008-01-05), 306 `ipo_year_start` (screener IPO year), 1,152 no list_date (Form-25-only rows).
5. **26 rows have a delist_date > 730 days after last_seen** (legitimate late Form 25s, reorganisations, or a rename the CIK data could not show: HANS/Monster, ENDP, COGO, KONG…). **Names are the only join** between Form 25 and the symbol directory. Overlapping same-symbol pairs (11) and the odd mismatch exist (e.g. AGNCP preferred Series A/B, COGO/ENDP where the old registrant's Form 25 is attached to the pre-rename row; ENDP/COGO flagged `symbol_continued_after_delisting` where detected).
6. Renames are only found when the old row has no Form 25, the CIK is known (EDGAR registrants only) and gap ≤ 400 days or adjacent snapshots. Date of the rename is not known.
7. `delist_reason` is unknown for 4,583 delisted rows (renames, exchange transfers without a Form 25, ETFs, rights, expirations, banks). The enum has no `transfer`/`symbol_change`; the information is in `delist_detail` and `terminal_delisting`. A transfer that did get a Form 25 keeps that filing's reason (merger/voluntary…).
8. Confidence is a heuristic, not a probability.

## Plan risks (for Boss)

- The plan assumes delistings can be reconstructed back to the Form 25 era; **before 2006-07-31 no free source exists for Nasdaq** (Daily List is paid). A pre-2006 completeness test needs a paid source or a different approach.
- `security_id` embeds `first_seen_year`, which changes whenever an older source is added (and equals 2008 for everything already listed in the first capture). Join bars on (symbol, date range); if ids must be stable, freeze an id mapping file at first build.
- `delist_reason` enum lacks `transfer` (Nasdaq → NYSE etc.) and `symbol_change`.
- Alpaca symbol format for class shares (`BRK.B` vs Nasdaq `BRK-B`/`BF.B`) is not normalised here; `symbol` is exactly as the source printed it.
- Row counts include ETFs/warrants/units/rights/test symbols; the completeness denominators in the report must filter by `security_type`.
