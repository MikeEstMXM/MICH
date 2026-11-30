from mich_api.catalog import clean_name


def test_clean_name():
    assert clean_name("Apple Inc. - Common Stock") == "Apple Inc."
    assert clean_name("Tesla, Inc.  - Common Stock") == "Tesla, Inc."
    assert clean_name("Meta Platforms, Inc. - Class A Common Stock") == "Meta Platforms, Inc. Class A"
    assert clean_name("Arm Holdings plc - American Depositary Shares") == "Arm Holdings plc - American Depositary Shares"
    assert clean_name("Purple Innovation, Inc. - Warrants") == "Purple Innovation, Inc. - Warrants"
    assert clean_name("Invesco QQQ Trust, Series 1") == "Invesco QQQ Trust, Series 1"
    assert clean_name(None) is None and clean_name("") is None
