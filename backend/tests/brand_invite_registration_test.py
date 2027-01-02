"""Registration email proof through an administrator brand invitation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints import auth as auth_endpoints
from app.models.brand_invite import BrandInvite
from app.models.user import User, UserRole
from app.services.legal_acceptance_service import (
    CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    CURRENT_PRIVACY_POLICY_VERSION,
    CURRENT_TERMS_VERSION,
)


def _registration(email: str, username: str, *, token: str | None = None) -> dict:
    payload = {
        "email": email,
        "username": username,
        "password": "password123",
        "role": "user",
        "terms_accepted": True,
        "personal_data_consent": True,
        "terms_version": CURRENT_TERMS_VERSION,
        "personal_data_consent_version": CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        "privacy_policy_version": CURRENT_PRIVACY_POLICY_VERSION,
        "legal_language": "en",
    }
    if token is not None:
        payload["brand_invite_token"] = token
    return payload


def _prepare_registration(monkeypatch) -> list[dict]:
    """Keep the API path while replacing DNS, captcha, and mail side effects."""
    letters: list[dict] = []

    async def accept_email_domain(_email: str) -> None:
        return None

    monkeypatch.setattr(auth_endpoints, "validate_email_domain", accept_email_domain)
    monkeypatch.setattr(auth_endpoints, "registration_captcha_provider", lambda _region: "none")
    monkeypatch.setattr(
        auth_endpoints,
        "_send_verification_letter",
        lambda **kwargs: letters.append(kwargs),
    )
    return letters


async def _invite(
    db: AsyncSession,
    admin: User,
    *,
    token: str,
    email: str,
    purpose: str = "platform",
    send_status: str = "sent",
    pre_verified: bool = True,
    expires_at: datetime | None = None,
    sent_at: datetime | None = None,
    accepted_at: datetime | None = None,
    revoked_at: datetime | None = None,
    registration_verified_at: datetime | None = None,
) -> BrandInvite:
    now = datetime.now(timezone.utc)
    invite = BrandInvite(
        token=token,
        email=email.strip().casefold(),
        brand_name="Invitation Test Brand",
        purpose=purpose,
        pre_verified=pre_verified,
        send_status=send_status,
        sent_at=sent_at if sent_at is not None else (now if send_status == "sent" else None),
        invited_by_id=admin.id,
        expires_at=expires_at if expires_at is not None else now + timedelta(days=7),
        accepted_at=accepted_at,
        revoked_at=revoked_at,
        registration_verified_at=registration_verified_at,
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return invite


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["platform", "representative"], ids=["platform", "legacy"])
async def test_sent_admin_invite_verifies_only_mailbox_until_accept(
    client: AsyncClient,
    db_session: AsyncSession,
    admin_user: User,
    monkeypatch,
    purpose: str,
):
    letters = _prepare_registration(monkeypatch)
    invite = await _invite(
        db_session,
        admin_user,
        token=f"registration-{purpose}",
        email="New.Owner@company.example",
        purpose=purpose,
    )

    public = await client.get(f"/api/v1/brand-invites/{invite.token}")
    assert public.status_code == 200 and public.json()["valid"] is True
    assert public.json()["can_verify_registration"] is True
    await db_session.refresh(invite)
    assert invite.registration_verified_at is None

    created = await client.post(
        "/api/v1/auth/register",
        json=_registration("new.owner@company.example", f"new_owner_{purpose}", token=invite.token),
    )
    assert created.status_code == 201, created.text
    assert letters == []

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {created.json()['access_token']}"},
    )
    assert me.status_code == 200, me.text
    assert me.json()["email_verified"] is True
    assert me.json()["role"] == UserRole.USER.value
    assert me.json()["brand_id"] is None

    await db_session.refresh(invite)
    assert invite.registration_verified_at is not None
    public = await client.get(f"/api/v1/brand-invites/{invite.token}")
    assert public.json()["valid"] is True
    assert public.json()["can_verify_registration"] is False
    accepted = await client.post(
        f"/api/v1/brand-invites/{invite.token}/accept",
        headers={"Authorization": f"Bearer {created.json()['access_token']}"},
        json={},
    )
    assert accepted.status_code == 200, accepted.text
    me_after = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {created.json()['access_token']}"},
    )
    assert me_after.status_code == 200
    assert me_after.json()["brand_id"] == accepted.json()["brand_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "email"),
    [
        ("expired", "expired@example.com"),
        ("revoked", "revoked@example.com"),
        ("accepted", "accepted@example.com"),
        ("other_gmail", "someone.else@gmail.com"),
        ("not_found", "missing@example.com"),
    ],
)
async def test_invalid_or_mismatched_invite_does_not_create_account(
    client: AsyncClient,
    db_session: AsyncSession,
    admin_user: User,
    monkeypatch,
    state: str,
    email: str,
):
    _prepare_registration(monkeypatch)
    token = f"registration-{state}"
    if state != "not_found":
        now = datetime.now(timezone.utc)
        invite_email = "invited.person@gmail.com" if state == "other_gmail" else email
        await _invite(
            db_session,
            admin_user,
            token=token,
            email=invite_email,
            expires_at=now - timedelta(minutes=1) if state == "expired" else None,
            revoked_at=now if state == "revoked" else None,
            accepted_at=now if state == "accepted" else None,
        )

    response = await client.post(
        "/api/v1/auth/register",
        json=_registration(email, f"blocked_{state}", token=token),
    )
    assert response.status_code == 400
    assert await db_session.scalar(select(User.id).where(User.email == email)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "state",
        "email",
        "purpose",
        "send_status",
        "pre_verified",
        "registration_verified_at",
        "with_token",
    ),
    [
        ("other_corporate", "colleague@company.example", "platform", "sent", True, None, True),
        ("failed_delivery", "failed@example.com", "platform", "failed", True, None, True),
        ("team_invite", "team@example.com", "team", "sent", True, None, True),
        ("territory_invite", "territory@example.com", "territory", "sent", True, None, True),
        ("not_preverified", "community@example.com", "platform", "sent", False, None, True),
        ("used_confirmation", "used@example.com", "platform", "sent", True, "now", True),
        ("ordinary_registration", "ordinary@example.com", "platform", "sent", True, None, False),
    ],
)
async def test_other_proofs_and_regular_registration_do_not_auto_verify(
    client: AsyncClient,
    db_session: AsyncSession,
    admin_user: User,
    monkeypatch,
    state: str,
    email: str,
    purpose: str,
    send_status: str,
    pre_verified: bool,
    registration_verified_at: str | None,
    with_token: bool,
):
    letters = _prepare_registration(monkeypatch)
    token = f"registration-{state}"
    if with_token:
        used_at = datetime.now(timezone.utc) if registration_verified_at == "now" else None
        invited_email = "owner@company.example" if state == "other_corporate" else email
        invite = await _invite(
            db_session,
            admin_user,
            token=token,
            email=invited_email,
            purpose=purpose,
            send_status=send_status,
            pre_verified=pre_verified,
            registration_verified_at=used_at,
        )
        original_timestamp = invite.registration_verified_at

    response = await client.post(
        "/api/v1/auth/register",
        json=_registration(email, f"unverified_{state}", token=token if with_token else None),
    )
    assert response.status_code == 201, response.text
    user = await db_session.scalar(select(User).where(User.email == email))
    assert user is not None and user.email_verified is False
    assert len(letters) == 1
    if with_token and registration_verified_at == "now":
        await db_session.refresh(invite)
        assert invite.registration_verified_at == original_timestamp


@pytest.mark.asyncio
async def test_failed_registration_does_not_spend_invited_mailbox_proof(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, monkeypatch
):
    letters = _prepare_registration(monkeypatch)
    invite = await _invite(
        db_session, admin_user, token="retry-registration", email="test.invited@gmail.com"
    )
    payload = _registration(invite.email, "retry_invited", token=invite.token)

    async def fail_after_flush(**_kwargs):
        raise RuntimeError("Simulated registration failure")

    with monkeypatch.context() as patch:
        patch.setattr(auth_endpoints, "record_current_legal_acceptance", fail_after_flush)
        failed = await client.post("/api/v1/auth/register", json=payload)
        assert failed.status_code == 500
    await db_session.refresh(invite)
    assert invite.registration_verified_at is None

    retry = await client.post("/api/v1/auth/register", json=payload)
    assert retry.status_code == 201
    user = await db_session.scalar(select(User).where(User.email == payload["email"]))
    assert user is not None and user.email_verified is True
    assert letters == []
