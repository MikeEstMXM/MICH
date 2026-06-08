"""Pydantic request/response models for the API layer."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel

from app.models import ClassificationDimension, SourceType


class LoginRequest(BaseModel):
    email: str
    password: str


class AccountCreate(BaseModel):
    name: str
    institution: str
    source_type: SourceType
    base_currency: str = "USD"


class AccountOut(BaseModel):
    id: int
    name: str
    institution: str
    source_type: SourceType
    base_currency: str
    linked: bool = False  # True when plaid_item_id is set

    class Config:
        from_attributes = True


class CsvColumnMapping(BaseModel):
    name_col: str
    quantity_col: str
    market_value_col: str
    currency: str = "GBP"
    symbol_col: str | None = None
    isin_col: str | None = None
    instrument_type_col: str | None = None
    currency_col: str | None = None
    date_col: str | None = None
    date_format: str | None = None
    as_of: date | None = None


class TargetAllocationIn(BaseModel):
    dimension: ClassificationDimension
    category: str
    target_pct: float


class ManualClassification(BaseModel):
    instrument_id: int
    dimension: ClassificationDimension
    value: str


class BenchmarkMapIn(BaseModel):
    instrument_id: int
    benchmark_id: int
