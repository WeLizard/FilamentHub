"""An agent gets its key by a code the administrator approves; the key never passes through a chat."""

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints import agent_connect
from app.core.security import create_access_token
from app.models import AgentConnectRequest, CatalogCurationServiceAccount

pytestmark = pytest.mark.asyncio
START = "/api/v1/service/connect"
POLL = "/api/v1/service/connect/token"
ADMIN = "/api/v1/admin/agent/connect-requests"


def bearer(user):
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


async def start(client: AsyncClient, scopes=("feedback:read", "logs:read")) -> dict:
    response = await client.post(START, json={"name": "triage  agent", "scopes": list(scopes)})
    assert response.status_code == 201, response.text
    return response.json()


async def test_approved_agent_gets_the_scopes_the_admin_chose_once(
    client: AsyncClient, admin_user, db_session: AsyncSession
):
    admin = bearer(admin_user)
    started = await start(client)
    assert started["verification_url"].endswith(f"/admin?agent_code={started['user_code']}")

    pending = await client.post(POLL, json={"device_code": started["device_code"]})
    assert pending.json() == {
        "status": "pending", "interval": 5, "token": None, "scopes": None, "key_expires_at": None,
    }

    listed = (await client.get(ADMIN, headers=admin)).json()["items"]
    assert [(item["user_code"], item["name"], item["requested_scopes"]) for item in listed] == [
        (started["user_code"], "triage agent", ["feedback:read", "logs:read"])
    ]

    # The administrator grants less than the agent asked for.
    approved = await client.post(
        f"{ADMIN}/{listed[0]['id']}/approve",
        headers=admin,
        json={"scopes": ["feedback:read"], "days": 365},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["scopes"] == ["feedback:read"]
    # The longest term is counted on the server, so a fast browser clock cannot break it.
    expires_at = datetime.fromisoformat(approved.json()["expires_at"].replace("Z", "+00:00"))
    term = expires_at.replace(tzinfo=expires_at.tzinfo or timezone.utc) - datetime.now(timezone.utc)
    assert timedelta(days=364, hours=23) < term <= timedelta(days=365)

    delivered = (await client.post(POLL, json={"device_code": started["device_code"]})).json()
    assert delivered["status"] == "approved"
    assert delivered["scopes"] == ["feedback:read"]
    key = {"Authorization": f"Bearer {delivered['token']}"}
    assert (await client.get("/api/v1/service/feedback", headers=key)).status_code == 200
    assert (await client.get("/api/v1/service/logs/status", headers=key)).status_code == 403

    # Handed out once; the server keeps no cleartext key to hand out again.
    again = (await client.post(POLL, json={"device_code": started["device_code"]})).json()
    assert again["status"] == "delivered" and again["token"] is None
    stored = await db_session.scalar(select(AgentConnectRequest))
    account = await db_session.scalar(select(CatalogCurationServiceAccount))
    assert stored is not None and account is not None
    assert delivered["token"] not in (stored.key_hash, stored.device_code_hash, account.key_hash)
    assert (await client.get(ADMIN, headers=admin)).json()["items"] == []


async def test_rejected_or_expired_request_gives_no_key(
    client: AsyncClient, admin_user, db_session: AsyncSession
):
    admin = bearer(admin_user)
    rejected = await start(client)
    expired = await start(client)
    items = {i["user_code"]: i["id"] for i in (await client.get(ADMIN, headers=admin)).json()["items"]}

    assert (await client.post(f"{ADMIN}/{items[rejected['user_code']]}/reject", headers=admin)).status_code == 204
    assert (await client.post(POLL, json={"device_code": rejected["device_code"]})).json()["status"] == "rejected"
    late = await client.post(
        f"{ADMIN}/{items[rejected['user_code']]}/approve",
        headers=admin,
        json={"scopes": ["feedback:read"], "days": 30},
    )
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "ERR_AGENT_CONNECT_CLOSED"

    await db_session.execute(
        update(AgentConnectRequest)
        .where(AgentConnectRequest.id == items[expired["user_code"]])
        .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    )
    await db_session.commit()
    assert (await client.post(POLL, json={"device_code": expired["device_code"]})).json()["status"] == "expired"
    stale = await client.post(
        f"{ADMIN}/{items[expired['user_code']]}/approve",
        headers=admin,
        json={"scopes": ["feedback:read"], "days": 30},
    )
    assert stale.status_code == 409
    assert await db_session.scalar(select(CatalogCurationServiceAccount)) is None


async def test_only_an_admin_sees_and_decides_requests(client: AsyncClient, auth_user):
    started = await start(client)
    assert (await client.get(ADMIN)).status_code == 401
    assert (await client.get(ADMIN, headers=bearer(auth_user))).status_code == 403
    assert (await client.post(f"{ADMIN}/1/approve", headers=bearer(auth_user),
                              json={"scopes": ["feedback:read"], "days": 30})).status_code == 403
    assert (await client.post(POLL, json={"device_code": "x" * 43})).status_code == 404
    assert (await client.post(POLL, json={"device_code": started["device_code"]})).json()["status"] == "pending"


async def test_open_requests_are_capped(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(agent_connect, "MAX_OPEN_REQUESTS", 2)
    await start(client)
    await start(client)
    busy = await client.post(START, json={"name": "third", "scopes": ["feedback:read"]})
    assert busy.status_code == 429
    assert busy.json()["detail"]["code"] == "ERR_AGENT_CONNECT_BUSY"
