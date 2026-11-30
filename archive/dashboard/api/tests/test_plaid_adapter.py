from datetime import date

from app.adapters.plaid_adapter import map_investments
from app.models import InstrumentType, TransactionType


SECURITIES = [
    {
        "security_id": "sec_aapl",
        "ticker_symbol": "AAPL",
        "name": "Apple Inc.",
        "type": "equity",
        "iso_currency_code": "USD",
        "isin": "US0378331005",
    },
    {
        "security_id": "sec_fund",
        "ticker_symbol": None,
        "name": "Fidelity 500 Index Fund",
        "type": "mutual fund",
        "iso_currency_code": "USD",
    },
]

HOLDINGS = [
    {"security_id": "sec_aapl", "quantity": 10, "institution_value": 1900.0, "iso_currency_code": "USD"},
    {"security_id": "sec_fund", "quantity": 5.5, "institution_value": 1000.0, "iso_currency_code": "USD"},
]


def test_map_holdings_to_normalized():
    result = map_investments(
        holdings=HOLDINGS, securities=SECURITIES, as_of=date(2026, 6, 1)
    )
    assert len(result.holdings) == 2
    aapl = result.holdings[0]
    assert aapl.instrument.symbol == "AAPL"
    assert aapl.instrument.isin == "US0378331005"
    assert aapl.instrument.instrument_type == InstrumentType.stock
    assert aapl.market_value == 1900.0
    assert aapl.original_currency == "USD"
    fund = result.holdings[1]
    assert fund.instrument.instrument_type == InstrumentType.fund


def test_unknown_security_is_warned_not_fatal():
    result = map_investments(
        holdings=[{"security_id": "missing", "quantity": 1, "institution_value": 1}],
        securities=SECURITIES,
    )
    assert result.holdings == []
    assert any("unknown security" in w for w in result.warnings)


def test_transaction_type_mapping():
    txns = [
        {"security_id": "sec_aapl", "type": "buy", "amount": 1900, "quantity": 10, "date": "2026-05-01"},
        {"type": "cash", "subtype": "dividend", "amount": 12.5, "date": "2026-05-15"},
        {"type": "cash", "subtype": "deposit", "amount": 500, "date": "2026-05-20"},
        {"type": "cash", "subtype": "withdrawal", "amount": -200, "date": "2026-05-25"},
        {"type": "fee", "amount": -5, "date": "2026-05-30"},
    ]
    result = map_investments(holdings=[], securities=SECURITIES, transactions=txns)
    types = [t.type for t in result.transactions]
    assert types == [
        TransactionType.buy,
        TransactionType.dividend,
        TransactionType.contribution,
        TransactionType.withdrawal,
        TransactionType.fee,
    ]
    assert result.transactions[0].date == date(2026, 5, 1)
