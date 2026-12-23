"""Tests for the brand invitation flow."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.organization import OrganizationMemberRole, OrganizationMembership
from app.services import qr_service
from app.services.email_service import EmailSendResult


@pytest.mark.asyncio
async def test_brand_invite_flow(admin_client: AsyncClient):
    """Admin issues an invite, accepts it, a verified brand is created, token burns.

    Uses a single client because admin_client/auth_client share one underlying
    client object and would clobber each other's auth header.
    """
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "admin_user@example.com", "brand_name": "Inv Brand", "expires_days": 7},
    )
    assert created.status_code == 201
    token = created.json()["token"]
    assert created.json()["invite_url"].endswith(token)

    public = await admin_client.get(f"/api/v1/brand-invites/{token}")
    assert public.status_code == 200
    assert public.json()["valid"] is True
    assert public.json()["brand_name"] == "Inv Brand"
    assert public.json()["email"] == "a*********@example.com"

    accept = await admin_client.post(
        f"/api/v1/brand-invites/{token}/accept", json={"brand_name": "Tampered Brand"}
    )
    assert accept.status_code == 200
    assert accept.json()["brand_name"] == "Inv Brand"
    assert accept.json()["brand_id"] > 0
    assert accept.json()["organization_id"] > 0
    assert accept.json()["member_role"] == "owner"

    # Token is consumed for other users, while the same recipient can safely
    # retry after a dropped HTTP response without creating duplicate ownership.
    public_after = await admin_client.get(f"/api/v1/brand-invites/{token}")
    assert public_after.json()["valid"] is False

    again = await admin_client.post(
        f"/api/v1/brand-invites/{token}/accept", json={"brand_name": "Inv Brand"}
    )
    assert again.status_code == 200
    assert again.json()["brand_id"] == accept.json()["brand_id"]


@pytest.mark.asyncio
async def test_brand_invite_requires_admin(auth_client: AsyncClient):
    """A non-admin cannot create invites."""
    resp = await auth_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "x@example.com", "brand_name": "Example"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_brand_invite_batch_requires_preview_and_is_idempotent(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    from app.api.v1.endpoints import brand_invites as invite_endpoints
    from app.models.brand_invite import BrandInvite

    async def fake_validate_domain(email: str) -> dict | None:
        domain = email.rpartition("@")[2]
        if domain == "nomail-domain.com":
            return {"code": "ERR_DOMAIN_NO_MAIL", "params": {"domain": domain}}
        if domain == "gmial.com":
            return {"code": "ERR_EMAIL_DOMAIN_TYPO", "params": {"domain": "gmail.com"}}
        return None

    def fake_send(**kwargs) -> EmailSendResult:
        recipient = str(kwargs["to"]).replace("@", "-")
        return EmailSendResult(sent=True, provider_message_id=f"msg-{recipient}")

    monkeypatch.setattr(invite_endpoints, "validate_email_domain", fake_validate_domain)
    monkeypatch.setattr(invite_endpoints, "send_brand_invite_email", fake_send)

    brand = Brand(name="Batch Brand", slug="batch-brand", active=True, verified=False)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    preview_payload = {
        "recipients": (
            "First@Example.com; first@example.com\n"
            "invalid-address second@nomail-domain.com third@gmial.com"
        ),
        "target_type": "existing",
        "brand_id": brand.id,
        "sender_profile": "partnerships",
    }
    preview = await admin_client.post(
        "/api/v1/admin/brand-invites/batch/preview",
        json=preview_payload,
    )
    assert preview.status_code == 200
    preview_data = preview.json()
    assert preview_data["normalized_emails"] == [
        "first@example.com",
        "second@nomail-domain.com",
        "third@gmial.com",
    ]
    assert preview_data["send_emails"] == ["first@example.com"]
    assert preview_data["duplicates"] == ["first@example.com"]
    assert {item["code"] for item in preview_data["invalid"]} == {
        "invalid_format",
        "domain_no_mail",
        "domain_typo",
    }
    assert preview_data["confirmation_token"]

    send_payload = {
        "emails": preview_data["send_emails"],
        "confirmation_token": preview_data["confirmation_token"],
        "target_type": "existing",
        "brand_id": brand.id,
        "sender_profile": "partnerships",
    }
    sent = await admin_client.post("/api/v1/admin/brand-invites/batch", json=send_payload)
    assert sent.status_code == 201
    assert sent.json()["replayed"] is False
    assert [item["email"] for item in sent.json()["invites"]] == ["first@example.com"]

    replay = await admin_client.post("/api/v1/admin/brand-invites/batch", json=send_payload)
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    assert replay.json()["batch_id"] == sent.json()["batch_id"]
    stored_invites = list(
        (
            await db_session.scalars(
                select(BrandInvite).where(BrandInvite.batch_id == sent.json()["batch_id"])
            )
        ).all()
    )
    assert len(stored_invites) == 1

    preview_again = await admin_client.post(
        "/api/v1/admin/brand-invites/batch/preview",
        json={**preview_payload, "recipients": "first@example.com"},
    )
    assert preview_again.status_code == 200
    assert preview_again.json()["already_invited"] == ["first@example.com"]
    assert preview_again.json()["send_emails"] == []
    assert preview_again.json()["confirmation_token"] is None


@pytest.mark.asyncio
async def test_brand_invite_batch_confirmation_rejects_changed_payload(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    from app.api.v1.endpoints import brand_invites as invite_endpoints

    async def valid_domain(email: str) -> None:
        return None

    monkeypatch.setattr(invite_endpoints, "validate_email_domain", valid_domain)
    brand = Brand(name="Signed Batch", slug="signed-batch", active=True, verified=False)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    preview = await admin_client.post(
        "/api/v1/admin/brand-invites/batch/preview",
        json={
            "recipients": "one@example.com",
            "target_type": "existing",
            "brand_id": brand.id,
        },
    )
    assert preview.status_code == 200

    changed = await admin_client.post(
        "/api/v1/admin/brand-invites/batch",
        json={
            "emails": ["another@example.com"],
            "confirmation_token": preview.json()["confirmation_token"],
            "target_type": "existing",
            "brand_id": brand.id,
        },
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "ERR_BRAND_INVITE_BATCH_CONFIRMATION_INVALID"


@pytest.mark.asyncio
async def test_brand_invite_transliterates_cyrillic_brand_slug(admin_client: AsyncClient):
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "admin_user@example.com", "brand_name": "НИТ", "expires_days": 7},
    )
    assert created.status_code == 201

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept",
        json={"brand_name": "НИТ"},
    )
    assert accepted.status_code == 200

    brand = await admin_client.get(f"/api/v1/brands/{accepted.json()['brand_id']}")
    assert brand.status_code == 200
    assert brand.json()["slug"] == "nit"


@pytest.mark.asyncio
async def test_existing_brand_invite_backfills_qr_codes(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    """Claiming a community brand makes its existing filament cards package-ready."""
    monkeypatch.setattr(qr_service, "save_qr_code_image", lambda *args, **kwargs: [])
    brand = Brand(
        name="Community Brand",
        slug="community-brand-invite",
        active=True,
        verified=False,
    )
    db_session.add(brand)
    await db_session.flush()
    filament = Filament(
        brand_id=brand.id,
        name="Community PLA",
        slug="community-pla-invite",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()

    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={
            "email": "admin_user@example.com",
            "target_type": "existing",
            "brand_id": brand.id,
        },
    )
    assert created.status_code == 201

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept",
        json={},
    )
    assert accepted.status_code == 200
    assert accepted.json()["brand_id"] == brand.id

    await db_session.refresh(brand)
    qr_code = await db_session.scalar(
        select(Filament.qr_code).where(Filament.id == filament.id)
    )
    assert brand.verified is True
    assert qr_code

    membership = await db_session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == accepted.json()["organization_id"],
        )
    )
    assert membership is not None
    assert membership.role == OrganizationMemberRole.OWNER
    assert membership.all_brands is True


@pytest.mark.asyncio
async def test_brand_invite_accepts_another_account_on_same_domain(admin_client: AsyncClient):
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "representative@example.com", "brand_name": "Domain Brand"},
    )
    assert created.status_code == 201

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept",
        json={},
    )

    assert accepted.status_code == 200
    assert accepted.json()["brand_name"] == "Domain Brand"


@pytest.mark.asyncio
async def test_brand_invite_rejects_account_from_another_domain(admin_client: AsyncClient):
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "representative@brand.example", "brand_name": "Bound Brand"},
    )
    assert created.status_code == 201

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept",
        json={},
    )

    assert accepted.status_code == 403
    assert accepted.json()["detail"]["code"] == "ERR_BRAND_INVITE_EMAIL_MISMATCH"


@pytest.mark.asyncio
async def test_first_representative_can_correct_community_brand_name_once(
    admin_client: AsyncClient,
    auth_user,
    db_session: AsyncSession,
    monkeypatch,
):
    """A claimed community page keeps its data and permits one official spelling correction."""
    monkeypatch.setattr(qr_service, "save_qr_code_image", lambda *args, **kwargs: [])
    brand = Brand(
        name="PLastiq",
        slug="plastiq-community",
        active=True,
        verified=False,
    )
    db_session.add(brand)
    await db_session.flush()
    filament = Filament(
        brand_id=brand.id,
        name="PLA Community",
        slug="plastiq-pla-community",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    db_session.add(
        Brand(
            name="Existing Official Name",
            slug="existing-official-name",
            active=True,
            verified=True,
        )
    )
    await db_session.commit()

    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={
            "email": auth_user.email,
            "target_type": "existing",
            "brand_id": brand.id,
        },
    )
    assert created.status_code == 201

    admin_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': auth_user.email})}"
    )
    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept",
        json={},
    )
    assert accepted.status_code == 200

    duplicate_name = await admin_client.patch(
        f"/api/v1/brands/{brand.id}",
        json={"name": "Existing Official Name"},
    )
    assert duplicate_name.status_code == 409
    assert duplicate_name.json()["detail"]["code"] == "ERR_BRAND_NAME_EXISTS"
    assert duplicate_name.json()["detail"]["params"]["name"] == "Existing Official Name"

    corrected = await admin_client.patch(
        f"/api/v1/brands/{brand.id}",
        json={"name": "PlastiQ"},
    )
    assert corrected.status_code == 200
    assert corrected.json()["name"] == "PlastiQ"
    assert corrected.json()["slug"] == "plastiq-community"
    assert corrected.json()["name_correction_available"] is False

    filament_after = await db_session.get(Filament, filament.id)
    assert filament_after is not None
    assert filament_after.brand_id == brand.id

    second_correction = await admin_client.patch(
        f"/api/v1/brands/{brand.id}",
        json={"name": "PlastiQ Official"},
    )
    assert second_correction.status_code == 409
    assert second_correction.json()["detail"]["code"] == "ERR_BRAND_NAME_CORRECTION_USED"


@pytest.mark.asyncio
async def test_brand_invite_unknown_token(admin_client: AsyncClient):
    """An unknown token reports invalid, not a server error."""
    resp = await admin_client.get("/api/v1/brand-invites/nope-nope-nope")
    assert resp.status_code == 200
    assert resp.json()["valid"] is False


async def _make_user(
    db: AsyncSession, email: str, username: str, *, email_verified: bool = True
):
    from app.models.user import User
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    user = User(
        email=email,
        username=username,
        password_hash="$2b$12$test",
        active=True,
        email_verified=email_verified,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db.add(user)
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_public_domain_invite_requires_the_exact_address(
    admin_client: AsyncClient, db_session: AsyncSession
):
    """On a public mail host the domain proves nothing, so only the invited
    address may accept — otherwise anyone holding the link takes the brand."""
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "invited@gmail.com", "brand_name": "Public Domain Brand"},
    )
    assert created.status_code == 201

    await _make_user(db_session, "bystander@gmail.com", "bystander")
    admin_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': 'bystander@gmail.com'})}"
    )

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept", json={}
    )

    assert accepted.status_code == 403
    assert accepted.json()["detail"]["code"] == "ERR_BRAND_INVITE_EMAIL_MISMATCH"


@pytest.mark.asyncio
async def test_an_unproved_company_address_does_not_open_the_brand(
    admin_client: AsyncClient, db_session: AsyncSession
):
    """Anyone can type a company address at sign-up. With a forwarded link that
    must not be enough to become the brand's representative."""
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "sales@corporate.example", "brand_name": "Guarded Brand"},
    )
    assert created.status_code == 201

    await _make_user(db_session, "made-up@corporate.example", "madeup", email_verified=False)
    admin_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': 'made-up@corporate.example'})}"
    )

    refused = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept", json={}
    )

    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "ERR_EMAIL_NOT_VERIFIED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("letter_sent", "expected"),
    [(True, 200), (False, 403)],
    ids=["link-came-by-letter", "link-passed-by-hand"],
)
async def test_a_newcomer_with_the_invited_address_needs_no_second_letter(
    admin_client: AsyncClient, db_session: AsyncSession, monkeypatch, letter_sent, expected
):
    """The invite reached this mailbox, so a brand that signs up from it gets in at
    once. A link copied by hand has proved nothing about the address."""
    from app.api.v1.endpoints import brand_invites as invite_endpoints

    monkeypatch.setattr(qr_service, "save_qr_code_image", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        invite_endpoints,
        "send_brand_invite_email",
        lambda **_: EmailSendResult(sent=letter_sent, provider_message_id=None),
    )
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "sales@newcomer.example", "brand_name": "Newcomer Brand"},
    )
    assert created.status_code == 201

    await _make_user(db_session, "sales@newcomer.example", "newcomer", email_verified=False)
    admin_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': 'sales@newcomer.example'})}"
    )

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept", json={}
    )

    assert accepted.status_code == expected


@pytest.mark.asyncio
async def test_corporate_domain_invite_still_accepts_a_colleague(
    admin_client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    """A colleague on the company domain must keep working: that is the point
    of matching by domain, and the public-host rule must not break it."""
    monkeypatch.setattr(qr_service, "save_qr_code_image", lambda *args, **kwargs: [])
    created = await admin_client.post(
        "/api/v1/admin/brand-invites",
        json={"email": "sales@corporate.example", "brand_name": "Corporate Brand"},
    )
    assert created.status_code == 201

    await _make_user(db_session, "ivan@corporate.example", "ivancorp")
    admin_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': 'ivan@corporate.example'})}"
    )

    accepted = await admin_client.post(
        f"/api/v1/brand-invites/{created.json()['token']}/accept", json={}
    )

    assert accepted.status_code == 200
    assert accepted.json()["brand_name"] == "Corporate Brand"
