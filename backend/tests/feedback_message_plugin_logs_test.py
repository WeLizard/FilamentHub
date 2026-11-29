"""Encrypted plugin logs attached to individual feedback messages."""

from io import BytesIO
from uuid import uuid4

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.field_encryption import decrypt_field
from app.core.security import create_access_token
from app.models.feedback import FeedbackMessage
from app.models.user import User, UserRole
from app.services.legal_acceptance_service import (
    CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    CURRENT_TERMS_VERSION,
)

pytestmark = pytest.mark.asyncio


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


def _png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (20, 14), (70, 120, 220)).save(output, "PNG")
    return output.getvalue()


@pytest.fixture
def upload_root(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.feedback_media.get_upload_root_dir", lambda: tmp_path)
    return tmp_path


async def _thread(client: AsyncClient, user: User, *, log: str | None = None) -> int:
    response = await client.post(
        "/api/v1/feedback/",
        headers=_headers(user),
        json={
            "type": "bug",
            "subject": "Plugin report",
            "message": "Please inspect this report.",
            "plugin_log": log,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _other_user(db: AsyncSession) -> User:
    user = User(
        email="other-feedback-user@example.com",
        username="other_feedback_user",
        password_hash="$2b$12$test",
        active=True,
        email_verified=True,
        role=UserRole.USER,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def test_json_log_only_reply_is_encrypted_admin_only_and_idempotent(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _thread(client, auth_user, log="first feedback log")
    key = str(uuid4())
    raw_log = "startup\x1b[31m red\nnext\x00"
    response = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={"idempotency_key": key, "plugin_log": raw_log},
    )

    assert response.status_code == 200, response.text
    message = response.json()["messages"][-1]
    assert message["message"] == ""
    assert message["plugin_log_size"] == len(b"startup[31m red\nnext")
    stored = await db_session.scalar(
        select(FeedbackMessage.plugin_log).where(FeedbackMessage.id == message["id"])
    )
    assert stored.startswith("fh1:")
    assert decrypt_field(stored) == "startup[31m red\nnext"

    retry = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={"idempotency_key": key, "plugin_log": "replacement must be ignored"},
    )
    assert retry.status_code == 200
    assert len(retry.json()["messages"]) == 2
    assert retry.json()["messages"][-1]["plugin_log_size"] == message["plugin_log_size"]

    log_url = f"/api/v1/feedback/{feedback_id}/messages/{message['id']}/plugin-log"
    denied = await client.get(log_url, headers=_headers(auth_user))
    assert denied.status_code == 403
    downloaded = await client.get(log_url, headers=_headers(admin_user))
    assert downloaded.status_code == 200
    assert downloaded.text == "startup[31m red\nnext"
    assert downloaded.headers["cache-control"] == "no-store"
    assert "nosniff" in downloaded.headers["x-content-type-options"]

    old_log = await client.get(
        f"/api/v1/feedback/{feedback_id}/plugin-log", headers=_headers(admin_user)
    )
    assert old_log.status_code == 200
    assert old_log.text == "first feedback log"


async def test_multipart_log_can_be_sent_without_text_and_is_scoped_to_its_thread(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_user: User,
    admin_user: User,
    upload_root,
) -> None:
    feedback_id = await _thread(client, auth_user)
    key = str(uuid4())
    response = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages-with-images",
        headers=_headers(auth_user),
        data={
            "message": "",
            "idempotency_key": key,
            "plugin_log": "image-side log\x1b[0m",
        },
        files=[("images", ("screen.png", _png(), "image/png"))],
    )

    assert response.status_code == 200, response.text
    message = response.json()["messages"][-1]
    assert message["message"] == ""
    assert message["plugin_log_size"] == len(b"image-side log[0m")
    assert len(message["attachments"]) == 1
    message_url = (
        f"/api/v1/feedback/{feedback_id}/messages/{message['id']}/plugin-log"
    )
    assert (await client.get(message_url, headers=_headers(admin_user))).text == "image-side log[0m"

    other_feedback_id = await _thread(client, await _other_user(db_session))
    wrong_thread = (
        f"/api/v1/feedback/{other_feedback_id}/messages/{message['id']}/plugin-log"
    )
    assert (await client.get(wrong_thread, headers=_headers(admin_user))).status_code == 404
    assert len(list((upload_root / "feedback_media").rglob("*.webp"))) == 1


async def test_message_log_byte_quota_and_closed_thread_are_enforced(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _thread(client, auth_user)
    too_large = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={"idempotency_key": str(uuid4()), "plugin_log": "é" * 40_000},
    )
    assert too_large.status_code == 422
    assert "plugin_log" in str(too_large.json()["detail"])

    closed = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text
    denied = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={"idempotency_key": str(uuid4()), "plugin_log": "too late"},
    )
    assert denied.status_code == 409
    assert await db_session.scalar(select(FeedbackMessage.id)) is not None
