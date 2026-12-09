"""Agent proposals: filed once, replaced by newer drafts, closed only by the admin's action."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Feedback, FeedbackStatus, FeedbackType
from app.models.agent_proposal import AgentProposal
from app.models.notification import Notification
from app.models.user import User
from app.services import agent_proposal_service

pytestmark = pytest.mark.asyncio
ADMIN_ACCOUNTS = "/api/v1/admin/agent/service-accounts"
PROPOSALS = "/api/v1/service/proposals"
QUEUE = "/api/v1/admin/agent/proposals"


async def _key(admin_client: AsyncClient, scopes: list[str]) -> dict:
    created = await admin_client.post(ADMIN_ACCOUNTS, json={"name": "agent", "scopes": scopes})
    assert created.status_code == 201, created.text
    return {"Authorization": f"Bearer {created.json()['token']}"}


async def _thread(db: AsyncSession, user: User) -> int:
    feedback = Feedback(
        user_id=user.id,
        type=FeedbackType.BUG,
        subject="Sync fails",
        message="Plugin says 500",
        status=FeedbackStatus.OPEN,
    )
    db.add(feedback)
    await db.commit()
    return feedback.id


def _reply(feedback_id: int, text: str, key: str) -> dict:
    return {
        "kind": "feedback_reply",
        "feedback_id": feedback_id,
        "payload": {"message": text, "status": "in_progress", "language": "en"},
        "rationale": "The user waits for an answer",
        "idempotency_key": key,
    }


async def test_a_retry_is_not_a_second_proposal_and_a_newer_draft_replaces_the_older(
    client: AsyncClient, admin_client: AsyncClient, db_session: AsyncSession, auth_user
):
    key = await _key(admin_client, ["proposals:write"])
    feedback_id = await _thread(db_session, auth_user)

    first = await client.post(PROPOSALS, headers=key, json=_reply(feedback_id, "Try again", "run-1-fb"))
    retry = await client.post(PROPOSALS, headers=key, json=_reply(feedback_id, "Try again", "run-1-fb"))
    newer = await client.post(PROPOSALS, headers=key, json=_reply(feedback_id, "Update to 0.3", "run-2-fb"))
    assert (first.status_code, retry.status_code, newer.status_code) == (201, 200, 201)
    assert retry.json()["id"] == first.json()["id"]

    rows = await db_session.execute(select(AgentProposal.id, AgentProposal.status))
    statuses = {row.id: row.status for row in rows}
    assert statuses == {first.json()["id"]: "superseded", newer.json()["id"]: "pending"}

    missing = await client.post(PROPOSALS, headers=key, json=_reply(999_999, "Hi", "run-3-fb"))
    assert missing.status_code == 404
    assert missing.json()["detail"]["params"] == {"reason": "target_missing"}


async def test_a_campaign_is_accepted_only_when_the_admin_confirms_the_broadcast(
    client: AsyncClient, admin_client: AsyncClient, db_session: AsyncSession, auth_user
):
    key = await _key(admin_client, ["proposals:write"])
    filed = await client.post(PROPOSALS, headers=key, json={
        "kind": "campaign",
        "payload": {"user_ids": [auth_user.id], "title": "New fields", "message": "Update the plugin", "link": "/plugin"},
        "rationale": "Three users asked about it",
        "idempotency_key": "campaign-0001",
    })
    assert filed.status_code == 201, filed.text
    proposal_id = filed.json()["id"]

    # The admin opens it in the broadcast form: preview alone sends nothing.
    preview = await admin_client.post("/api/v1/admin/communications/broadcasts/preview", json={
        "audience": "selected",
        "user_ids": [auth_user.id],
        "title": "New fields",
        "message": "Update the plugin",
        "link": "/plugin",
        "agent_proposal_id": proposal_id,
    })
    assert preview.status_code == 201, preview.text
    queue = await admin_client.get(QUEUE)
    assert [item["status"] for item in queue.json()["items"]] == ["pending"]
    assert queue.json()["pending"] == 1

    confirm = await admin_client.post(
        "/api/v1/admin/communications/broadcasts/confirm",
        json={"confirmation_token": preview.json()["confirmation_token"]},
    )
    assert confirm.status_code == 200, confirm.text
    delivered = await db_session.scalar(select(Notification).where(Notification.user_id == auth_user.id))
    assert delivered is not None and delivered.title == "New fields"

    seen = await client.get(f"{PROPOSALS}/{proposal_id}", headers=key)
    assert seen.json()["status"] == "accepted"


async def test_a_reply_accepts_only_its_own_draft_and_advice_is_accepted_by_button(
    client: AsyncClient, admin_client: AsyncClient, db_session: AsyncSession, auth_user
):
    key = await _key(admin_client, ["proposals:write"])
    feedback_id = await _thread(db_session, auth_user)
    other_id = await _thread(db_session, auth_user)
    draft = (await client.post(PROPOSALS, headers=key, json=_reply(feedback_id, "Try 0.3", "reply-0001"))).json()

    # The draft belongs to another thread: the reply is refused, nothing is stored.
    wrong = await admin_client.post(
        f"/api/v1/feedback/{other_id}/admin-reply",
        data={"message": "Try 0.3", "idempotency_key": str(uuid4()), "agent_proposal_id": str(draft["id"])},
    )
    assert wrong.status_code == 400
    assert wrong.json()["detail"]["params"] == {"reason": "target_mismatch"}
    # A reply draft is closed by replying, not by a button.
    button = await admin_client.post(f"{QUEUE}/{draft['id']}/accept", json={})
    assert button.json()["detail"]["params"] == {"reason": "action_required"}

    sent = await admin_client.post(
        f"/api/v1/feedback/{feedback_id}/admin-reply",
        data={"message": "Try 0.3", "idempotency_key": str(uuid4()), "agent_proposal_id": str(draft["id"])},
    )
    assert sent.status_code == 200, sent.text
    assert (await client.get(f"{PROPOSALS}/{draft['id']}", headers=key)).json()["status"] == "accepted"

    advice = (await client.post(PROPOSALS, headers=key, json={
        "kind": "log_issue",
        "payload": {"summary": "Brand page crashes", "fingerprints": ["0123456789abcdef"]},
        "rationale": "Twice in an hour",
        "idempotency_key": "log-issue-01",
    })).json()
    rejected = await admin_client.post(f"{QUEUE}/{advice['id']}/reject", json={"note": "Fixed already"})
    assert rejected.status_code == 200
    mine = (await client.get(f"{PROPOSALS}/{advice['id']}", headers=key)).json()
    assert (mine["status"], mine["review_note"]) == ("rejected", "Fixed already")


async def test_a_key_stops_filing_campaigns_at_its_daily_limit(
    client: AsyncClient, admin_client: AsyncClient, auth_user, monkeypatch
):
    monkeypatch.setattr(agent_proposal_service, "CAMPAIGN_PROPOSALS_PER_DAY", 1)
    key = await _key(admin_client, ["proposals:write"])

    def campaign(n: int) -> dict:
        return {
            "kind": "campaign",
            "payload": {"user_ids": [auth_user.id], "title": "Hi", "message": "News"},
            "rationale": "Test",
            "idempotency_key": f"campaign-limit-{n}",
        }

    assert (await client.post(PROPOSALS, headers=key, json=campaign(1))).status_code == 201
    over = await client.post(PROPOSALS, headers=key, json=campaign(2))
    assert over.status_code == 429
    assert over.json()["detail"] == {"code": "ERR_AGENT_PROPOSAL_LIMIT", "params": {"limit": 1}}


def _png(color: str) -> bytes:
    from io import BytesIO

    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (160, 60))
    ImageDraw.Draw(image).rectangle((10, 10, 149, 49), fill=color)
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def _logo(brand_id: int, name: str, key: str) -> dict:
    import base64

    return {
        "kind": "brand_logo",
        "brand_id": brand_id,
        "payload": {
            "brand_name": name,
            "image_base64": base64.b64encode(_png("#1f4fa0")).decode(),
            "source_url": "https://example.com/logo.png",
        },
        "rationale": "Official site header",
        "idempotency_key": key,
    }


async def test_a_brand_logo_becomes_the_logo_only_when_accepted_and_only_for_that_brand(
    client: AsyncClient, admin_client: AsyncClient, db_session: AsyncSession, tmp_path, monkeypatch
):
    from app.models.brand import Brand
    from app.services import file_service

    monkeypatch.setattr(file_service, "get_upload_root_dir", lambda: tmp_path)
    brand = Brand(name="Acme Filament", slug="acme-filament")
    other = Brand(name="Other Filament", slug="other-filament")
    db_session.add_all([brand, other])
    await db_session.commit()
    brand_id, other_id = brand.id, other.id
    key = await _key(admin_client, ["proposals:write"])

    # The name guards against a renumbered brand getting someone else's logo.
    wrong = await client.post(PROPOSALS, headers=key, json=_logo(brand_id, "Other Filament", "logo-wrong-1"))
    assert wrong.status_code == 422
    assert wrong.json()["detail"]["params"] == {"reason": "brand_name_mismatch"}

    filed = await client.post(PROPOSALS, headers=key, json=_logo(brand_id, "acme filament", "logo-acme-1"))
    assert filed.status_code == 201, filed.text
    assert "image_base64" not in filed.json()["payload"]
    assert (await db_session.scalar(select(Brand.logo_url).where(Brand.id == brand_id))) is None

    queue = (await admin_client.get(QUEUE, params={"kind": "brand_logo"})).json()["items"]
    preview = queue[0]["preview_url"]
    assert (await admin_client.get(preview)).headers["content-type"] == "image/webp"
    assert (await client.get(preview, headers=key)).status_code in (401, 403)

    # A batch accepts what it can and reports the rest.
    reply_id = (await client.post(PROPOSALS, headers=key, json=_reply(
        await _thread(db_session, (await db_session.scalars(select(User))).first()), "Hi", "logo-batch-fb",
    ))).json()["id"]
    batch = await admin_client.post(f"{QUEUE}/accept", json={"ids": [filed.json()["id"], reply_id]})
    assert batch.status_code == 200, batch.text
    assert batch.json()["accepted"] == [filed.json()["id"]]
    assert batch.json()["failed"] == [{"id": reply_id, "code": "ERR_AGENT_PROPOSAL_INVALID"}]

    logos = dict((await db_session.execute(select(Brand.id, Brand.logo_url))).all())
    logo = logos[brand_id]
    assert logo and logo.startswith(f"/uploads/brand_logos/{brand_id}_") and logo.endswith(".webp")
    assert logos[other_id] is None
    assert (tmp_path / logo.removeprefix("/uploads/")).is_file()
    assert (await admin_client.get(preview)).status_code == 404
    assert not list((tmp_path / "brand_logo_internal" / "proposals").glob("*"))
