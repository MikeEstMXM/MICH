"""Generic, forgiving CSV importer.

Reusable for any manual account (Scottish Widows at launch). The caller supplies a
`CsvMapping` describing which columns hold which fields, the currency, and the date
format. Unparseable rows are skipped with a warning rather than failing the import
(graceful degradation).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date

from dateutil import parser as date_parser

from app.adapters.base import (
    IngestResult,
    NormalizedHolding,
    NormalizedInstrument,
)
from app.models import InstrumentType


@dataclass
class CsvMapping:
    """Describes how a CSV's columns map to normalized holding fields.

    Column names are matched case-insensitively and trimmed.
    """

    name_col: str
    quantity_col: str
    market_value_col: str
    currency: str  # default currency for the file (per-row column may override)
    symbol_col: str | None = None
    isin_col: str | None = None
    instrument_type_col: str | None = None
    currency_col: str | None = None
    date_col: str | None = None
    date_format: str | None = None  # strptime format; falls back to dateutil
    default_instrument_type: InstrumentType = InstrumentType.fund
    # Optional explicit as-of date used when the file has no per-row date column.
    as_of: date | None = None


def _norm_headers(fieldnames: list[str] | None) -> dict[str, str]:
    """Map lower/trimmed header -> original header for forgiving lookups."""
    return {(h or "").strip().lower(): h for h in (fieldnames or [])}


def _get(row: dict[str, str], headers: dict[str, str], col: str | None) -> str | None:
    if not col:
        return None
    original = headers.get(col.strip().lower())
    if original is None:
        return None
    val = row.get(original)
    return val.strip() if isinstance(val, str) else val


def _parse_number(raw: str | None) -> float | None:
    """Forgiving numeric parse: strips currency symbols, thousands separators,
    and parentheses-as-negative."""
    if raw is None or raw == "":
        return None
    s = raw.strip()
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    for ch in ("$", "£", "€", ",", " "):
        s = s.replace(ch, "")
    if s in ("", "-", "--"):
        return None
    try:
        value = float(s)
    except ValueError:
        return None
    return -value if negative else value


def _parse_date(raw: str | None, fmt: str | None, fallback: date | None) -> date | None:
    if not raw:
        return fallback
    if fmt:
        try:
            from datetime import datetime

            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            pass
    try:
        return date_parser.parse(raw.strip(), dayfirst=True).date()
    except (ValueError, OverflowError):
        return fallback


def _parse_instrument_type(raw: str | None, default: InstrumentType) -> InstrumentType:
    if not raw:
        return default
    key = raw.strip().lower()
    aliases = {
        "stock": InstrumentType.stock,
        "equity": InstrumentType.stock,
        "share": InstrumentType.stock,
        "fund": InstrumentType.fund,
        "oeic": InstrumentType.fund,
        "mutual fund": InstrumentType.fund,
        "unit trust": InstrumentType.fund,
        "etf": InstrumentType.etf,
        "bond": InstrumentType.bond,
        "gilt": InstrumentType.bond,
        "cash": InstrumentType.cash,
    }
    return aliases.get(key, default)


@dataclass
class CsvAdapter:
    """SourceAdapter implementation for CSV files."""

    content: str
    mapping: CsvMapping
    source_name: str = "csv"
    _warnings: list[str] = field(default_factory=list)

    def fetch(self) -> IngestResult:
        result = IngestResult()
        reader = csv.DictReader(io.StringIO(self.content))
        headers = _norm_headers(reader.fieldnames)

        for required in ("name_col", "quantity_col", "market_value_col"):
            col = getattr(self.mapping, required)
            if col.strip().lower() not in headers:
                result.warnings.append(f"Required column '{col}' not found in CSV header")

        for i, row in enumerate(reader, start=2):  # row 1 is the header
            name = _get(row, headers, self.mapping.name_col)
            qty = _parse_number(_get(row, headers, self.mapping.quantity_col))
            mv = _parse_number(_get(row, headers, self.mapping.market_value_col))

            if not name or qty is None or mv is None:
                result.warnings.append(f"Row {i}: skipped (missing name/quantity/value)")
                continue

            currency = (
                _get(row, headers, self.mapping.currency_col)
                or self.mapping.currency
            ).upper()
            as_of = _parse_date(
                _get(row, headers, self.mapping.date_col),
                self.mapping.date_format,
                self.mapping.as_of,
            )
            if as_of is None:
                result.warnings.append(f"Row {i}: skipped (no resolvable date)")
                continue

            instrument = NormalizedInstrument(
                name=name,
                currency=currency,
                symbol=_get(row, headers, self.mapping.symbol_col),
                isin=_get(row, headers, self.mapping.isin_col),
                instrument_type=_parse_instrument_type(
                    _get(row, headers, self.mapping.instrument_type_col),
                    self.mapping.default_instrument_type,
                ),
            )
            result.holdings.append(
                NormalizedHolding(
                    instrument=instrument,
                    quantity=qty,
                    market_value=mv,
                    original_currency=currency,
                    as_of=as_of,
                )
            )

        return result
