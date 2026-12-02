"""Feedback conversation API tests."""

from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.notification import Notification
from app.models.user import User
from app.services.legal_acceptance_service import (
    CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    CURRENT_TERMS_VERSION,
)

pytestmark = pytest.mark.asyncio


def _headers(user: User) -> dict[str, str]:
    token = create_access_token({"sub": user.email})
    return {"Authorization": f"Bearer {token}"}


async def _create_feedback(client: AsyncClient, user: User) -> int:
    response = await client.post(
        "/api/v1/feedback/",
        headers=_headers(user),
        json={
            "type": "question",
            "subject": "OctoPrint slots",
            "message": "Are these physical gates?",
        },
    )
    assert response.status_code == 201
    assert response.json()["user_username"] == user.username
    return response.json()["id"]


async def test_feedback_owner_and_admin_can_read_the_thread(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _create_feedback(client, auth_user)

    owner_response = await client.get(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(auth_user),
    )
    assert owner_response.status_code == 200
    assert owner_response.json()["user_username"] == auth_user.username
    assert owner_response.json()["messages"] == [
        {
            "id": owner_response.json()["messages"][0]["id"],
            "author_user_id": auth_user.id,
            "author_type": "user",
            "message": "Are these physical gates?",
            "plugin_log_size": None,
            "created_at": owner_response.json()["messages"][0]["created_at"],
            "attachments": [],
        }
    ]

    admin_response = await client.get(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
    )
    assert admin_response.status_code == 200
    assert admin_response.json()["user_username"] == auth_user.username

    admin_list_response = await client.get(
        "/api/v1/feedback/",
        headers=_headers(admin_user),
    )
    assert admin_list_response.status_code == 200
    assert admin_list_response.json()["items"][0]["user_username"] == auth_user.username

    other_user = User(
        email="other_feedback_user@example.com",
        username="otherfeedbackuser",
        password_hash="$2b$12$test",
        active=True,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db_session.add(other_user)
    await db_session.commit()
    await db_session.refresh(other_user)

    forbidden = await client.get(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(other_user),
    )
    assert forbidden.status_code == 404


async def test_admin_unread_is_independent_from_open_workflow_status(
    client: AsyncClient,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _create_feedback(client, auth_user)

    counters = await client.get(
        "/api/v1/admin/communications/unread/count",
        headers=_headers(admin_user),
    )
    assert counters.status_code == 200
    assert counters.json()["unread_feedback_threads"] == 1
    assert counters.json()["open_feedback"] == 1

    detail = await client.get(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
    )
    last_visible_message_id = detail.json()["messages"][-1]["id"]
    marked = await client.post(
        f"/api/v1/feedback/{feedback_id}/read",
        headers=_headers(admin_user),
        json={"through_message_id": last_visible_message_id},
    )
    assert marked.status_code == 200
    assert marked.json()["admin_unread_count"] == 0
    assert marked.json()["status"] == "open"

    refreshed = await client.get(
        "/api/v1/admin/communications/unread/count",
        headers=_headers(admin_user),
    )
    assert refreshed.json()["unread_feedback_threads"] == 0
    assert refreshed.json()["open_feedback"] == 1


async def test_feedback_thread_is_ordered_idempotent_and_locked_by_final_status(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _create_feedback(client, auth_user)
    admin_key = UUID("2ed3f894-b667-4f9c-a522-92e73e2eae55")

    admin_reply = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={
            "status": "resolved",
            "admin_response": "Please confirm whether this is an MMU.",
            "reply_idempotency_key": str(admin_key),
        },
    )
    assert admin_reply.status_code == 200
    assert [item["author_type"] for item in admin_reply.json()["messages"]] == [
        "user",
        "admin",
    ]

    repeated_admin_reply = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={
            "status": "resolved",
            "admin_response": "Please confirm whether this is an MMU.",
            "reply_idempotency_key": str(admin_key),
        },
    )
    assert repeated_admin_reply.status_code == 200
    assert len(repeated_admin_reply.json()["messages"]) == 2

    notifications = (
        (await db_session.execute(select(Notification).where(Notification.user_id == auth_user.id)))
        .scalars()
        .all()
    )
    assert len(notifications) == 1
    assert notifications[0].link == f"/feedback/{feedback_id}"

    blocked_reply = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={
            "message": "It is a physical feeder.",
            "idempotency_key": "38a2f696-62bf-43ae-94ef-476779f29fde",
        },
    )
    assert blocked_reply.status_code == 409
    assert blocked_reply.json()["detail"]["code"] == "ERR_FEEDBACK_THREAD_CLOSED"

    reopened = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={"status": "in_progress"},
    )
    assert reopened.status_code == 200

    user_payload = {
        "message": "It is a physical feeder.",
        "idempotency_key": "38a2f696-62bf-43ae-94ef-476779f29fde",
    }
    user_reply = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json=user_payload,
    )
    assert user_reply.status_code == 200
    assert user_reply.json()["status"] == "open"
    assert [item["message"] for item in user_reply.json()["messages"]] == [
        "Are these physical gates?",
        "Please confirm whether this is an MMU.",
        "It is a physical feeder.",
    ]

    repeated_user_reply = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json=user_payload,
    )
    assert repeated_user_reply.status_code == 200
    assert len(repeated_user_reply.json()["messages"]) == 3

    closed = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={
            "status": "closed",
            "admin_response": "Thanks, this conversation is now closed.",
            "reply_idempotency_key": "ec06bd69-60c5-4690-8f29-50257052347e",
        },
    )
    assert closed.status_code == 200
    assert len(closed.json()["messages"]) == 4

    blocked_after_close = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={
            "message": "One more detail.",
            "idempotency_key": "24a7144e-b3f1-4fbd-8082-ece5f1426ab6",
        },
    )
    assert blocked_after_close.status_code == 409


async def test_stale_admin_read_cannot_restore_unread_or_clear_a_new_reply(
    client: AsyncClient,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _create_feedback(client, auth_user)
    detail = await client.get(f"/api/v1/feedback/{feedback_id}", headers=_headers(admin_user))
    stale_boundary = detail.json()["messages"][-1]["id"]
    reply = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={
            "message": "Here is another detail.",
            "idempotency_key": "916320f9-67ce-4e60-8c48-8d0d341ed1a5",
        },
    )
    assert reply.status_code == 200
    latest_boundary = reply.json()["messages"][-1]["id"]
    marked = await client.post(
        f"/api/v1/feedback/{feedback_id}/read",
        headers=_headers(admin_user),
        json={"through_message_id": latest_boundary},
    )
    assert marked.status_code == 200
    assert marked.json()["admin_unread_count"] == 0

    # A second admin still has the older conversation snapshot open.
    stale_marked = await client.post(
        f"/api/v1/feedback/{feedback_id}/read",
        headers=_headers(admin_user),
        json={"through_message_id": stale_boundary},
    )
    assert stale_marked.status_code == 200
    assert stale_marked.json()["admin_unread_count"] == 0

    new_reply = await client.post(
        f"/api/v1/feedback/{feedback_id}/messages",
        headers=_headers(auth_user),
        json={
            "message": "This detail arrived after the read acknowledgement.",
            "idempotency_key": "ab5b2d8d-d357-4c93-87ce-e1ee27f27d9b",
        },
    )
    assert new_reply.status_code == 200
    assert new_reply.json()["admin_unread_count"] == 1
    for boundary in (stale_boundary, latest_boundary):
        stale_marked = await client.post(
            f"/api/v1/feedback/{feedback_id}/read",
            headers=_headers(admin_user),
            json={"through_message_id": boundary},
        )
        assert stale_marked.status_code == 200
        assert stale_marked.json()["admin_unread_count"] == 1


async def _make_thread(client: AsyncClient, user: User, subject: str, message: str) -> int:
    response = await client.post(
        "/api/v1/feedback/",
        headers=_headers(user),
        json={"type": "question", "subject": subject, "message": message},
    )
    assert response.status_code == 201
    return response.json()["id"]


async def _admin_reply(client: AsyncClient, admin: User, feedback_id: int) -> None:
    response = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin),
        json={"admin_response": "Answer"},
    )
    assert response.status_code == 200


async def test_admin_list_search_matches_id_text_and_username(
    client: AsyncClient,
    auth_user: User,
    admin_user: User,
) -> None:
    first = await _make_thread(client, auth_user, "Spool holder", "Does not fit")
    second = await _make_thread(client, admin_user, "Nozzle", "Clogs often")

    async def ids(**params) -> tuple[list[int], int]:
        response = await client.get(
            "/api/v1/feedback/", headers=_headers(admin_user), params=params
        )
        assert response.status_code == 200, response.text
        body = response.json()
        return [item["id"] for item in body["items"]], body["total"]

    assert await ids(search=f"#{second}") == ([second], 1)
    assert await ids(search=str(first)) == ([first], 1)
    assert await ids(search="clogs") == ([second], 1)
    assert await ids(search=auth_user.username.upper()) == ([first], 1)
    assert await ids(search="100%") == ([], 0)
    assert (await ids(search="  "))[1] == 2


async def test_awaiting_reply_filter_and_attention_sort(
    client: AsyncClient,
    auth_user: User,
    admin_user: User,
) -> None:
    answered = await _make_thread(client, auth_user, "Answered", "First")
    waiting = await _make_thread(client, auth_user, "Waiting", "Second")
    resolved = await _make_thread(client, auth_user, "Resolved", "Third")
    await _admin_reply(client, admin_user, answered)
    closed = await client.patch(
        f"/api/v1/feedback/{resolved}",
        headers=_headers(admin_user),
        json={"status": "resolved"},
    )
    assert closed.status_code == 200

    listing = await client.get(
        "/api/v1/feedback/", headers=_headers(admin_user), params={"awaiting_reply": True}
    )
    assert [item["id"] for item in listing.json()["items"]] == [waiting]
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["awaiting_reply"] is True

    # Touch the answered thread so plain recency would put it first.
    await _admin_reply(client, admin_user, answered)
    attention = await client.get(
        "/api/v1/feedback/", headers=_headers(admin_user), params={"sort": "attention"}
    )
    items = attention.json()["items"]
    assert items[0]["id"] == waiting
    assert {item["id"]: item["awaiting_reply"] for item in items} == {
        waiting: True,
        answered: False,
        resolved: False,
    }


async def test_own_list_shows_the_latest_reply_and_only_own_threads(
    client: AsyncClient,
    auth_user: User,
    admin_user: User,
) -> None:
    feedback_id = await _create_feedback(client, auth_user)
    foreign_id = await _create_feedback(client, admin_user)

    async def own_list(user: User) -> list[dict]:
        response = await client.get("/api/v1/feedback/my/list", headers=_headers(user))
        assert response.status_code == 200, response.text
        return response.json()["items"]

    [before] = await own_list(auth_user)
    assert before["id"] == feedback_id
    assert before["last_message"] == "Are these physical gates?"
    assert before["last_message_from_support"] is False

    reply = await client.patch(
        f"/api/v1/feedback/{feedback_id}",
        headers=_headers(admin_user),
        json={
            "admin_response": "Yes, each slot is one gate. " + "x" * 400,
            "reply_idempotency_key": "6c1b1a3e-3f6b-4f0e-9d53-0c2c3a0f2b11",
        },
    )
    assert reply.status_code == 200, reply.text

    [after] = await own_list(auth_user)
    assert after["last_message"].startswith("Yes, each slot is one gate.")
    assert len(after["last_message"]) == 300
    assert after["last_message_from_support"] is True

    assert [item["id"] for item in await own_list(admin_user)] == [foreign_id]

