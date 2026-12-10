"""Pytest configuration and fixtures."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, AsyncGenerator

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

if TYPE_CHECKING:
    from app.models.user import User

# Ensure tests are self-contained and do not require local .env/Redis.
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-bytes"
os.environ["DEBUG"] = "false"
os.environ["REDIS_URL"] = "memory://"

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.services.currency_service import ensure_currency_reference

# Use in-memory SQLite for tests - faster and isolated
# Each test gets a fresh database
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True)
def _fresh_material_reference():
    """Each test reads typical material values from its own catalog only."""
    from app.services.material_reference_service import reset_material_reference

    reset_material_reference()
    yield
    reset_material_reference()


@pytest_asyncio.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Create a test database session.

    Uses in-memory SQLite for fast, isolated tests.
    Each test gets a fresh database that doesn't affect others.
    """
    # Create async engine with in-memory SQLite
    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )

    # Create all tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Create session
    async_session = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    async with async_session() as session:
        # Reference data a migration seeds in real environments. Without it, anything
        # that resolves a country's money silently behaves as if no currency existed.
        await ensure_currency_reference(session)
        yield session

    # Drop all tables after test
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[AsyncClient, None]:
    """Create a test HTTP client.

    Overrides the database dependency to use the test session.
    """
    from app.services import email_validator

    original_domain_check = email_validator.check_domain_has_mx_or_a

    async def check_test_domain_without_dns(domain: str) -> bool:
        if domain.casefold() == "example.com":
            return True
        return await original_domain_check(domain)

    # Registration tests use the reserved example.com domain. Keep the real
    # email-format and typo checks, and leave DNS validation intact elsewhere.
    monkeypatch.setattr(
        email_validator,
        "check_domain_has_mx_or_a",
        check_test_domain_without_dns,
    )

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    # Disable rate limiting in tests to keep flows deterministic.
    app.state.limiter.enabled = False

    from httpx import ASGITransport
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    # Clean up
    app.state.limiter.enabled = True
    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def auth_user(db_session: AsyncSession) -> "User":
    """Create a regular authenticated user for protected-endpoint tests."""
    from app.models.user import User
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    user = User(
        email="auth_user@example.com",
        username="authuser",
        password_hash="$2b$12$test",
        active=True,
        # Confirmed, because that is what an ordinary account looks like once
        # someone has followed the link. Actions that reach other people — a
        # brand claim, a rating, a trial — require it, and a fixture standing in
        # for "a signed-in person" should not silently be the exception.
        email_verified=True,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture(scope="function")
async def auth_client(client: AsyncClient, auth_user: "User") -> AsyncClient:
    """HTTP client pre-authenticated as a regular user (Bearer token)."""
    from app.core.security import create_access_token

    token = create_access_token({"sub": auth_user.email})
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest_asyncio.fixture(scope="function")
async def admin_user(db_session: AsyncSession) -> "User":
    """Create an admin user for admin-only / privileged endpoint tests."""
    from app.models.user import User, UserRole
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    user = User(
        email="admin_user@example.com",
        username="adminuser",
        password_hash="$2b$12$test",
        active=True,
        email_verified=True,
        role=UserRole.ADMIN,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture(scope="function")
async def admin_client(client: AsyncClient, admin_user: "User") -> AsyncClient:
    """HTTP client pre-authenticated as an admin (Bearer token)."""
    from app.core.security import create_access_token

    token = create_access_token({"sub": admin_user.email})
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture
def test_client() -> TestClient:
    """Create a synchronous test client (for simple tests).

    Note: For async tests, use the 'client' fixture instead.
    """
    return TestClient(app)


def registration_payload(**overrides) -> dict:
    """Registration body with the legal acceptance the endpoint requires."""
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_PRIVACY_POLICY_VERSION,
        CURRENT_TERMS_VERSION,
    )

    payload = {
        "role": "user",
        "terms_accepted": True,
        "personal_data_consent": True,
        "terms_version": CURRENT_TERMS_VERSION,
        "personal_data_consent_version": CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        "privacy_policy_version": CURRENT_PRIVACY_POLICY_VERSION,
        "legal_language": "en",
    }
    payload.update(overrides)
    return payload


def accepted_legal() -> dict:
    """Legal acceptance a directly created test user needs to pass auth."""
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_TERMS_VERSION,
    )

    return {
        "terms_version_accepted": CURRENT_TERMS_VERSION,
        "personal_data_consent_version": CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    }
