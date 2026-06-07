from datetime import date

from app.adapters.csv_adapter import CsvAdapter, CsvMapping
from app.models import InstrumentType


def _mapping(**kwargs) -> CsvMapping:
    base = dict(
        name_col="Fund Name",
        quantity_col="Units",
        market_value_col="Value",
        currency="GBP",
    )
    base.update(kwargs)
    return CsvMapping(**base)


def test_csv_maps_scottish_widows_style_rows():
    csv_content = (
        "Fund Name,Units,Value,Date\n"
        "SW UK Equity Fund,1234.5678,\"£12,345.67\",01/04/2026\n"
        "SW Global Bond Fund,500.00,\"£8,000.00\",01/04/2026\n"
    )
    mapping = _mapping(date_col="Date", date_format="%d/%m/%Y")
    result = CsvAdapter(content=csv_content, mapping=mapping).fetch()

    assert len(result.holdings) == 2
    h = result.holdings[0]
    assert h.instrument.name == "SW UK Equity Fund"
    assert h.quantity == 1234.5678
    assert h.market_value == 12345.67
    assert h.original_currency == "GBP"
    assert h.as_of == date(2026, 4, 1)
    assert h.instrument.instrument_type == InstrumentType.fund


def test_csv_is_forgiving_with_headers_and_messy_numbers():
    # Headers in a different case / spacing; parentheses-negative; currency symbols.
    csv_content = (
        " fund name , units , value \n"
        "Cash Reserve, 1 ,\" ($1,000.00) \"\n"
    )
    result = CsvAdapter(
        content=csv_content, mapping=_mapping(as_of=date(2026, 1, 1))
    ).fetch()
    assert len(result.holdings) == 1
    assert result.holdings[0].market_value == -1000.0


def test_csv_skips_unparseable_rows_with_warning():
    csv_content = (
        "Fund Name,Units,Value\n"
        ",,,\n"  # empty
        "Good Fund,10,100\n"
    )
    result = CsvAdapter(
        content=csv_content, mapping=_mapping(as_of=date(2026, 1, 1))
    ).fetch()
    assert len(result.holdings) == 1
    assert any("skipped" in w for w in result.warnings)


def test_csv_per_row_currency_override_and_isin():
    csv_content = (
        "Fund Name,Units,Value,CCY,ISIN,Type\n"
        "US Tech ETF,5,1000,USD,US0000000001,ETF\n"
    )
    mapping = _mapping(
        currency_col="CCY",
        isin_col="ISIN",
        instrument_type_col="Type",
        as_of=date(2026, 1, 1),
    )
    result = CsvAdapter(content=csv_content, mapping=mapping).fetch()
    h = result.holdings[0]
    assert h.original_currency == "USD"
    assert h.instrument.isin == "US0000000001"
    assert h.instrument.instrument_type == InstrumentType.etf
