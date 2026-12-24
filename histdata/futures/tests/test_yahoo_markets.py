"""The mapping table: every entry is well formed and agrees with the vendor's definitions."""
from mich_futures.definitions import MARKETS
from mich_futures.yahoo import markets as m

SUFFIXES = {"CME", "CBT", "NYM", "CMX", "NYB"}


def test_every_mapped_market_is_one_of_ours_with_a_known_suffix():
    for ours, y in m.YAHOO.items():
        assert ours in MARKETS, ours
        assert y.suffix in SUFFIXES and y.root and y.scale == 1.0


def test_yahoo_roots_are_unique():
    roots = [y.root for y in m.YAHOO.values()]
    assert len(roots) == len(set(roots))


def test_known_differences_between_their_codes_and_ours():
    assert m.YAHOO["E6"].root == "6E" and m.YAHOO["US"].root == "ZB" and m.YAHOO["LBS"].root == "LBR" and m.YAHOO["EW"].root == "EMD"
    assert m.YAHOO["DX"].front is False


def test_mapped_and_missing_markets_do_not_overlap_and_cover_every_market_we_define():
    assert not set(m.YAHOO) & set(m.NOT_ON_YAHOO)
    unaccounted = set(MARKETS) - set(m.YAHOO) - set(m.NOT_ON_YAHOO)
    assert not unaccounted, sorted(unaccounted)
