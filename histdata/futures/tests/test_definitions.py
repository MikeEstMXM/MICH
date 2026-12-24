"""The market table: complete for the vendor's 2026-12-22 file, consistent, and unknown symbols still flow through."""
from mich_futures import definitions as d

# every symbol in the vendor's daily futures files of 2025-12-24 .. 2026-12-22 (130; JB stopped trading 2026-02-06)
VENDOR_SYMBOLS = "A6 AD ALI B B6 BFX BR BTC BZ C CB CC CL CNH CSC CT DC DX E1 E6 E7 EBM ER ES ESG EW FBON FBTP FBTS FCE FDAX FDIV FDXM FDXS FESX FEU3 FGBL FGBM FGBS FGBX FMWO FOAT FSMX FTDX FTI FTUK FVSA FXXP G GC GF GSCI HE HG HH HO HRC J1 J7 JB KC KE KRW LBS LE M2K MAX MBT MCL MES MET MFC MFS MGC MME MNQ MP MURA N6 NG NIY NKD NOK NQ OJ PA PJY PL PRK PSI QG RB RM RP RS RTY RY SB SEK SI SIL SIR SO3 SR1 SR3 T6 TN TTF UB US VX VXM XAE XAF XAI XC YM ZC ZF ZL ZM ZN ZO ZQ ZR ZRPA ZS ZT ZTWA ZW".split()
STILL_UNIDENTIFIED: set[str] = set()      # BFX, FDIV and JB were named from FinzData's market list (card 20)
# smaller or duplicate listings named in the plan (Boss, 2026-12-24) plus NIY, which we link to NKD
PLAN_VARIANTS = "MES MNQ M2K FDXM FDXS MFC MAX VXM E7 J7 MBT MCL QG HH MGC SIL XC FEU3 BZ".split()


def test_vendor_file_is_covered():
    known = set(d.MARKETS)
    assert set(VENDOR_SYMBOLS) - known == STILL_UNIDENTIFIED
    assert known - set(VENDOR_SYMBOLS) == set()                      # no typo'd symbol that never appears


def test_headline_markets_are_the_plans_fifteen_with_vendor_symbols():
    assert d.HEADLINE_SYMBOLS == ("ES", "NQ", "YM", "RTY", "ZN", "US", "GC", "SI", "CL", "NG", "HG", "DX", "E6", "BTC", "VX")
    assert [g for _, g in d.HEADLINE].count("Stocks") == 4
    assert d.market_for("US")["name"] == "30-year Treasury bond" and d.market_for("E6")["name"] == "Euro"
    assert all(d.market_for(s)["identified"] and d.market_for(s)["main"] is None for s in d.HEADLINE_SYMBOLS)


def test_plan_variants_link_to_a_main_market_that_exists():
    for s in PLAN_VARIANTS + ["NIY"]:
        m = d.MARKETS[s]
        assert m.main in d.MARKETS and m.main not in PLAN_VARIANTS, s
        assert m.relation in {"mini", "micro", "duplicate", "alt-quote"}, s
    assert d.MARKETS["MES"].main == "ES" and d.MARKETS["QG"].main == "NG" and d.MARKETS["BZ"].main == "B"


def test_main_and_relation_go_together_and_no_chains():
    for s, m in d.MARKETS.items():
        assert (m.main is None) == (m.relation is None), s
        if m.main:
            assert d.MARKETS[m.main].main is None, s                  # a variant points at a main, not at another variant


def test_groups_basis_and_participants_are_valid():
    for s, m in d.MARKETS.items():
        assert m.group in {"Stocks", "Bonds", "Commodities", "Others"}, s
        assert m.basis in {"verified", "web", "convention"}, s
        if m.cftc:
            assert m.cftc[0] in d.PARTICIPANTS, s


def test_cftc_codes_are_not_shared_by_two_markets():
    seen = {}
    for s, m in d.MARKETS.items():
        if m.cftc:
            key = (m.cftc[0][0], m.cftc[1])
            assert key not in seen, (s, seen.get(key))
            seen[key] = s


def test_headline_cftc_rules_follow_the_plan():
    by = {s: d.MARKETS[s].cftc for s in d.HEADLINE_SYMBOLS}
    for s in ("ES", "NQ", "YM", "RTY", "ZN", "US", "DX", "E6", "BTC"):
        assert by[s][0] == d.AM, s                                    # Asset Manager, financial futures dataset
    assert by["VX"][0] == d.LEV                                       # Leveraged Funds for VIX
    for s in ("GC", "SI", "CL", "NG", "HG"):
        assert by[s][0] == d.MM, s                                    # Managed Money, disaggregated
    assert d.TFF == "gpe5-46if" and d.DISAGG == "72hh-3qpy"
    assert by["ES"][1] == "13874A" and by["GC"][1] == "088691" and by["VX"][1] == "1170E1"


def test_unknown_symbol_flows_through_under_its_code():
    m = d.market_for("ZZNEW")
    assert m["name"] == "ZZNEW" and m["identified"] is False and m["cftc"] is None and m["main"] is None
    assert m["group"] == "Others" and m["subgroup"] == "Unidentified"


def test_cftc_codes_listing():
    codes = d.cftc_codes()
    assert "13874A" in codes[d.AM] and "088691" in codes[d.MM] and codes[d.LEV] == ["1170E1"]
