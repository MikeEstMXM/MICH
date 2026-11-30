"""Plaid Link flow: create a link token, then exchange the public token and
store the encrypted access token against an account."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import get_current_user
from app.core.security import encrypt_token
from app.marketdata.plaid_client import create_link_token, exchange_public_token
from app.models import Account, SourceType, User

router = APIRouter(prefix="/plaid", tags=["plaid"])


class ExchangeRequest(BaseModel):
    account_id: int
    public_token: str


@router.post("/link-token")
async def link_token(_: User = Depends(get_current_user)):
    return {"link_token": create_link_token()}


@router.post("/exchange")
async def exchange(
    body: ExchangeRequest,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    account = await session.get(Account, body.account_id)
    if not account or account.source_type != SourceType.plaid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plaid account not found")

    data = exchange_public_token(body.public_token)
    account.encrypted_access_token = encrypt_token(data["access_token"])
    account.plaid_item_id = data["item_id"]
    await session.commit()
    return {"ok": True}  # never return the token itself
