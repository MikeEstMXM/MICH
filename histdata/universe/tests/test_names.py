from mich_universe import names


def test_identical_core():
    assert names.similarity("ACTUATE CORP", "Actuate Corporation Common Stock") == 1.0


def test_class_words_ignored():
    assert names.similarity("Whole Foods Market Inc", "Whole Foods Market, Inc. Common Stock") == 1.0


def test_different_companies_low():
    assert names.similarity("Apple Inc", "Microsoft Corp") == 0.0
    assert names.similarity("Alpha Pro Tech Ltd", "Alpha Bank AE") < 0.6


def test_leading_match_scores_mid():
    s = names.similarity("ACTUATE", "ACTUATE SOFTWARE CORP")
    assert 0.5 < s < 1.0


def test_security_type():
    assert names.security_type("Foo Inc Warrants expiring 2020") == "warrant"
    assert names.security_type("Foo Inc Units") == "unit"
    assert names.security_type("Foo Inc Common Stock") == "common"
    assert names.security_type("Foo ADS each representing two ordinary shares") == "adr"
