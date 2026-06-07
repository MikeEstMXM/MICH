"""Account CRUD (list/create)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import get_current_user
from app.models import Account, User
from app.schemas import AccountCreate, AccountOut

router = APIRouter(prefix="/accounts", tags=["accounts"])


@router.get("", response_model=list[AccountOut])
async def list_accounts(
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (await session.execute(select(Account))).scalars().all()
    return list(rows)


@router.post("", response_model=AccountOut)
async def create_account(
    body: AccountCreate,
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    account = Account(
        name=body.name,
        institution=body.institution,
        source_type=body.source_type,
        base_currency=body.base_currency.upper(),
    )
    session.add(account)
    await session.commit()
    await session.refresh(account)
    return account
