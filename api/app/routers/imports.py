"""Ingestion endpoints: CSV upload (any manual account) and Plaid sync."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.csv_adapter import CsvAdapter, CsvMapping
from app.core.db import get_session
from app.core.deps import get_current_user
from app.core.security import decrypt_token
from app.models import Account, SourceType, User
from app.schemas import CsvColumnMapping
from app.services.ingest import persist

router = APIRouter(prefix="/imports", tags=["imports"])


@router.post("/csv/{account_id}")
async def import_csv(
    account_id: int,
    file: UploadFile = File(...),
    mapping: str = Form(...),  # JSON-encoded CsvColumnMapping
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    account = await session.get(Account, account_id)
    if not account:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found")

    parsed = CsvColumnMapping(**json.loads(mapping))
    content = (await file.read()).decode("utf-8-sig")
    adapter = CsvAdapter(content=content, mapping=CsvMapping(**parsed.model_dump()))
    result = adapter.fetch()
    summary = await persist(session, account_id, result)
    return summary


@router.post("/plaid/{account_id}/sync")
async def sync_plaid(
    account_id: int,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    account = await session.get(Account, account_id)
    if not account or account.source_type != SourceType.plaid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plaid account not found")
    if not account.encrypted_access_token:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Account not linked to Plaid")

    from app.marketdata.plaid_client import build_plaid_api

    access_token = decrypt_token(account.encrypted_access_token)
    from app.adapters.plaid_adapter import PlaidAdapter

    adapter = PlaidAdapter(access_token=access_token, client=build_plaid_api())
    result = adapter.fetch()
    return await persist(session, account_id, result)
