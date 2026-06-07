"""Plaid Investments adapter for Fidelity (US).

The network call and the mapping are separated: `map_investments` is a pure
function over plain dicts so it can be unit-tested with fixtures, while
`PlaidAdapter.fetch` wraps the Plaid client. Develop against Sandbox first.
Access tokens are encrypted at rest elsewhere and never logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from dateutil import parser as date_parser

from app.adapters.base import (
    IngestResult,
    NormalizedHolding,
    NormalizedInstrument,
    NormalizedTransaction,
)
from app.models import InstrumentType, TransactionType

_SECURITY_TYPE_MAP = {
    "equity": InstrumentType.stock,
    "etf": InstrumentType.etf,
    "mutual fund": InstrumentType.fund,
    "fixed income": InstrumentType.bond,
    "cash": InstrumentType.cash,
}


def _instrument_type(plaid_type: str | None) -> InstrumentType:
    if not plaid_type:
        return InstrumentType.other
    return _SECURITY_TYPE_MAP.get(plaid_type.strip().lower(), InstrumentType.other)


def _transaction_type(p_type: str | None, p_subtype: str | None) -> TransactionType:
    t = (p_type or "").strip().lower()
    s = (p_subtype or "").strip().lower()
    if t == "buy":
        return TransactionType.buy
    if t == "sell":
        return TransactionType.sell
    if t == "fee":
        return TransactionType.fee
    if t == "cash":
        if "dividend" in s:
            return TransactionType.dividend
        if s in ("deposit", "contribution"):
            return TransactionType.contribution
        if s in ("withdrawal", "withdraw"):
            return TransactionType.withdrawal
    return TransactionType.other


def _security_currency(sec: dict) -> str:
    return (sec.get("iso_currency_code") or sec.get("unofficial_currency_code") or "USD").upper()


def _to_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date_parser.parse(str(value)).date()
    except (ValueError, OverflowError):
        return None


def _normalized_instrument(sec: dict) -> NormalizedInstrument:
    return NormalizedInstrument(
        name=sec.get("name") or sec.get("ticker_symbol") or "Unknown",
        currency=_security_currency(sec),
        symbol=sec.get("ticker_symbol"),
        isin=sec.get("isin"),
        instrument_type=_instrument_type(sec.get("type")),
    )


def map_investments(
    *,
    holdings: list[dict],
    securities: list[dict],
    transactions: list[dict] | None = None,
    as_of: date | None = None,
) -> IngestResult:
    """Pure mapper: Plaid Investments shapes -> normalized DTOs."""
    result = IngestResult()
    as_of = as_of or date.today()
    sec_by_id = {s["security_id"]: s for s in securities}

    for h in holdings:
        sec = sec_by_id.get(h.get("security_id"))
        if sec is None:
            result.warnings.append(f"Holding references unknown security {h.get('security_id')}")
            continue
        currency = (h.get("iso_currency_code") or _security_currency(sec)).upper()
        result.holdings.append(
            NormalizedHolding(
                instrument=_normalized_instrument(sec),
                quantity=float(h.get("quantity") or 0.0),
                market_value=float(h.get("institution_value") or 0.0),
                original_currency=currency,
                as_of=as_of,
            )
        )

    for t in transactions or []:
        sec = sec_by_id.get(t.get("security_id")) if t.get("security_id") else None
        tx_date = _to_date(t.get("date")) or as_of
        result.transactions.append(
            NormalizedTransaction(
                type=_transaction_type(t.get("type"), t.get("subtype")),
                amount=float(t.get("amount") or 0.0),
                currency=(t.get("iso_currency_code") or "USD").upper(),
                date=tx_date,
                instrument=_normalized_instrument(sec) if sec else None,
                quantity=(float(t["quantity"]) if t.get("quantity") is not None else None),
                external_id=t.get("investment_transaction_id"),
            )
        )

    return result


@dataclass
class PlaidAdapter:
    """SourceAdapter wrapping the Plaid client (Investments product)."""

    access_token: str
    client: object  # plaid.ApiClient-backed api; injected for testability
    source_name: str = "plaid"
    lookback_days: int = 365

    def fetch(self) -> IngestResult:  # pragma: no cover - network
        from plaid.model.investments_holdings_get_request import (
            InvestmentsHoldingsGetRequest,
        )
        from plaid.model.investments_transactions_get_request import (
            InvestmentsTransactionsGetRequest,
        )

        holdings_resp = self.client.investments_holdings_get(
            InvestmentsHoldingsGetRequest(access_token=self.access_token)
        ).to_dict()

        end = date.today()
        start = end - timedelta(days=self.lookback_days)
        tx_resp = self.client.investments_transactions_get(
            InvestmentsTransactionsGetRequest(
                access_token=self.access_token, start_date=start, end_date=end
            )
        ).to_dict()

        return map_investments(
            holdings=holdings_resp.get("holdings", []),
            securities=holdings_resp.get("securities", [])
            + tx_resp.get("securities", []),
            transactions=tx_resp.get("investment_transactions", []),
        )
