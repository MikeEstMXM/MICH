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
