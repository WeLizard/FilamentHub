"""Administrator controls for agent keys: issue, grant scopes, revoke and audit."""

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_scopes import ALL_SCOPES
from app.core.dependencies import SERVICE_KEY_PREFIX, get_current_admin_user
from app.core.errors import (
    ERR_CATALOG_CURATION_SERVICE_ACCOUNT_NOT_FOUND,
    ERR_SERVICE_ACCOUNT_INACTIVE,
    raise_error,
)
from app.db.session import get_db
from app.models.catalog_curation_service_account import CatalogCurationServiceAccount
from app.models.service_account_access_log import ServiceAccountAccessLog
from app.models.user import User
from app.schemas.agent_service_account import (
    AgentAccessLogItem,
    AgentAccessLogList,
    AgentServiceAccountCreate,
    AgentServiceAccountCreated,
    AgentServiceAccountList,
    AgentServiceAccountSummary,
    AgentServiceAccountUpdate,
)

router = APIRouter(prefix="/admin/agent/service-accounts", tags=["admin", "agent"])
Admin = Annotated[User, Depends(get_current_admin_user)]
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]


async def _account(db: AsyncSession, account_id: int) -> CatalogCurationServiceAccount:
    account = await db.scalar(
        select(CatalogCurationServiceAccount)
        .where(CatalogCurationServiceAccount.id == account_id)
        .with_for_update()
    )
    if account is None:
        raise_error(404, ERR_CATALOG_CURATION_SERVICE_ACCOUNT_NOT_FOUND)
    return account


@router.post("", response_model=AgentServiceAccountCreated, status_code=201)
async def create_service_account(request: AgentServiceAccountCreate, admin: Admin, db: Database):
    """Issue one revocable key and reveal it only in this response."""
    token = SERVICE_KEY_PREFIX + secrets.token_urlsafe(32)
    account = CatalogCurationServiceAccount(
        name=request.name,
        key_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        scopes=list(request.scopes),
        created_by_user_id=admin.id,
        expires_at=request.expires_at,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return AgentServiceAccountCreated(account=account, token=token)


@router.get("", response_model=AgentServiceAccountList)
async def list_service_accounts(
    admin: Admin,
    db: Database,
    offset: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
):
    total = await db.scalar(select(func.count()).select_from(CatalogCurationServiceAccount))
    accounts = (
        await db.scalars(
            select(CatalogCurationServiceAccount)
            .order_by(CatalogCurationServiceAccount.id.desc())
            .offset(offset)
            .limit(size)
        )
    ).all()
    return AgentServiceAccountList(
        total=total or 0,
        items=[AgentServiceAccountSummary.model_validate(item) for item in accounts],
        available_scopes=list(ALL_SCOPES),
    )


@router.patch("/{account_id}", response_model=AgentServiceAccountSummary)
async def update_service_account(
    account_id: int, request: AgentServiceAccountUpdate, admin: Admin, db: Database
):
    account = await _account(db, account_id)
    expires_at = account.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if account.revoked_at is not None or expires_at <= datetime.now(timezone.utc):
        raise_error(409, ERR_SERVICE_ACCOUNT_INACTIVE)
    account.scopes = list(request.scopes)
    await db.commit()
    await db.refresh(account)
    return account


@router.post("/{account_id}/revoke", response_model=AgentServiceAccountSummary)
async def revoke_service_account(account_id: int, admin: Admin, db: Database):
    account = await _account(db, account_id)
    if account.revoked_at is None:
        account.revoked_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(account)
    return account


@router.get("/access-log", response_model=AgentAccessLogList)
async def list_access_log(
    admin: Admin,
    db: Database,
    account_id: int | None = Query(None, ge=1),
    offset: int = Query(0, ge=0),
    size: int = Query(50, ge=1, le=100),
):
    filters = (
        [ServiceAccountAccessLog.service_account_id == account_id] if account_id else []
    )
    total = await db.scalar(
        select(func.count()).select_from(ServiceAccountAccessLog).where(*filters)
    )
    rows = (
        await db.execute(
            select(ServiceAccountAccessLog, CatalogCurationServiceAccount.name)
            .join(
                CatalogCurationServiceAccount,
                CatalogCurationServiceAccount.id == ServiceAccountAccessLog.service_account_id,
            )
            .where(*filters)
            .order_by(ServiceAccountAccessLog.occurred_at.desc(), ServiceAccountAccessLog.id.desc())
            .offset(offset)
            .limit(size)
        )
    ).all()
    return AgentAccessLogList(
        total=total or 0,
        items=[
            AgentAccessLogItem(
                id=entry.id,
                service_account_id=entry.service_account_id,
                account_name=name,
                method=entry.method,
                route=entry.route,
                object_ref=entry.object_ref,
                status_code=entry.status_code,
                row_count=entry.row_count,
                occurred_at=entry.occurred_at,
            )
            for entry, name in rows
        ],
    )
