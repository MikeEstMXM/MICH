# histdata/sp500: decisions

## Two tables, spans and daily
Spans (about 750 rows) are the source of truth and reach beyond the bars window (the last days before a bars refresh,
companies with no bars). The daily table is the literal "tag on every company-day": only (symbol, date) pairs that exist
in `adjustment=raw`, so a join to bars never needs a null check. Counting members on a date uses spans (all 502-507),
counting tagged bars uses daily (fewer in the early years because 8% of 2016 member-days have no bar).
Rejected: a boolean column on the bars files (bars are the master, rewritten by the pull; a flag would go stale and mixing
a membership source into the bars folder breaks "raw is master"); one row per member-day including days without bars
(hides the gap and cannot be joined safely).

## Window and effective dates
Member on session `d` when `added_date <= d < removed_date`; `to_date` stores the last member day (removal minus one
calendar day). A removal date is the first day the company is out, so a company leaving on Monday has a span ending on the
Sunday. A stretch of member days that contains no session (weekend, holiday, before 2016-01-04, after the last bar) is
absorbed into the neighbouring row instead of making a row of its own, so spans stay contiguous.

## Join through the symbol map
The researcher's `membership_bars_symbol_map` says which bars symbol carries each spell on which dates. Spans copy it
and nothing else decides the symbol for a `bars` row. Reasons: FB/META are one stitched series but KORS has no bars and
CPRI holds its history; IR before 2020-03-03 is another company; YHOO/AABA are separate. Days the map does not cover get an
`asof` row (membership is a fact even when we hold no bars) using `ticker_at_start` before the first mapped day and
`ticker_at_end` otherwise. Checked at the first build: none of the 78 `asof` rows has a raw bar for its symbol in its date
range, so they cannot tag another company's bars. The daily table never uses `asof` rows.

## Pending change (SN replaces AES, effective 2026-12-02)
Kept as data (`pending_changes.csv`), not as a code edit: the build applies every change whose `effective_date` is on or
before the build date. The first build ran on 2026-12-01, so it only reports the change (BUILD.json
`pending_not_applied`); AES stays a member and SN is absent. Rebuild on or after 2026-12-02 and it applies itself.
Guard: if the replaced company is no longer a current member in the source (the researcher refreshed it), the change is
skipped rather than doubled. SN's CIK is left empty (not verified). The bars for SN include an older company that used the
ticker (Sanchez Energy); the API clips membership to the current SN's trading life, so it is not tagged for that.

## Verified at the first build
1,382,206 member-days, 1,329,750 with a bar (96.20%): the researcher's numbers, reproduced exactly, by year as well.
Members per session 502 to 507 (the owner's range was 500 to 507).

## Not done
* Gap-filling bars for the 78 spells (pending an owner decision).
* Independent verification of membership dates (vendor data would do it; the owner decides on buying).
* Other indexes (Nasdaq-100, S&P 400/600): add a source, a build function that emits the same two tables with another `index_id`.
