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
`pending_not_applied`); AES stays a member and SN is absent. Rebuild on or after 2026-12-02 and it applies itself (the daily update does that).
Guard: if the replaced company is no longer a current member in the source (the researcher refreshed it), the change is
skipped rather than doubled. SN's CIK is left empty (not verified). The bars for SN include an older company that used the
ticker (Sanchez Energy); the API clips membership to the current SN's trading life, so it is not tagged for that.

## Symbol-map overrides (`map_overrides.csv`)
The researcher's map is trusted except where the bars prove it wrong. One case so far: spell SP0127 (CBS -> ViacomCBS -> Paramount ->
Skydance) was mapped to `PARA` for 2016-01-04..2025-08-06, but those bars are a different security (prices $0.07-11, 34% zero-volume
carry-forward days; the researcher had marked it 'same-company, not price-verified'). Found by the fresh-subagent review, confirmed on the
bars. The override drops that stretch (those days become `asof` spans) and maps 2019-12-05..2022-02-16 to `VIAC`, the real ViacomCBS series
(555 sessions, $11-100, all traded). CBS has no bars; `PARA` after 2022-02-16 is the wrong security too, so those days stay untagged.
An override that matches no map row fails the build (the source changed: re-check it). `validate` also flags any tagged symbol with over
5% zero-volume days or a median close under $3; after the override nothing trips it. Not checked: price-level identity of the other
mapped symbols beyond that heuristic, and the class A shares (VIACA/PARAA) which the source has no separate spell for.

## Verified at the build (2026-12-01, with the PARA override)
1,382,206 member-days, 1,327,893 with a bar (96.07%; the researcher's 1,329,750 included 1,857 days on the wrong PARA bars).
Members per session 502 to 507 (the owner's range was 500 to 507). 757 spans (80 `asof`).
Members per session 502 to 507 (the owner's range was 500 to 507).

## Not done
* Gap-filling bars for the 78 spells (pending an owner decision).
* Independent verification of membership dates (vendor data would do it; the owner decides on buying).
* Other indexes (Nasdaq-100, S&P 400/600): add a source, a build function that emits the same two tables with another `index_id`.

## Daily update (2026-12-01)
* `update` builds into a scratch folder inside the output folder, runs `validate` on it, and only then moves the two tables over,
  each only if its bytes changed (so the API's file-signature cache is not invalidated on quiet days). A failed validation publishes
  nothing and exits 1.
* The researcher's symbol map ends on the last day of the bars it saw. A current member's last map segment is open-ended in reality, so
  `extend_open_segments` carries it forward on the same bars symbol; a member removed by a pending change is carried to the day before
  the removal. A first version only handled current members: with the AES -> SN change applied (build date 2026-12-02) AES lost its last two
  sessions and the count read 502, which the 500-507 check accepts. Test: `test_member_removed_by_a_pending_change_keeps_its_bars_until_the_day_before`.
  Still not handled: a member that changes ticker after 2026-11-27 (needs a `map_overrides.csv` row; Wikipedia check warns).
* **Announcements are entered by hand** (`pending_changes.csv`). Looked for a free automatic source: S&P DJI only publishes press releases
  and PDFs; Wikipedia's table lists changes but with a lag of a day or two and in human-edited wikitext. It is used as a **check**
  (`drift.py`: our members on the build date vs the page's constituents table, advisory warning, fetch failure or a layout change
  is a warning too), not as a source: letting an editable web page rewrite the tag unattended was rejected.
