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


def test_security_types_multi_class():
    assert set(names.security_types("Class A Common Stock & Warrants")) == {"common", "warrant"}
    assert set(names.security_types("Common Stock, Warrant")) == {"common", "warrant"}
    assert names.security_types("Unit") == ["unit"]
    assert names.security_types("Warrants to purchase Class A Common Stock") == ["warrant"]
    assert names.security_types("Common Stock, par value $0.01 per share") == ["common"]


def test_security_type_uses_class_suffix_and_earliest_keyword():
    assert names.security_type("Foo Acquisition Corp - Units, each consisting of one share and one warrant") == "unit"
    assert names.security_type("Foo Acquisition Corp - Class A Common Stock") == "common"
    assert names.security_type("Unit Corp - Common Stock") == "common"  # company name contains "unit"


def test_strict_similarity_keeps_group_words():
    assert names.strict_similarity("Internet Capital Group", "Internet Brands") < 0.5
    assert names.similarity("Internet Capital Group", "Internet Inc") == 1.0  # the loose score alone over-matches


def test_edgar_state_tags_and_parentheticals_ignored():
    assert names.strict_key("JDS UNIPHASE CORP /CA/") == names.strict_key("JDS Uniphase Corporation - Common Stock")
    assert names.core_tokens("Bay National Corporation (Maryland) - Common Stock") == ["bay", "national"]


def test_depositary_shares_of_preferred_are_preferred():
    t = "Depositary Shares representing 1/1000th Series B Preferred Stock"
    assert names.security_types(t) == ["preferred"]
    assert names.security_type("AGNC Investment Corp. - Depositary Shares, each representing a 1/1,000th Interest in a Share of 6.875% Series D Fixed-to-Floating Cumulative Redeemable Preferred Stock") == "preferred"


def test_adr_is_not_preferred():
    assert names.security_type("Luckin Coffee Inc. - American Depositary Shares, each representing 8 Class A Ordinary Shares") == "adr"
    assert names.security_types("American Depositary Shares") == ["adr"]


def test_spac_numerals_and_word_order_matter():
    assert names.similarity("CF Finance Acquisition Corp. II - Class A Common Stock", "CF Finance Acquisition Corp.") < 0.85
    assert names.strict_similarity("ScION Tech Growth I", "ScION Tech Growth II") < 0.85
    assert names.similarity("First Security Group", "Security First Technologies Corp") < 0.85
    assert names.similarity("BANK OF THE OZARKS INC/AR", "Bank of the Ozarks - Common Stock") == 1.0   # state tag without trailing slash


def test_spacing_variants_match():
    assert names.similarity("PC TEL INC", "PCTEL, Inc. - Common Stock") >= 0.9
    assert names.compact_key("PC TEL INC") == names.compact_key("PCTEL, Inc. - Common Stock")


def test_depository_spelling_is_adr():
    assert names.security_type("Kaspi.kz JSC - American Depository Shares") == "adr"
