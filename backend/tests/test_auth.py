"""Tests for authentication endpoints."""

import threading
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.brand import Brand
from app.models.email_communication import EmailMessage, EmailThread
from app.models.preset import Preset, PresetModerationStatus
from app.models.user import User
from app.models.user_legal_acceptance import UserLegalAcceptance
from app.services.legal_acceptance_service import (
    CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    CURRENT_PRIVACY_POLICY_VERSION,
    CURRENT_TERMS_VERSION,
    LEGAL_UPDATE_EFFECTIVE_DATE,
    LEGAL_UPDATE_NOTE,
)
from app.services.oauth_service import get_google_auth_url
from app.services.organization_access import grant_brand_owner_membership
from tests.conftest import registration_payload

LEGAL_REGISTRATION_FIELDS = {
    "terms_accepted": True,
    "personal_data_consent": True,
    "terms_version": CURRENT_TERMS_VERSION,
    "personal_data_consent_version": CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    "privacy_policy_version": CURRENT_PRIVACY_POLICY_VERSION,
    "legal_language": "en",
}


def test_google_oauth_url_is_disabled_by_operational_flag(monkeypatch) -> None:
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", False)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-id")

    assert get_google_auth_url("state-token") is None


def test_google_oauth_requests_only_basic_identity_without_offline_access(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-id")

    url = get_google_auth_url("state-token")

    assert url is not None
    query = parse_qs(urlparse(url).query)
    assert set(query["scope"][0].split()) == {"openid", "email", "profile"}
    assert "access_type" not in query


@pytest.mark.asyncio
async def test_oauth_uses_the_same_configured_public_host_for_callback(
    client: AsyncClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_ID", "yandex-id")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_SECRET", "yandex-secret")

    response = await client.get(
        "/api/v1/auth/oauth/yandex/url",
        headers={"Host": "filamenthub.club"},
    )

    assert response.status_code == 200
    query = parse_qs(urlparse(response.json()["url"]).query)
    assert query["redirect_uri"] == ["https://filamenthub.club/oauth/callback/yandex"]


@pytest.mark.asyncio
async def test_oauth_ignores_client_supplied_forwarded_host(
    client: AsyncClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_ID", "yandex-id")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_SECRET", "yandex-secret")

    response = await client.get(
        "/api/v1/auth/oauth/yandex/url",
        headers={
            "Host": "filamenthub.club",
            "X-Forwarded-Host": "attacker.example",
        },
    )

    assert response.status_code == 200
    query = parse_qs(urlparse(response.json()["url"]).query)
    assert query["redirect_uri"] == ["https://filamenthub.club/oauth/callback/yandex"]


@pytest.mark.asyncio
async def test_auth_methods_are_server_authoritative(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "google-secret")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_ID", "yandex-id")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_SECRET", "yandex-secret")
    monkeypatch.setattr(settings, "RECAPTCHA_SECRET_KEY", "recaptcha-secret")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", True)

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_ru")
    ru_response = await client.get("/api/v1/auth/methods")
    assert ru_response.status_code == 200
    assert ru_response.headers["Cache-Control"] == "private, no-store"
    assert ru_response.json() == {
        "access_region": "ru",
        "local_login": True,
        "local_registration": True,
        "oauth_providers": ["yandex"],
        "registration_captcha": None,
    }

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    intl_response = await client.get("/api/v1/auth/methods")
    assert intl_response.status_code == 200
    assert intl_response.json() == {
        "access_region": "intl",
        "local_login": True,
        "local_registration": True,
        "oauth_providers": ["google", "yandex"],
        "registration_captcha": "recaptcha",
    }

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "geoip")
    monkeypatch.setattr(settings, "GEOIP_COUNTRY_DB_PATH", "missing-country.mmdb")
    unknown_response = await client.get("/api/v1/auth/methods")
    assert unknown_response.status_code == 200
    assert unknown_response.json() == {
        "access_region": "unknown",
        "local_login": True,
        "local_registration": True,
        "oauth_providers": ["yandex"],
        "registration_captcha": None,
    }


@pytest.mark.asyncio
async def test_oauth_provider_policy_is_enforced_on_direct_api_calls(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "google-secret")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_ID", "yandex-id")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_SECRET", "yandex-secret")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", True)

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_ru")
    blocked_google = await client.get("/api/v1/auth/oauth/google/url")
    assert blocked_google.status_code == 403
    assert blocked_google.json()["detail"] == {
        "code": "ERR_OAUTH_PROVIDER_NOT_AVAILABLE",
        "params": {"provider": "google"},
    }

    blocked_google_callback = await client.post(
        "/api/v1/auth/oauth/google/callback",
        json={"code": "unused", "state": "unused"},
    )
    assert blocked_google_callback.status_code == 403
    assert blocked_google_callback.json()["detail"]["code"] == ("ERR_OAUTH_PROVIDER_NOT_AVAILABLE")

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    allowed_yandex = await client.get("/api/v1/auth/oauth/yandex/url")
    assert allowed_yandex.status_code == 200


@pytest.mark.asyncio
async def test_intl_google_services_flag_disables_google_and_recaptcha(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", False)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "google-secret")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_ID", "yandex-id")
    monkeypatch.setattr(settings, "YANDEX_CLIENT_SECRET", "yandex-secret")
    monkeypatch.setattr(settings, "RECAPTCHA_SECRET_KEY", "recaptcha-secret")

    methods = await client.get("/api/v1/auth/methods")
    assert methods.status_code == 200
    assert methods.json() == {
        "access_region": "intl",
        "local_login": True,
        "local_registration": True,
        "oauth_providers": ["yandex"],
        "registration_captcha": None,
    }

    blocked_google = await client.get("/api/v1/auth/oauth/google/url")
    assert blocked_google.status_code == 403
    assert blocked_google.json()["detail"] == {
        "code": "ERR_OAUTH_PROVIDER_NOT_AVAILABLE",
        "params": {"provider": "google"},
    }

    blocked_google_callback = await client.post(
        "/api/v1/auth/oauth/google/callback",
        json={"code": "unused", "state": "unused"},
    )
    assert blocked_google_callback.status_code == 403
    assert blocked_google_callback.json()["detail"]["code"] == ("ERR_OAUTH_PROVIDER_NOT_AVAILABLE")


@pytest.mark.asyncio
async def test_intl_registration_skips_recaptcha_when_google_services_are_disabled(
    client: AsyncClient,
    monkeypatch,
):
    from app.core import utils as core_utils

    calls = 0

    async def rejected_recaptcha(token: str, remote_ip: str | None = None) -> bool:
        nonlocal calls
        calls += 1
        return False

    monkeypatch.setattr(core_utils, "verify_recaptcha", rejected_recaptcha)
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", False)
    monkeypatch.setattr(settings, "RECAPTCHA_SECRET_KEY", "recaptcha-secret")

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "intl-no-google@example.com",
            "username": "intl_no_google",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )

    assert response.status_code == 201
    assert calls == 0


@pytest.mark.asyncio
async def test_ru_registration_never_invokes_google_recaptcha(
    client: AsyncClient,
    monkeypatch,
):
    from app.core import utils as core_utils

    calls = 0

    async def rejected_recaptcha(token: str, remote_ip: str | None = None) -> bool:
        nonlocal calls
        calls += 1
        return False

    monkeypatch.setattr(core_utils, "verify_recaptcha", rejected_recaptcha)
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_ru")
    monkeypatch.setattr(settings, "RECAPTCHA_SECRET_KEY", "recaptcha-secret")

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "ru-no-recaptcha@example.com",
            "username": "ru_no_recaptcha",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )

    assert response.status_code == 201
    assert calls == 0


@pytest.mark.asyncio
async def test_legal_requirements_are_public_and_versioned(
    client: AsyncClient,
    monkeypatch,
):
    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    response = await client.get("/api/v1/auth/legal-requirements")

    assert response.status_code == 200
    assert response.json() == {
        "legal_pack": "intl",
        "edition_id": "global-2026-08-01",
        "terms_version": CURRENT_TERMS_VERSION,
        "personal_data_consent_version": CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        "privacy_policy_version": CURRENT_PRIVACY_POLICY_VERSION,
        "terms_url": "/user-agreement?pack=intl&edition=global-2026-08-01",
        "personal_data_consent_url": ("/personal-data-consent?pack=intl&edition=global-2026-08-01"),
        "privacy_policy_url": ("/privacy-policy?pack=intl&edition=global-2026-08-01"),
        "legal_update_effective_date": LEGAL_UPDATE_EFFECTIVE_DATE.isoformat(),
        "legal_update_note": LEGAL_UPDATE_NOTE,
    }


@pytest.mark.asyncio
async def test_legal_document_is_public_and_pinned_to_an_edition(client: AsyncClient):
    response = await client.get(
        "/api/v1/auth/legal-documents/terms",
        params={
            "language": "ru",
            "pack": "ru",
            "edition": "global-2026-08-01",
        },
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    body = response.json()
    assert body["legal_pack"] == "ru"
    assert body["edition_id"] == "global-2026-08-01"
    assert body["document_type"] == "terms"
    assert body["language"] == "ru"
    assert body["title"] == "Пользовательское соглашение"
    assert body["revision_label"] == "Редакция от 1 августа 2026 года"
    assert "## 1. Предмет Соглашения" in body["markdown"]


@pytest.mark.asyncio
async def test_registration_requires_separate_current_legal_acceptance(
    client: AsyncClient,
):
    base = {
        "email": "legal-required@example.com",
        "username": "legal_required",
        "password": "testpassword123",
        "role": "user",
    }

    missing = await client.post("/api/v1/auth/register", json=base)
    assert missing.status_code == 422

    stale = await client.post(
        "/api/v1/auth/register",
        json={
            **base,
            **LEGAL_REGISTRATION_FIELDS,
            "terms_version": "stale",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "ERR_LEGAL_DOCUMENT_VERSION_MISMATCH"

    stale_privacy = await client.post(
        "/api/v1/auth/register",
        json={
            **base,
            **LEGAL_REGISTRATION_FIELDS,
            "privacy_policy_version": "stale",
        },
    )
    assert stale_privacy.status_code == 409
    assert stale_privacy.json()["detail"]["code"] == "ERR_LEGAL_DOCUMENT_VERSION_MISMATCH"


@pytest.mark.asyncio
async def test_registration_records_separate_legal_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "legal-evidence@example.com",
            "username": "legal_evidence",
            "password": "testpassword123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )

    assert response.status_code == 201
    assert response.json()["legal_onboarding_required"] is False
    user = (
        await db_session.execute(select(User).where(User.email == "legal-evidence@example.com"))
    ).scalar_one()
    rows = (
        (
            await db_session.execute(
                select(UserLegalAcceptance)
                .where(UserLegalAcceptance.user_id == user.id)
                .order_by(UserLegalAcceptance.document_type)
            )
        )
        .scalars()
        .all()
    )
    assert [row.document_type for row in rows] == [
        "personal_data_consent",
        "terms",
    ]
    assert {row.acceptance_source for row in rows} == {"registration"}
    assert {row.language for row in rows} == {"en"}
    assert {row.related_privacy_policy_version for row in rows} == {CURRENT_PRIVACY_POLICY_VERSION}
    assert user.privacy_policy_version_presented == CURRENT_PRIVACY_POLICY_VERSION


@pytest.mark.asyncio
async def test_existing_or_oauth_user_must_accept_before_private_features(
    client: AsyncClient,
    db_session: AsyncSession,
):
    from app.core.security import create_access_token

    user = User(
        email="legal-onboarding@example.com",
        username="legal_onboarding",
        oauth_provider="google",
        oauth_provider_id="google-legal-1",
        active=True,
        email_verified=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    token = create_access_token({"sub": user.email, "user_id": user.id})
    headers = {"Authorization": f"Bearer {token}"}

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["legal_onboarding_required"] is True

    blocked = await client.post(
        "/api/v1/auth/plugin-session",
        json={},
        headers=headers,
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "ERR_LEGAL_ACCEPTANCE_REQUIRED"

    legacy_dependency_blocked = await client.get(
        "/api/v1/filament-reviews/my",
        headers=headers,
    )
    assert legacy_dependency_blocked.status_code == 403
    assert legacy_dependency_blocked.json()["detail"]["code"] == "ERR_LEGAL_ACCEPTANCE_REQUIRED"

    stale = await client.post(
        "/api/v1/auth/legal-acceptance",
        headers=headers,
        json={
            **LEGAL_REGISTRATION_FIELDS,
            "terms_version": "stale",
        },
    )
    assert stale.status_code == 409

    accepted = await client.post(
        "/api/v1/auth/legal-acceptance",
        headers=headers,
        json=LEGAL_REGISTRATION_FIELDS,
    )
    assert accepted.status_code == 200
    assert accepted.json()["legal_onboarding_required"] is False

    repeated = await client.post(
        "/api/v1/auth/legal-acceptance",
        headers=headers,
        json=LEGAL_REGISTRATION_FIELDS,
    )
    assert repeated.status_code == 200
    rows = (
        (
            await db_session.execute(
                select(UserLegalAcceptance).where(UserLegalAcceptance.user_id == user.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2

    unlocked = await client.post(
        "/api/v1/auth/plugin-session",
        json={},
        headers=headers,
    )
    assert unlocked.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stale_field", "required_type", "acceptance_field", "existing_type"),
    [
        (
            "terms_version_accepted",
            "terms",
            "terms_accepted",
            "personal_data_consent",
        ),
        (
            "personal_data_consent_version",
            "personal_data_consent",
            "personal_data_consent",
            "terms",
        ),
    ],
)
async def test_reacceptance_only_requires_the_changed_document(
    client: AsyncClient,
    db_session: AsyncSession,
    stale_field: str,
    required_type: str,
    acceptance_field: str,
    existing_type: str,
):
    from app.core.security import create_access_token

    suffix = "terms" if required_type == "terms" else "consent"
    user = User(
        email=f"granular-{suffix}@example.com",
        username=f"granular_{suffix}",
        active=True,
        email_verified=True,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        privacy_policy_version_presented=CURRENT_PRIVACY_POLICY_VERSION,
        legal_document_pack="intl",
        legal_acceptance_language="en",
    )
    setattr(user, stale_field, "stale")
    db_session.add(user)
    await db_session.flush()
    existing_version = (
        CURRENT_TERMS_VERSION if existing_type == "terms" else CURRENT_PERSONAL_DATA_CONSENT_VERSION
    )
    db_session.add(
        UserLegalAcceptance(
            user_id=user.id,
            document_type=existing_type,
            document_version=existing_version,
            related_privacy_policy_version=CURRENT_PRIVACY_POLICY_VERSION,
            legal_document_pack="intl",
            acceptance_source="previous_onboarding",
            language="en",
        )
    )
    await db_session.commit()
    await db_session.refresh(user)

    token = create_access_token({"sub": user.email, "user_id": user.id})
    headers = {"Authorization": f"Bearer {token}"}
    me = await client.get("/api/v1/auth/me", headers=headers)

    assert me.status_code == 200
    assert me.json()["required_legal_acceptances"] == [required_type]

    version_fields = {
        key: value
        for key, value in LEGAL_REGISTRATION_FIELDS.items()
        if key not in {"terms_accepted", "personal_data_consent"}
    }
    missing = await client.post(
        "/api/v1/auth/legal-acceptance",
        headers=headers,
        json=version_fields,
    )
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "ERR_LEGAL_ACCEPTANCE_REQUIRED"

    accepted = await client.post(
        "/api/v1/auth/legal-acceptance",
        headers=headers,
        json={**version_fields, acceptance_field: True},
    )
    assert accepted.status_code == 200
    assert accepted.json()["legal_onboarding_required"] is False
    assert accepted.json()["required_legal_acceptances"] == []

    rows = (
        (
            await db_session.execute(
                select(UserLegalAcceptance).where(UserLegalAcceptance.user_id == user.id)
            )
        )
        .scalars()
        .all()
    )
    assert {row.document_type for row in rows} == {
        "terms",
        "personal_data_consent",
    }


@pytest.mark.asyncio
async def test_register_user(client: AsyncClient):
    """Test user registration."""
    user_data = {
        "email": "test@example.com",
        "username": "testuser",
        "password": "testpassword123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    response = await client.post("/api/v1/auth/register", json=user_data)
    assert response.status_code == 201
    data = response.json()
    # Регистрация открывает сессию сама: второй вход за тем же паролем не нужен.
    assert data["access_token"]
    assert data["token_type"] == "bearer"
    assert "password" not in data

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == user_data["email"]
    assert me.json()["username"] == user_data["username"]


@pytest.mark.asyncio
async def test_register_duplicate_email(client: AsyncClient):
    """Test registering with duplicate email."""
    user_data = {
        "email": "duplicate@example.com",
        "username": "user1",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    # First registration
    response = await client.post("/api/v1/auth/register", json=user_data)
    assert response.status_code == 201

    # Try to register again with same email
    user_data["username"] = "user2"  # Different username
    response = await client.post("/api/v1/auth/register", json=user_data)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "ERR_EMAIL_EXISTS"


@pytest.mark.asyncio
async def test_login(client: AsyncClient, db_session: AsyncSession):
    """The right password opens the account until the account is blocked."""
    # Register first
    user_data = {
        "email": "login@example.com",
        "username": "loginuser",
        "password": "loginpassword123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    await client.post("/api/v1/auth/register", json=user_data)

    # Login
    login_data = {
        "email": user_data["email"],
        "password": user_data["password"],
    }
    response = await client.post("/api/v1/auth/login", json=login_data)
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["access_token"] is not None

    user = await db_session.scalar(select(User).where(User.email == user_data["email"]))
    user.active = False
    await db_session.commit()
    blocked = await client.post("/api/v1/auth/login", json=login_data)
    assert blocked.status_code == 403
    assert "access_token" not in blocked.json() and "set-cookie" not in blocked.headers


@pytest.mark.asyncio
async def test_username_identity_is_case_insensitive(client: AsyncClient):
    """Username case must not create a second account or break login."""
    first = {
        "email": "username-case@example.com",
        "username": "CaseSensitiveDisplay",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    registered = await client.post("/api/v1/auth/register", json=first)
    assert registered.status_code == 201

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "casesensitivedisplay", "password": "password123"},
    )
    assert login.status_code == 200

    duplicate = await client.post(
        "/api/v1/auth/register",
        json={
            **first,
            "email": "username-case-duplicate@example.com",
            "username": "casesensitivedisplay",
        },
    )
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"]["code"] == "ERR_USERNAME_EXISTS"


@pytest.mark.asyncio
async def test_login_wrong_password(client: AsyncClient):
    """Test login with wrong password."""
    # Register first
    user_data = {
        "email": "wrongpass@example.com",
        "username": "wrongpassuser",
        "password": "correctpassword123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    await client.post("/api/v1/auth/register", json=user_data)

    # Try to login with wrong password
    login_data = {
        "email": user_data["email"],
        "password": "wrongpassword",
    }
    response = await client.post("/api/v1/auth/login", json=login_data)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_oauth_only_user_can_set_local_password_via_reset(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    """Disabling an OAuth provider must not lock its existing users out."""
    from app.api.v1.endpoints import auth as auth_module

    user = User(
        email="oauth-reset@example.com",
        username="oauthreset",
        password_hash=None,
        oauth_provider="google",
        oauth_provider_id="google-reset-1",
        active=True,
        email_verified=True,
    )
    db_session.add(user)
    await db_session.commit()

    sent: dict[str, str] = {}

    def capture_reset_email(*, to: str, reset_url: str, language: str) -> bool:
        # A slow mail server must never hold the event loop or the answer.
        assert threading.current_thread() is not threading.main_thread()
        sent["to"] = to
        sent["reset_url"] = reset_url
        sent["language"] = language
        return True

    monkeypatch.setattr(auth_module, "send_password_reset_email", capture_reset_email)

    forgot = await client.post(
        "/api/v1/auth/forgot-password",
        json={"email": user.email, "language": "zh"},
    )
    assert forgot.status_code == 200
    assert sent["to"] == user.email
    assert sent["language"] == "zh"

    reset_token = sent["reset_url"].rsplit("token=", 1)[1]
    reset = await client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "NewLocalPassword123!"},
    )
    assert reset.status_code == 200

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "NewLocalPassword123!"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]


@pytest.mark.asyncio
async def test_get_current_user(client: AsyncClient):
    """Test getting current user info."""
    # Register and login
    user_data = {
        "email": "currentuser@example.com",
        "username": "currentuser",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    await client.post("/api/v1/auth/register", json=user_data)

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    token = login_response.json()["access_token"]

    # Get current user
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == user_data["email"]
    assert data["username"] == user_data["username"]


@pytest.mark.asyncio
async def test_legacy_account_api_key_is_hidden_and_generator_is_gone(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
):
    """Release A keeps rollback data but removes every public account-key path."""
    auth_user.api_key = "legacy-account-key-kept-for-rollback"
    await db_session.commit()

    me = await auth_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert "api_key" not in me.json()

    retired = await auth_client.post("/api/v1/auth/api-key")
    assert retired.status_code == 410
    assert retired.json()["detail"]["code"] == "ERR_ACCESS_DENIED"

    await db_session.refresh(auth_user)
    assert auth_user.api_key == "legacy-account-key-kept-for-rollback"


@pytest.mark.asyncio
async def test_profile_update_cannot_assign_arbitrary_brand(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
):
    """The generic profile endpoint must never grant or select brand access."""
    brand = Brand(name="Protected Brand", slug="protected-brand", active=True, verified=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await auth_client.patch("/api/v1/auth/me", json={"brand_id": brand.id})
    assert response.status_code == 200
    assert response.json()["brand_id"] is None
    await db_session.refresh(auth_user)
    assert auth_user.brand_id is None


@pytest.mark.asyncio
async def test_active_brand_requires_membership_and_lists_granted_brands(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """Active brand is a scoped workspace choice, not an authorization grant."""
    allowed = Brand(name="Allowed Brand", slug="allowed-brand", active=True, verified=True)
    second = Brand(name="Second Brand", slug="second-brand", active=True, verified=True)
    denied = Brand(name="Denied Brand", slug="denied-brand", active=True, verified=True)
    db_session.add_all([allowed, second, denied])
    await db_session.flush()
    allowed_organization, _ = await grant_brand_owner_membership(
        db_session,
        brand=allowed,
        user=auth_user,
        granted_by_id=admin_user.id,
    )
    second_organization, _ = await grant_brand_owner_membership(
        db_session,
        brand=second,
        user=auth_user,
        granted_by_id=admin_user.id,
    )
    await db_session.commit()

    denied_response = await auth_client.put(
        "/api/v1/auth/me/active-brand",
        json={"brand_id": denied.id, "organization_id": allowed_organization.id},
    )
    assert denied_response.status_code == 403

    mismatched_response = await auth_client.put(
        "/api/v1/auth/me/active-brand",
        json={"brand_id": allowed.id, "organization_id": second_organization.id},
    )
    assert mismatched_response.status_code == 403

    brands_response = await auth_client.get("/api/v1/auth/me/brands")
    assert brands_response.status_code == 200
    workspaces = {
        (item["brand_id"], item["organization_id"]): item for item in brands_response.json()
    }
    assert set(workspaces) == {
        (allowed.id, allowed_organization.id),
        (second.id, second_organization.id),
    }
    assert workspaces[(allowed.id, allowed_organization.id)]["membership_role"] == "owner"
    assert workspaces[(allowed.id, allowed_organization.id)]["is_active"] is False
    assert workspaces[(second.id, second_organization.id)]["is_active"] is True

    selected = await auth_client.put(
        "/api/v1/auth/me/active-brand",
        json={"brand_id": allowed.id, "organization_id": allowed_organization.id},
    )
    assert selected.status_code == 200
    assert selected.json()["brand_id"] == allowed.id
    assert selected.json()["active_organization_id"] == allowed_organization.id

    cleared = await auth_client.put(
        "/api/v1/auth/me/active-brand",
        json={"brand_id": None, "organization_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["brand_id"] is None


@pytest.mark.asyncio
async def test_admin_role_does_not_grant_company_workspace_access(
    admin_client: AsyncClient,
    admin_user: User,
    auth_user: User,
    db_session: AsyncSession,
):
    """Site admins moderate brands without implicitly joining their workspaces."""
    admin_brand = Brand(
        name="Admin Membership Brand",
        slug="admin-membership-brand",
        active=True,
        verified=True,
    )
    other_brand = Brand(
        name="Other Company Brand",
        slug="other-company-brand",
        active=True,
        verified=True,
    )
    db_session.add_all([admin_brand, other_brand])
    await db_session.flush()
    await grant_brand_owner_membership(
        db_session,
        brand=admin_brand,
        user=admin_user,
    )
    other_organization, _ = await grant_brand_owner_membership(
        db_session,
        brand=other_brand,
        user=auth_user,
        granted_by_id=admin_user.id,
    )
    await db_session.commit()

    brands_response = await admin_client.get("/api/v1/auth/me/brands")
    assert brands_response.status_code == 200
    assert [item["brand_id"] for item in brands_response.json()] == [admin_brand.id]
    assert brands_response.json()[0]["membership_role"] == "owner"

    denied_response = await admin_client.put(
        "/api/v1/auth/me/active-brand",
        json={"brand_id": other_brand.id, "organization_id": other_organization.id},
    )
    assert denied_response.status_code == 403
    await db_session.refresh(admin_user)
    assert admin_user.brand_id == admin_brand.id


@pytest.mark.asyncio
async def test_cookie_auth_login_and_me_in_dual_mode(client: AsyncClient, monkeypatch):
    """Cookie auth should work in dual mode without Authorization header."""
    monkeypatch.setattr(settings, "AUTH_WEB_MODE", "dual")

    user_data = {
        "email": "cookie-dual@example.com",
        "username": "cookie_dual_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200
    assert settings.AUTH_ACCESS_COOKIE_NAME in login_response.headers.get("set-cookie", "")

    me_response = await client.get("/api/v1/auth/me")
    assert me_response.status_code == 200
    assert me_response.json()["email"] == user_data["email"]


@pytest.mark.asyncio
async def test_cookie_auth_requires_csrf_for_mutation(client: AsyncClient, monkeypatch):
    """Mutating requests with cookie auth must provide matching CSRF header."""
    monkeypatch.setattr(settings, "AUTH_WEB_MODE", "dual")

    user_data = {
        "email": "csrf@example.com",
        "username": "csrf_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200

    no_csrf_response = await client.patch(
        "/api/v1/auth/me/settings",
        json={"allow_print_profiles_export": False},
    )
    assert no_csrf_response.status_code == 403

    csrf_token = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    assert csrf_token is not None

    # Another site can make the browser send a header, but not the right value.
    guessed_csrf_response = await client.patch(
        "/api/v1/auth/me/settings",
        json={"allow_print_profiles_export": False},
        headers={settings.AUTH_CSRF_HEADER_NAME: "guessed"},
    )
    assert guessed_csrf_response.status_code == 403

    with_csrf_response = await client.patch(
        "/api/v1/auth/me/settings",
        json={"allow_print_profiles_export": False},
        headers={settings.AUTH_CSRF_HEADER_NAME: csrf_token},
    )
    assert with_csrf_response.status_code == 200
    assert with_csrf_response.json()["allow_print_profiles_export"] is False


@pytest.mark.asyncio
async def test_legacy_bearer_still_works_in_dual_mode(client: AsyncClient, monkeypatch):
    """Legacy Bearer flow must remain valid when dual mode is enabled."""
    monkeypatch.setattr(settings, "AUTH_WEB_MODE", "dual")

    user_data = {
        "email": "legacy-dual@example.com",
        "username": "legacy_dual_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]

    me_response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_response.status_code == 200
    assert me_response.json()["email"] == user_data["email"]


@pytest.mark.asyncio
async def test_logout_revokes_legacy_access_token(client: AsyncClient):
    """After logout, previously issued access token should be rejected."""
    user_data = {
        "email": "revoke@example.com",
        "username": "revoke_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]
    refresh_token = login_response.json()["refresh_token"]

    logout_response = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert logout_response.status_code == 204

    me_response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_response.status_code == 401


@pytest.mark.asyncio
async def test_cookie_refresh_requires_csrf_in_dual_mode(client: AsyncClient, monkeypatch):
    """Cookie refresh should reject request without CSRF token in dual mode."""
    monkeypatch.setattr(settings, "AUTH_WEB_MODE", "dual")

    user_data = {
        "email": "cookie-refresh-csrf@example.com",
        "username": "cookie_refresh_csrf_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200

    no_csrf_refresh = await client.post("/api/v1/auth/refresh")
    assert no_csrf_refresh.status_code == 403

    csrf_token = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    assert csrf_token is not None
    with_csrf_refresh = await client.post(
        "/api/v1/auth/refresh",
        headers={settings.AUTH_CSRF_HEADER_NAME: csrf_token},
    )
    assert with_csrf_refresh.status_code == 200
    assert "access_token" in with_csrf_refresh.json()


@pytest.mark.asyncio
async def test_legacy_refresh_body_still_works_in_dual_mode(client: AsyncClient, monkeypatch):
    """Legacy refresh with body token must stay valid in dual mode."""
    monkeypatch.setattr(settings, "AUTH_WEB_MODE", "dual")

    user_data = {
        "email": "legacy-refresh@example.com",
        "username": "legacy_refresh_user",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    register_response = await client.post("/api/v1/auth/register", json=user_data)
    assert register_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    assert login_response.status_code == 200
    refresh_token = login_response.json()["refresh_token"]
    assert refresh_token

    refresh_response = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh_response.status_code == 200
    assert "access_token" in refresh_response.json()


@pytest.mark.asyncio
async def test_upload_avatar(client: AsyncClient, monkeypatch, tmp_path):
    """Avatar uploads are decoded, normalized to WebP and replace the old file."""
    import struct
    from io import BytesIO

    from PIL import Image

    from app.services import file_service

    monkeypatch.setattr(file_service, "get_upload_root_dir", lambda: tmp_path)
    user_data = {
        "email": "avatar@example.com",
        "username": "avataruser",
        "password": "password123",
        "role": "user",
        **LEGAL_REGISTRATION_FIELDS,
    }
    await client.post("/api/v1/auth/register", json=user_data)
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": user_data["email"], "password": user_data["password"]},
    )
    token = login.json()["access_token"]

    def png_bytes(color: tuple[int, int, int]) -> bytes:
        output = BytesIO()
        Image.new("RGB", (640, 320), color).save(output, "PNG")
        return output.getvalue()

    def bmp_bytes(color: tuple[int, int, int]) -> bytes:
        output = BytesIO()
        Image.new("RGB", (640, 320), color).save(output, "BMP")
        return output.getvalue()

    def oversized_bmp_bytes(width: int, height: int) -> bytes:
        output = BytesIO()
        Image.new("RGB", (1, 1), (0, 0, 0)).save(output, "BMP")
        data = bytearray(output.getvalue())
        struct.pack_into("<I", data, 18, width)
        struct.pack_into("<I", data, 22, height)
        return bytes(data)

    resp = await client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("a.bmp", bmp_bytes((255, 0, 0)), "image/bmp")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    first_url = resp.json().get("avatar_url") or ""
    assert first_url.startswith("/uploads/avatars/")
    assert first_url.endswith(".webp")
    first_path = tmp_path / "avatars" / first_url.rsplit("/", 1)[-1]
    assert first_path.exists()
    with Image.open(first_path) as stored:
        assert stored.format == "WEBP"
        assert stored.size == (256, 256)

    oversize = await client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("too-big.bmp", oversized_bmp_bytes(5001, 5000), "image/bmp")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert oversize.status_code == 400
    assert oversize.json()["detail"]["code"] == "ERR_FILE_SIZE_EXCEEDED"
    assert first_path.exists()

    disguised = await client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("payload.png", b"<script>alert(1)</script>", "image/png")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert disguised.status_code == 400
    assert disguised.json()["detail"]["code"] == "ERR_FILE_CONTENT_MISMATCH"
    assert first_path.exists()

    replaced = await client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("b.png", png_bytes((0, 0, 255)), "image/png")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert replaced.status_code == 200
    second_url = replaced.json()["avatar_url"]
    second_path = tmp_path / "avatars" / second_url.rsplit("/", 1)[-1]
    assert second_path.exists()
    assert not first_path.exists()


@pytest.mark.asyncio
async def test_oauth_callback_validates_state(client: AsyncClient, monkeypatch):
    """OAuth callback must accept only the state issued to this browser (CSRF)."""
    from app.api.v1.endpoints import auth as auth_module
    from app.services.oauth_service import OAuthUserInfo

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", True)
    monkeypatch.setattr(auth_module, "is_provider_configured", lambda provider: True)
    monkeypatch.setattr(
        auth_module,
        "get_google_auth_url",
        lambda state, _public_origin=None: (
            f"https://accounts.google.com/o/oauth2/auth?state={state}"
        ),
    )

    async def fake_exchange(code: str, _public_origin: str | None = None) -> OAuthUserInfo:
        return OAuthUserInfo(
            provider="google",
            provider_id="g-123",
            email="oauth-state@example.com",
            name="OAuth User",
            email_verified=True,
        )

    monkeypatch.setattr(auth_module, "exchange_google_code", fake_exchange)

    # No state cookie at all -> rejected
    no_cookie = await client.post(
        "/api/v1/auth/oauth/google/callback",
        json={"code": "any-code", "state": "forged-state"},
    )
    assert no_cookie.status_code == 401
    assert no_cookie.json()["detail"]["code"] == "ERR_OAUTH_INVALID_STATE"

    # Issue a real state (server sets the HttpOnly cookie on this client)
    url_resp = await client.get("/api/v1/auth/oauth/google/url")
    assert url_resp.status_code == 200
    issued_state = url_resp.json()["state"]

    # Cookie present but state forged -> rejected
    mismatch = await client.post(
        "/api/v1/auth/oauth/google/callback",
        json={"code": "any-code", "state": "forged-state"},
    )
    assert mismatch.status_code == 401
    assert mismatch.json()["detail"]["code"] == "ERR_OAUTH_INVALID_STATE"

    # Matching state -> flow proceeds, user is created and logged in
    ok = await client.post(
        "/api/v1/auth/oauth/google/callback",
        json={"code": "any-code", "state": issued_state},
    )
    assert ok.status_code == 200
    assert ok.json()["access_token"]
    assert ok.json()["legal_onboarding_required"] is True


@pytest.mark.asyncio
async def test_an_unverified_provider_address_never_opens_an_existing_account(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    """An account is claimed by proving the address, not by naming it.

    Google may report an address it never verified. Linking on that alone hands
    the existing password account to whoever registered the address on the
    provider side.
    """
    from app.api.v1.endpoints import auth as auth_module
    from app.services.oauth_service import OAuthUserInfo

    monkeypatch.setattr(settings, "AUTH_REGION_MODE", "static_intl")
    monkeypatch.setattr(settings, "INTL_GOOGLE_SERVICES_ENABLED", True)
    monkeypatch.setattr(auth_module, "is_provider_configured", lambda provider: True)
    monkeypatch.setattr(
        auth_module,
        "get_google_auth_url",
        lambda state, _public_origin=None: (
            f"https://accounts.google.com/o/oauth2/auth?state={state}"
        ),
    )

    victim_email = "victim@example.com"
    registered = await client.post(
        "/api/v1/auth/register",
        json=registration_payload(
            email=victim_email,
            username="victim",
            password="VictimPass123!",
        ),
    )
    assert registered.status_code == 201
    # Whoever typed the address in also chose the password and is signed in.
    squatter = await client.post(
        "/api/v1/auth/login",
        json={"email": victim_email, "password": "VictimPass123!"},
    )
    assert squatter.status_code == 200

    def exchange_returning(verified: bool):
        async def fake_exchange(
            code: str,
            _public_origin: str | None = None,
        ) -> OAuthUserInfo:
            return OAuthUserInfo(
                provider="google",
                provider_id="g-attacker",
                email=victim_email,
                name="Someone Else",
                email_verified=verified,
            )

        return fake_exchange

    async def callback_with(verified: bool):
        # A fresh state per attempt: the cookie is consumed by the callback.
        issued = await client.get("/api/v1/auth/oauth/google/url")
        monkeypatch.setattr(auth_module, "exchange_google_code", exchange_returning(verified))
        return await client.post(
            "/api/v1/auth/oauth/google/callback",
            json={"code": "any-code", "state": issued.json()["state"]},
        )

    refused = await callback_with(False)
    assert refused.status_code == 400
    assert refused.json()["detail"]["code"] == "ERR_OAUTH_EMAIL_UNVERIFIED"

    victim = await db_session.scalar(select(User).where(User.email == victim_email))
    await db_session.refresh(victim)
    assert victim.oauth_provider is None
    assert victim.oauth_provider_id is None

    # The same address, once the provider vouches for it, is the owner coming in.
    accepted = await callback_with(True)
    assert accepted.status_code == 200
    assert accepted.json()["access_token"]

    await db_session.refresh(victim)
    assert victim.oauth_provider == "google"
    assert victim.email_verified is True

    # Nothing set before the address was proved opens the account any more.
    client.cookies.clear()
    old_password = await client.post(
        "/api/v1/auth/login",
        json={"email": victim_email, "password": "VictimPass123!"},
    )
    old_access = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {squatter.json()['access_token']}"},
    )
    old_refresh = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": squatter.json()["refresh_token"]},
    )
    owner = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {accepted.json()['access_token']}"},
    )
    assert (old_password.status_code, old_access.status_code, old_refresh.status_code) == (
        401,
        401,
        401,
    )
    assert owner.status_code == 200


@pytest.mark.asyncio
async def test_plugin_session_is_short_lived_and_endpoint_scoped(
    auth_client: AsyncClient,
    auth_user,
):
    """Plugin capability must never become a replacement account access token."""
    from app.core.security import create_plugin_token, decode_plugin_token

    issued = await auth_client.post("/api/v1/auth/plugin-session", json={})
    assert issued.status_code == 200
    assert issued.headers["Cache-Control"] == "no-store"
    payload = issued.json()
    assert payload["expires_in"] == settings.PLUGIN_TOKEN_EXPIRE_MINUTES * 60
    assert "refresh_token" not in payload

    plugin_token = payload["plugin_token"]
    decoded = decode_plugin_token(plugin_token)
    assert decoded is not None
    assert decoded["user_id"] == auth_user.id
    assert set(decoded["scopes"]) == {
        "material-topology:read",
        "material-topology:report",
        "material-topology:write",
        "presets:read",
        "presets:write",
        "printer-bundles:read",
        "stock-alerts:read",
        "sync:report",
    }
    plugin_headers = {"Authorization": f"Bearer {plugin_token}"}

    regular_api = await auth_client.get("/api/v1/auth/me", headers=plugin_headers)
    assert regular_api.status_code == 401

    plugin_read = await auth_client.get(
        "/api/v1/auth/my-presets",
        headers=plugin_headers,
    )
    assert plugin_read.status_code == 200

    plugin_write = await auth_client.post(
        "/api/v1/orcaslicer/filaments/import",
        headers=plugin_headers,
        json={"profiles": []},
    )
    assert plugin_write.status_code == 200

    sync_plan = await auth_client.post(
        "/api/v1/orcaslicer/sync-plan",
        headers=plugin_headers,
        json={
            "device_fingerprint": "plugin-scope-device",
            "preset_type": "filament",
            "include_changes": False,
        },
    )
    assert sync_plan.status_code == 200
    sync_complete = await auth_client.post(
        "/api/v1/orcaslicer/sync-complete",
        headers=plugin_headers,
        json={
            "device_fingerprint": "plugin-scope-device",
            "sync_version": sync_plan.json()["sync_version"],
            "results": [],
        },
    )
    assert sync_complete.status_code == 200
    assert sync_complete.json()["duplicate"] is False
    sync_status = await auth_client.get(
        "/api/v1/orcaslicer/sync-status",
        params={"device_fingerprint": "plugin-scope-device"},
    )
    assert sync_status.status_code == 200
    assert sync_status.json()["device_fingerprint"] == "plugin-scope-device"
    assert sync_status.json()["devices"][0]["sync_version"] == 1
    sync_history = await auth_client.get(
        "/api/v1/orcaslicer/sync-history",
        params={"device_fingerprint": "plugin-scope-device", "limit": 1},
    )
    assert sync_history.status_code == 200
    assert sync_history.json() == {"items": [], "next_cursor": None}
    chunk_plan = await auth_client.post(
        "/api/v1/orcaslicer/sync-plan",
        headers=plugin_headers,
        json={
            "device_fingerprint": "plugin-scope-device",
            "preset_type": "filament",
            "include_changes": False,
            "chunked_report": True,
        },
    )
    assert chunk_plan.status_code == 200
    chunk_complete = await auth_client.post(
        "/api/v1/orcaslicer/sync-complete/chunk",
        headers=plugin_headers,
        json={
            "device_fingerprint": "plugin-scope-device",
            "sync_version": chunk_plan.json()["sync_version"],
            "report_id": chunk_plan.json()["report_id"],
            "chunk_index": 0,
            "chunk_count": 1,
            "results": [],
        },
    )
    assert chunk_complete.status_code == 200
    assert chunk_complete.json()["complete"] is True
    assert chunk_complete.json()["received_chunks"] == 1

    read_only_token = create_plugin_token(
        {"sub": auth_user.email, "user_id": auth_user.id},
        ["presets:read"],
    )
    denied_write = await auth_client.post(
        "/api/v1/orcaslicer/filaments/import",
        headers={"Authorization": f"Bearer {read_only_token}"},
        json={"profiles": []},
    )
    assert denied_write.status_code == 403
    assert denied_write.json()["detail"]["code"] == "ERR_ACCESS_DENIED"

    denied_sync_report = await auth_client.post(
        "/api/v1/orcaslicer/sync-plan",
        headers={"Authorization": f"Bearer {read_only_token}"},
        json={
            "device_fingerprint": "forbidden-device",
            "preset_type": "filament",
            "include_changes": False,
        },
    )
    assert denied_sync_report.status_code == 403
    assert denied_sync_report.json()["detail"]["code"] == "ERR_ACCESS_DENIED"


@pytest.mark.asyncio
async def test_password_reset_finds_the_account_whatever_case_was_typed(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    """A mailbox is one account regardless of how the address is capitalised."""
    from app.api.v1.endpoints import auth as auth_module

    registration = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "Mixed.Case@Example.com",
            "username": "mixed_case_user",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )
    assert registration.status_code == 201

    stored = await db_session.scalar(select(User).where(User.username == "mixed_case_user"))
    assert stored is not None
    # The validator lowercases the domain, the local part is kept as typed;
    # only matching ignores case.
    assert stored.email == "Mixed.Case@example.com"

    duplicate = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "MIXED.CASE@example.com",
            "username": "duplicate_user",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"]["code"] == "ERR_EMAIL_EXISTS"

    sent: dict[str, str] = {}

    def capture_reset_email(*, to: str, reset_url: str, language: str) -> bool:
        sent["to"] = to
        return True

    monkeypatch.setattr(auth_module, "send_password_reset_email", capture_reset_email)
    forgot = await client.post(
        "/api/v1/auth/forgot-password",
        json={"email": "mIxEd.cAsE@ExAmPlE.com"},
    )

    assert forgot.status_code == 200
    assert sent["to"] == "Mixed.Case@example.com"


@pytest.mark.asyncio
async def test_registration_sends_a_confirmation_the_owner_can_also_disown(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
    tmp_path,
):
    """Soft confirmation: the account works at once, the address owner still has a way out."""
    from app.api.v1.endpoints import auth as auth_module

    sent: dict[str, str] = {}

    def capture(*, to: str, verify_url: str, reject_url: str, language: str) -> bool:
        sent["to"] = to
        sent["url"] = verify_url
        sent["reject"] = reject_url
        return True

    monkeypatch.setattr(auth_module, "send_email_verification_email", capture)
    registration = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "stranger@example.com",
            "username": "stranger_account",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )

    assert registration.status_code == 201
    assert sent["to"] == "stranger@example.com"

    registered_user = await db_session.scalar(
        select(User).where(User.username == "stranger_account")
    )
    assert registered_user is not None
    # The account is usable straight away; confirmation only records the address.
    assert registered_user.email_verified is False
    private_draft = Preset(
        name="Private imported draft",
        user_id=registered_user.id,
        filament_id=None,
        extruder_temp=210,
        bed_temp=60,
        active=False,
        moderation_status=PresetModerationStatus.PENDING,
    )
    db_session.add(private_draft)
    mail_thread = EmailThread(
        participant_email=registered_user.email,
        subject="Address ownership question",
    )
    db_session.add(mail_thread)
    await db_session.flush()
    db_session.add(
        EmailMessage(
            thread_id=mail_thread.id,
            direction="inbound",
            sender_email=registered_user.email,
            recipient_emails=["support@filamenthub.ru"],
            subject=mail_thread.subject,
            text_body="Please remove this registration.",
            provider_message_id="registration-disown-message",
            provider_event_id="local:registration-disown-raw",
            attachment_metadata=[],
            delivery_status="received",
        )
    )
    await db_session.commit()
    draft_id = private_draft.id
    thread_id = mail_thread.id
    monkeypatch.setattr(settings, "INBOUND_MAIL_DIR", str(tmp_path))
    stored = tmp_path / "stored"
    stored.mkdir(parents=True, exist_ok=True)
    raw_message = stored / "registration-disown-raw.eml"
    raw_message.write_bytes(b"From: stranger@example.com\r\n\r\nRemove this account")

    token = sent["url"].rsplit("token=", 1)[1]
    disown = await client.post(f"/api/v1/auth/reject-registration?token={token}")
    assert disown.status_code == 200
    assert await db_session.scalar(select(User).where(User.username == "stranger_account")) is None
    assert await db_session.scalar(select(Preset).where(Preset.id == draft_id)) is None
    assert await db_session.scalar(select(EmailThread).where(EmailThread.id == thread_id)) is None
    assert not raw_message.exists()


@pytest.mark.asyncio
async def test_a_confirmed_account_cannot_be_removed_by_the_same_link(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
):
    from app.api.v1.endpoints import auth as auth_module

    sent: dict[str, str] = {}

    def capture(*, to: str, verify_url: str, reject_url: str, language: str) -> bool:
        sent["url"] = verify_url
        return True

    monkeypatch.setattr(auth_module, "send_email_verification_email", capture)
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "real.owner@example.com",
            "username": "real_owner",
            "password": "Password123",
            "role": "user",
            **LEGAL_REGISTRATION_FIELDS,
        },
    )
    token = sent["url"].rsplit("token=", 1)[1]

    confirmed = await client.post("/api/v1/auth/verify-email", json={"token": token})
    assert confirmed.status_code == 200

    disown = await client.post(f"/api/v1/auth/reject-registration?token={token}")
    assert disown.status_code == 400
    assert await db_session.scalar(select(User).where(User.username == "real_owner")) is not None
