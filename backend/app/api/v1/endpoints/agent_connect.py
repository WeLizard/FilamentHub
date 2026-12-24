"""An agent gets its key by a short code an administrator approves on the site.

The flow follows the device authorization grant (RFC 8628):

1. the agent calls ``POST /service/connect`` with its name and the scopes it
   wants, and gets a short ``user_code`` plus a secret ``device_code``;
2. the agent shows the administrator a link with the short code;
3. the administrator compares the code, adjusts the scopes and approves;
4. the agent polls ``POST /service/connect/token`` with its device code and
   receives the key once.

The key is the device code with the key prefix. The server keeps only hashes,
so the cleartext key is never stored and never passes through a chat or the
administrator's clipboard.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_scopes import ALL_SCOPES
from app.core.config import settings
from app.core.dependencies import SERVICE_KEY_PREFIX, get_current_admin_user
from app.core.errors import (
    ERR_AGENT_CONNECT_BUSY,
    ERR_AGENT_CONNECT_CLOSED,
    ERR_AGENT_CONNECT_NOT_FOUND,
    raise_error,
)
from app.core.limiter import limiter
from app.db.session import get_db
from app.models.agent_connect_request import (
    CONNECT_APPROVED,
    CONNECT_PENDING,
    CONNECT_REJECTED,
    AgentConnectRequest,
)
from app.models.catalog_curation_service_account import CatalogCurationServiceAccount
from app.models.user import User
from app.schemas.agent_service_account import (
    AgentConnectApprove,
    AgentConnectPoll,
    AgentConnectPollResult,
    AgentConnectRequestItem,
    AgentConnectRequestList,
    AgentConnectStart,
    AgentConnectStarted,
    AgentServiceAccountSummary,
)
from app.services.request_region_service import (
    get_request_client_ip,
    resolve_request_country_code,
)

service_router = APIRouter(prefix="/service/connect", tags=["agent-service"])
admin_router = APIRouter(prefix="/admin/agent/connect-requests", tags=["admin", "agent"])
Admin = Annotated[User, Depends(get_current_admin_user)]
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]

REQUEST_LIFETIME = timedelta(minutes=10)
POLL_INTERVAL_SECONDS = 5
# Open requests site-wide; more would only bury the real one in the admin list.
MAX_OPEN_REQUESTS = 20
# Closed requests are kept a week for the record, then dropped.
REQUEST_RETENTION = timedelta(days=7)
# No 0/O or 1/I: the code is read off a chat message and compared by eye.
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 8


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def normalize_user_code(value: str) -> str:
    """'4f7k-9qx2' → '4F7K9QX2'; separators and case do not matter."""
    return "".join(ch for ch in value.upper() if ch.isalnum())


def format_user_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def _new_user_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def _is_open(request: AgentConnectRequest, now: datetime) -> bool:
    return request.status == CONNECT_PENDING and _aware(request.expires_at) > now


@service_router.post("", response_model=AgentConnectStarted, status_code=201)
@limiter.limit("10/hour")
async def start_connect(body: AgentConnectStart, request: Request, db: Database):
    """Ask for a key. Needs no credential: nothing is granted until an administrator approves."""
    now = _now()
    await db.execute(
        delete(AgentConnectRequest).where(AgentConnectRequest.created_at < now - REQUEST_RETENTION)
    )
    open_count = await db.scalar(
        select(func.count())
        .select_from(AgentConnectRequest)
        .where(
            AgentConnectRequest.status == CONNECT_PENDING,
            AgentConnectRequest.expires_at > now,
        )
    )
    if (open_count or 0) >= MAX_OPEN_REQUESTS:
        raise_error(429, ERR_AGENT_CONNECT_BUSY, params={"limit": MAX_OPEN_REQUESTS})

    user_code = _new_user_code()
    for _ in range(5):
        taken = await db.scalar(
            select(AgentConnectRequest.id).where(AgentConnectRequest.user_code == user_code)
        )
        if taken is None:
            break
        user_code = _new_user_code()

    device_code = secrets.token_urlsafe(32)
    client_ip = get_request_client_ip(request)
    connect = AgentConnectRequest(
        user_code=user_code,
        device_code_hash=_sha256(device_code),
        key_hash=_sha256(SERVICE_KEY_PREFIX + device_code),
        name=body.name,
        requested_scopes=list(body.scopes),
        client_ip=str(client_ip) if client_ip is not None else None,
        country_code=resolve_request_country_code(request),
        expires_at=now + REQUEST_LIFETIME,
    )
    db.add(connect)
    await db.commit()
    return AgentConnectStarted(
        user_code=format_user_code(user_code),
        device_code=device_code,
        verification_url=f"{settings.BASE_URL.rstrip('/')}/admin?agent_code={format_user_code(user_code)}",
        expires_in=int(REQUEST_LIFETIME.total_seconds()),
        interval=POLL_INTERVAL_SECONDS,
    )


@service_router.post("/token", response_model=AgentConnectPollResult)
@limiter.limit("30/minute")
async def poll_connect(body: AgentConnectPoll, request: Request, db: Database):
    """Ask whether the request was approved; the key is handed out exactly once."""
    connect = await db.scalar(
        select(AgentConnectRequest)
        .where(AgentConnectRequest.device_code_hash == _sha256(body.device_code))
        .with_for_update()
    )
    if connect is None:
        raise_error(404, ERR_AGENT_CONNECT_NOT_FOUND)
    now = _now()
    if connect.status == CONNECT_REJECTED:
        return AgentConnectPollResult(status="rejected")
    if connect.status == CONNECT_PENDING:
        if _aware(connect.expires_at) <= now:
            return AgentConnectPollResult(status="expired")
        return AgentConnectPollResult(status="pending", interval=POLL_INTERVAL_SECONDS)
    if connect.delivered_at is not None:
        return AgentConnectPollResult(status="delivered")

    account = (
        await db.get(CatalogCurationServiceAccount, connect.service_account_id)
        if connect.service_account_id is not None
        else None
    )
    if account is None or account.revoked_at is not None:
        # Approved, then revoked before the agent came for the key.
        return AgentConnectPollResult(status="rejected")
    connect.delivered_at = now
    await db.commit()
    return AgentConnectPollResult(
        status="approved",
        token=SERVICE_KEY_PREFIX + body.device_code,
        scopes=list(account.scopes),
        key_expires_at=account.expires_at,
    )


@admin_router.get("", response_model=AgentConnectRequestList)
async def list_connect_requests(admin: Admin, db: Database):
    """Open requests, newest first."""
    now = _now()
    rows = (
        await db.scalars(
            select(AgentConnectRequest)
            .where(
                AgentConnectRequest.status == CONNECT_PENDING,
                AgentConnectRequest.expires_at > now,
            )
            .order_by(AgentConnectRequest.created_at.desc(), AgentConnectRequest.id.desc())
            .limit(MAX_OPEN_REQUESTS)
        )
    ).all()
    return AgentConnectRequestList(
        items=[
            AgentConnectRequestItem(
                id=row.id,
                user_code=format_user_code(row.user_code),
                name=row.name,
                requested_scopes=list(row.requested_scopes or []),
                client_ip=row.client_ip,
                country_code=row.country_code,
                created_at=row.created_at,
                expires_at=row.expires_at,
            )
            for row in rows
        ],
        available_scopes=list(ALL_SCOPES),
    )


async def _open_request(db: AsyncSession, request_id: int) -> AgentConnectRequest:
    connect = await db.scalar(
        select(AgentConnectRequest).where(AgentConnectRequest.id == request_id).with_for_update()
    )
    if connect is None:
        raise_error(404, ERR_AGENT_CONNECT_NOT_FOUND)
    if not _is_open(connect, _now()):
        raise_error(409, ERR_AGENT_CONNECT_CLOSED)
    return connect


@admin_router.post("/{request_id}/approve", response_model=AgentServiceAccountSummary)
async def approve_connect_request(
    request_id: int, body: AgentConnectApprove, admin: Admin, db: Database
):
    """Issue the key with the scopes the administrator chose, not the ones the agent asked for."""
    connect = await _open_request(db, request_id)
    account = CatalogCurationServiceAccount(
        name=connect.name,
        key_hash=connect.key_hash,
        scopes=list(body.scopes),
        created_by_user_id=admin.id,
        expires_at=_now() + timedelta(days=body.days),
    )
    db.add(account)
    await db.flush()
    connect.status = CONNECT_APPROVED
    connect.decided_at = _now()
    connect.decided_by_user_id = admin.id
    connect.service_account_id = account.id
    await db.commit()
    await db.refresh(account)
    return account


@admin_router.post("/{request_id}/reject", status_code=204)
async def reject_connect_request(request_id: int, admin: Admin, db: Database):
    connect = await _open_request(db, request_id)
    connect.status = CONNECT_REJECTED
    connect.decided_at = _now()
    connect.decided_by_user_id = admin.id
    await db.commit()
