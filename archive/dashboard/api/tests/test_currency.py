import pytest

from app.services.currency import MissingRateError, convert


def test_identity_conversion():
    assert convert(100, "USD", "USD", {}) == 100


def test_direct_rate():
    rates = {("GBP", "USD"): 1.25}
    assert convert(100, "GBP", "USD", rates) == 125.0


def test_inverse_rate():
    rates = {("GBP", "USD"): 1.25}
    assert convert(125, "USD", "GBP", rates) == 100.0


def test_triangulation_via_pivot():
    # EUR->USD and GBP->USD known; convert EUR->GBP via USD pivot.
    rates = {("EUR", "USD"): 1.10, ("GBP", "USD"): 1.25}
    # 100 EUR -> 110 USD -> /1.25 = 88 GBP
    assert convert(100, "EUR", "GBP", rates) == pytest.approx(88.0)


def test_missing_rate_raises():
    with pytest.raises(MissingRateError):
        convert(100, "JPY", "GBP", {("EUR", "USD"): 1.1})
