from mich_universe import build as B, eras as E, names


def snap(d, *pairs):
    return (d, [{"symbol": s, "name": n} for s, n in pairs])


SNAPS = [
    snap("2010-01-01", ("ABC", "Alpha Corp - Common Stock"), ("OLD", "Foo Industries Inc. - Common Stock")),
    snap("2011-01-01", ("ABC", "Alpha Corp - Common Stock"), ("OLD", "Foo Industries Inc. - Common Stock")),
    snap("2012-01-01", ("NEW", "Foo Industries Inc. - Common Stock")),
    snap("2013-01-01", ("ABC", "Zeta Holdings Ltd - Ordinary Shares"), ("NEW", "Foo Industries Inc. - Common Stock")),
    snap("2014-01-01", ("ABC", "Zeta Holdings Ltd - Ordinary Shares"), ("NEW", "Foo Industries Inc. - Common Stock")),
]


def secs():
    return B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(SNAPS)))


def test_ticker_reuse_makes_two_eras():
    es = [e for e in E.build_eras(SNAPS) if e.symbol == "ABC"]
    assert [e.first_name[:5] for e in es] == ["Alpha", "Zeta "]
    assert es[0].next_snap == "2012-01-01" and es[0].last_snap == "2011-01-01"
    assert es[1].active and es[0].censored_left and not es[1].censored_left


def event(cik, name, eff, rule="17 CFR 240.12d2-2(a)(3)", cls="Common Stock", reason="merger"):
    return {"cik": cik, "issuer_name": name, "company_name": name, "former_names": [], "security_class": cls, "sec_type": names.security_type(cls),
            "form_types": ["25-NSE"], "accessions": ["a-" + cik], "filed_date": eff, "rule": rule, "effective_date": eff, "reason": reason, "sic": None, "urls": []}


def test_event_attaches_by_name_and_date_not_to_reused_ticker():
    ss = secs()
    ev = event("111", "ALPHA CORP", "2011-06-30")
    left = B.attach_events(ss, [ev], {})
    assert left == []
    alpha = next(s for s in ss if s.symbol == "ABC" and s.event)
    assert alpha.first_seen == "2010-01-01" and alpha.cik == "111"
    zeta = next(s for s in ss if s.symbol == "ABC" and not s.event)
    assert zeta.active and zeta.cik is None


def test_event_for_unseen_issuer_is_unmatched():
    assert len(B.attach_events(secs(), [event("999", "Nobody Inc", "2011-06-30")], {})) == 1


def test_rename_chain_links_old_to_new():
    ss = secs()
    B.assign_name_ciks(ss, {"222": ["Foo Industries Inc"]})
    B.link_renames(ss)
    old = next(s for s in ss if s.symbol == "OLD")
    new = next(s for s in ss if s.symbol == "NEW")
    assert old.successor == "NEW" and new.prior == ["OLD"]
    assert "symbol_change" in old.detail


def test_in_place_rename_merges_adjacent_eras():
    sn = [snap("2010-01-01", ("ABAC", "Aoxin Tianli Group, Inc. - Common Stock")), snap("2011-01-01", ("ABAC", "Renmin Tianli Group, Inc. - Common Stock"))]
    out = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    assert len(out) == 1 and out[0].names_seen[0].startswith("Aoxin") and out[0].active


def test_finalize_ids_unique_and_status():
    ss = secs()
    df = B.finalize(ss, "2014-01-01")
    assert df.security_id.is_unique
    assert set(df.status) == {"active", "delisted"}
    assert df[df.symbol == "OLD"].iloc[0].status == "delisted"
    assert df.security_id.str.match(r"^[A-Z]+:(nocik|\d+):\d{4}(#\d+)?$").all()


def test_reason_bankruptcy_from_8k_item():
    s = B.Sec(symbol="X", name="X Inc", cik="5")
    s.event = event("5", "X Inc", "2012-03-10", rule="17 CFR 240.12d2-2(b)", reason="noncompliance")
    subs = {"5": {"filings": [{"form": "8-K", "date": "2011-12-01", "items": "1.03,2.04"}, {"form": "10-K", "date": "2009-03-01", "items": ""}]}}
    B.refine_reason(s, subs)
    assert s.reason == "bankruptcy"


def test_reason_moved_otc_when_reporting_continues():
    s = B.Sec(symbol="X", name="X Inc", cik="5")
    s.event = event("5", "X Inc", "2012-03-10", rule="17 CFR 240.12d2-2(b)", reason="noncompliance")
    subs = {"5": {"filings": [{"form": "10-K", "date": "2010-03-01", "items": ""}, {"form": "10-K", "date": "2013-03-01", "items": ""}]}}
    B.refine_reason(s, subs)
    assert s.reason == "moved_otc"


def test_ftd_resolves_symbol_by_name_and_date():
    s = B.Sec(symbol=None, name="WILD OATS MARKETS INC", names_seen=["WILD OATS MARKETS INC"])
    s.event = event("909990", "WILD OATS MARKETS INC", "2007-08-31")
    idx = B.build_ftd_index({("OATS", "WILD OATS MKTS INC COM"): {"first": "2009-07-01", "last": "2009-07-01", "n": 1}})
    assert B.resolve_via_ftd([s], idx, {}) == 0  # fails data begins 2009-07, delisting was 2007: no false match
    idx = B.build_ftd_index({("WFMI", "WHOLE FOODS MKT INC COM"): {"first": "2017-06-01", "last": "2017-08-14", "n": 9}})
    w = B.Sec(symbol=None, name="Whole Foods Market Inc", names_seen=["Whole Foods Market Inc"])
    w.event = event("865436", "Whole Foods Market Inc", "2017-08-28")
    assert B.resolve_via_ftd([w], idx, {}) == 1 and w.symbol == "WFMI"


def test_in_place_rename_with_unrelated_names_merges_via_cik():
    sn = [snap("2010-01-01", ("FB", "Facebook, Inc. - Class A Common Stock")), snap("2011-01-01", ("FB", "Meta Platforms, Inc. - Class A Common Stock")),
          snap("2012-01-01", ("META", "Meta Platforms, Inc. - Class A Common Stock"))]
    ss = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    assert len([s for s in ss if s.symbol == "FB"]) == 2          # names share nothing: not merged by name
    B.assign_name_ciks(ss, {"1326801": ["Meta Platforms, Inc.", "Facebook, Inc."]})
    ss = B.merge_adjacent_same_cik(ss)
    fb = [s for s in ss if s.symbol == "FB"]
    assert len(fb) == 1 and fb[0].names_seen[0].startswith("Facebook") and fb[0].last_seen == "2011-01-01"
    B.link_renames(ss)
    assert fb[0].successor == "META"


def test_multi_class_form25_attaches_to_each_class():
    sn = [snap("2020-01-01", ("XYZ", "XYZ Acquisition Corp - Class A Common Stock"), ("XYZW", "XYZ Acquisition Corp - Warrant"), ("XYZU", "XYZ Acquisition Corp - Unit")),
          snap("2021-01-01", ("QQQ", "Other Inc - Common Stock"))]
    ss = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    ev = event("77", "XYZ Acquisition Corp", "2020-06-01", cls="Class A Common Stock & Warrants")
    ev["sec_types"] = names.security_types(ev["security_class"])
    left = B.attach_events(ss, [ev], {})
    assert left == []
    hit = {s.symbol for s in ss if s.event}
    assert hit == {"XYZ", "XYZW"}   # the unit is not named in this Form 25


def test_status_deletion_attaches_to_ended_era_even_when_deletion_is_late():
    sn = [snap("2024-01-01", ("OPGN", "OpGen, Inc. - Common Stock")), snap("2024-06-01", ("OPGN", "OpGen, Inc. - Common Stock")), snap("2024-11-01", ("QQQ", "Other Inc - Common Stock"))]
    ss = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    rows = [{"effective": "2025-08-18", "symbol": "OPGN", "name": "OpGen, Inc. Common Stock", "event": "Issue Deletions"}]
    B.attach_status_deletions(ss, rows)
    assert len([s for s in ss if s.symbol == "OPGN"]) == 1       # no phantom status-only row
    assert next(s for s in ss if s.symbol == "OPGN").status_delete == "2025-08-18"
    left = B.attach_events(ss, [event("1293818", "OPGEN INC", "2025-08-18", rule="17 CFR 240.12d2-2(b)", reason="noncompliance")], {})
    assert left == [] and next(s for s in ss if s.symbol == "OPGN").event is not None


def test_symbol_continuing_after_old_registrant_delisting_is_flagged():
    sn = [snap("2010-01-01", ("ENDP", "Endo Pharmaceuticals Holdings Inc. - Common Stock")), snap("2011-01-01", ("QQQ", "x Inc - Common Stock")),
          snap("2012-01-01", ("ENDP", "Endo International plc - Ordinary Shares")), snap("2015-01-01", ("ENDP", "Endo International plc - Ordinary Shares"))]
    ss = B.secs_from_eras(E.build_eras(sn))
    B.attach_events(ss, [event("100", "Endo Pharmaceuticals Holdings Inc.", "2013-02-28")], {})
    B.flag_symbol_continues(ss)
    old = next(s for s in ss if s.event)
    assert "symbol_continued_after_delisting" in old.detail and old.successor == "ENDP"


def test_ftd_guards_trusts_active_tickers_and_twins():
    idx = B.build_ftd_index({("ZZZ", "ACME WIDGETS INC COM"): {"first": "2012-01-01", "last": "2012-06-01", "n": 5}})
    # 1) symbol listed today -> skip
    active = B.Sec(symbol="ZZZ", name="Acme Widgets Inc - Common Stock", names_seen=["Acme Widgets Inc - Common Stock"], active=True)
    u = B.Sec(symbol=None, name="ACME WIDGETS INC", names_seen=["ACME WIDGETS INC"]); u.event = event("5", "ACME WIDGETS INC", "2012-07-01")
    assert B.resolve_via_ftd([u], idx, {}, existing=[active]) == 0 and u.symbol is None
    # 2) an ended twin without a Form 25 absorbs the event instead of a duplicate row
    twin = B.Sec(symbol="ZZZ", name="Acme Widgets Inc - Common Stock", names_seen=["Acme Widgets Inc - Common Stock"], last_seen="2012-05-01", first_seen="2010-01-01")
    u2 = B.Sec(symbol=None, name="ACME WIDGETS INC", names_seen=["ACME WIDGETS INC"]); u2.event = event("5", "ACME WIDGETS INC", "2012-07-01")
    assert B.resolve_via_ftd([u2], idx, {}, existing=[twin]) == 1 and twin.event is not None and u2.absorbed
    # 3) multi-fund trust -> never guessed
    t = B.Sec(symbol=None, name="Leverage Shares ETF Trust", names_seen=["Leverage Shares ETF Trust"]); t.event = event("9", "Leverage Shares ETF Trust", "2012-07-01", cls="2X Long ETF")
    assert B.resolve_via_ftd([t], idx, {}, existing=[]) == 0


def test_terminal_flag_excludes_renames_and_transfers():
    ss = secs()
    B.assign_name_ciks(ss, {"222": ["Foo Industries Inc"]})
    B.link_renames(ss)
    df = B.finalize(ss, "2014-01-01")
    assert not df[df.symbol == "OLD"].iloc[0].terminal_delisting     # renamed, not ended
    assert df[df.symbol == "ABC"].terminal_delisting.sum() == 1       # the first ABC (Alpha Corp) really ended


def test_issuer_form25_and_exchange_25nse_fold_into_one_event():
    from mich_universe import form25_events as fe
    base = {"cik": "7", "issuer_name": "MEETME", "company_name": "MEETME", "former_names": [], "exchange": "nasdaq", "filer_cik": None, "is_paper": False,
            "sic": None, "url": "u", "fetched_at": "t"}
    a = {**base, "accession": "a1", "form_type": "25", "filed_date": "2020-09-04", "security_class": None, "rule_provision": None}
    b = {**base, "accession": "a2", "form_type": "25-NSE", "filed_date": "2020-09-04", "security_class": "Common Stock", "rule_provision": "17 CFR 240.12d2-2(a)(3)", "filer_cik": "1354457"}
    ev = fe.build_events([a, b])
    assert len(ev) == 1 and ev[0]["rule"].endswith("(a)(3)") and ev[0]["reason"] == "merger" and ev[0]["effective_date"] == "2020-09-04"


def test_rename_before_events_keeps_late_form25_off_the_old_row():
    sn = [snap("2010-01-01", ("HANS", "Hansen Natural Corporation - Common Stock")), snap("2012-01-01", ("MNST", "Monster Beverage Corp - Common Stock")),
          snap("2015-01-01", ("MNST", "Monster Beverage Corp - Common Stock"))]
    ss = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    B.assign_name_ciks(ss, {"865752": ["Hansen Natural Corp", "Monster Beverage Corp"]})
    B.link_renames(ss)
    ev = event("865752", "Monster Beverage Corp", "2015-06-12")
    B.attach_events(ss, [ev], {})
    assert next(s for s in ss if s.symbol == "HANS").event is None and next(s for s in ss if s.symbol == "HANS").successor == "MNST"


def test_unmatched_form25_for_cik_that_keeps_trading_is_a_continuation():
    sn = [snap("2012-01-01", ("MNST", "Monster Beverage Corp - Common Stock")), snap("2015-01-01", ("MNST", "Monster Beverage Corp - Common Stock"))]
    ss = B.merge_adjacent_same_symbol(B.secs_from_eras(E.build_eras(sn)))
    B.assign_name_ciks(ss, {"865752": ["Monster Beverage Corp"]})
    u = B.unresolved_from_events([event("865752", "Hansen Natural Corp", "2015-06-12")], {})
    assert B.attach_continuations(u, ss) == 1
    assert u[0].symbol == "MNST" and "symbol_continued_after_delisting" in u[0].detail
    df = B.finalize(ss + u, "2015-01-01")
    assert not df[df.symbol_basis == "same_cik_listing_continues"].iloc[0].terminal_delisting
