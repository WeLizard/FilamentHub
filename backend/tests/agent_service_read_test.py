"""What an agent key may read, and that what it reads is scrubbed and leaves no trace."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import dependencies
from app.core.field_encryption import encrypt_field
from app.core.security import create_access_token
from app.models import (
    Feedback,
    FeedbackMessage,
    FeedbackStatus,
    FeedbackType,
    FilamentCorrectionRequest,
)
from app.schemas.agent_service import AgentFeedbackMessage

pytestmark = pytest.mark.asyncio
ADMIN_ACCOUNTS = "/api/v1/admin/agent/service-accounts"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhdXRoX3VzZXIifQ.c2lnbmF0dXJlLXZhbHVl"

READ_ROUTES = [
    ("feedback:read", "/api/v1/service/feedback"),
    ("feedback:read", "/api/v1/service/feedback/1"),
    ("feedback:read", "/api/v1/service/feedback/1/plugin-log"),
    ("corrections:read", "/api/v1/service/catalog/correction-requests"),
    ("orca_schema:read", "/api/v1/service/orca-schema/observations"),
    ("logs:read", "/api/v1/service/logs/groups"),
    ("logs:read", "/api/v1/service/logs/groups/0123456789abcdef"),
    ("logs:read", "/api/v1/service/logs/status"),
    ("proposals:write", "/api/v1/service/proposals"),
    ("proposals:write", "/api/v1/service/proposals/1"),
]


async def issue_key(client: AsyncClient, admin_headers: dict, scopes: list[str]) -> tuple[int, dict]:
    created = await client.post(
        ADMIN_ACCOUNTS, headers=admin_headers, json={"name": "reader", "scopes": scopes}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    return body["account"]["id"], {"Authorization": f"Bearer {body['token']}"}


@pytest.mark.parametrize("scope,path", READ_ROUTES)
async def test_every_read_route_needs_its_own_scope(
    client: AsyncClient, admin_user, scope: str, path: str
):
    admin = {"Authorization": f"Bearer {create_access_token({'sub': admin_user.email})}"}
    _, key = await issue_key(client, admin, ["catalog:draft"])
    refused = await client.get(path, headers=key)
    assert refused.status_code == 403
    assert refused.json()["detail"] == {
        "code": "ERR_SERVICE_SCOPE_REQUIRED",
        "params": {"scope": scope},
    }


async def test_agent_reads_feedback_scrubbed_and_leaves_the_inbox_as_it_was(
    client: AsyncClient, db_session: AsyncSession, admin_user, auth_user
):
    admin = {"Authorization": f"Bearer {create_access_token({'sub': admin_user.email})}"}
    auth_user.full_name = "Ivan Petrov"
    auth_user.country = "de"
    opening = f"Login fails. My token {JWT}, call me +7 916 123-45-67 or mail ivan.petrov@yandex.ru"
    log_text = "C:\\Users\\IvanP\\AppData\\Roaming\\OrcaSlicer\\log: GET /sync?token=s3cr3t&page=2\n"
    feedback = Feedback(
        user_id=auth_user.id,
        type=FeedbackType.BUG,
        subject="Sync broken, reply to ivan.petrov@yandex.ru",
        message=opening,
        email="ivan.petrov@yandex.ru",
        source="orca_plugin",
        status=FeedbackStatus.OPEN,
        admin_unread_count=2,
        plugin_log=encrypt_field(log_text),
        plugin_log_size=len(log_text.encode()),
    )
    feedback.messages = [
        FeedbackMessage(author_user_id=auth_user.id, author_type="user", message=opening),
        FeedbackMessage(author_user_id=admin_user.id, author_type="admin", message="Try 0.3.4"),
    ]
    correction = FilamentCorrectionRequest(
        filament_name="PLA Black",
        request_message="Wrong colour, write to ivan.petrov@yandex.ru",
        requester_name="Ivan Petrov",
        source_urls=["https://maker.example/pla?key=abcdef"],
        dedupe_key="d" * 64,
    )
    db_session.add_all([feedback, correction])
    await db_session.commit()
    feedback_id = feedback.id

    _, key = await issue_key(client, admin, ["feedback:read", "corrections:read"])
    listed = await client.get("/api/v1/service/feedback", headers=key)
    thread = await client.get(f"/api/v1/service/feedback/{feedback_id}", headers=key)
    log = await client.get(f"/api/v1/service/feedback/{feedback_id}/plugin-log", headers=key)
    corrections = await client.get("/api/v1/service/catalog/correction-requests", headers=key)
    for response in (listed, thread, log, corrections):
        assert response.status_code == 200, response.text
        for secret in ("ivan.petrov@", "Ivan Petrov", JWT, "916 123", "IvanP", "s3cr3t", "abcdef"):
            assert secret not in response.text

    item = listed.json()["items"][0]
    assert item["user_id"] == auth_user.id
    assert (item["message_count"], item["has_plugin_log"], item["has_admin_reply"]) == (2, True, True)
    assert (item["last_author"], item["user_country"]) == ("admin", "DE")
    messages = thread.json()["messages"]
    assert [message["author"] for message in messages] == ["user", "admin"]
    assert "[jwt]" in messages[0]["text"] and "[phone]" in messages[0]["text"]
    assert "[email]" in messages[0]["text"]
    assert "Users\\[user]" in log.json()["text"] and "page=2" in log.json()["text"]
    assert AgentFeedbackMessage.model_json_schema()["properties"]["text"]["untrusted"] is True

    await db_session.refresh(feedback)
    assert feedback.admin_unread_count == 2
    assert feedback.status == FeedbackStatus.OPEN


async def test_a_key_over_its_rate_limit_is_refused_and_logged(
    client: AsyncClient, admin_user, monkeypatch
):
    admin = {"Authorization": f"Bearer {create_access_token({'sub': admin_user.email})}"}
    account_id, key = await issue_key(client, admin, ["orca_schema:read"])
    monkeypatch.setattr(dependencies, "hit_service_key_limit", lambda *_: False)
    limited = await client.get("/api/v1/service/orca-schema/observations", headers=key)
    assert limited.status_code == 429
    assert limited.json()["detail"] == {"code": "ERR_SERVICE_RATE_LIMITED", "params": {"limit": 120}}
    assert limited.headers["retry-after"] == "60"
    log = await client.get(
        f"{ADMIN_ACCOUNTS}/access-log", headers=admin, params={"account_id": account_id}
    )
    assert [item["status_code"] for item in log.json()["items"]] == [429]
