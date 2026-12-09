#!/usr/bin/env python3
"""Make sure the development database has the known admin account.

Every local check signs in as ``admin`` / ``qwerty123``. A rebuilt or reseeded
dev database used to lose that account, and the browser checks then had no way
in. This creates it, or restores its password, role and access if someone
changed them. Running it twice changes nothing.

Development only. The script refuses any database but a local one.

Inside the dev backend container (the host venv cannot import the app):

    docker exec -i -w /app filamenthub_backend_dev python - < scripts/ensure_dev_admin.py

or from the host with the dev database published:

    POSTGRES_PORT=5433 POSTGRES_DB=filamenthub_dev POSTGRES_PASSWORD=devpass123 \
        python scripts/ensure_dev_admin.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
BACKEND_DIR = next(
    (path for path in (_HERE.parent / "backend", Path("/app")) if (path / "app").is_dir()),
    _HERE.parent / "backend",
)
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres-dev"}
# The dev sign-in every local check uses; it never leaves a development machine.
USERNAME = "admin"
EMAIL = "admin@example.com"
PASSWORD = "qwerty123"


async def ensure() -> int:
    from sqlalchemy import or_, select

    from app.core.config import settings
    from app.core.security import get_password_hash, verify_password
    from app.db.session import AsyncSessionLocal
    from app.models.user import User, UserRole
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_PRIVACY_POLICY_VERSION,
        CURRENT_TERMS_VERSION,
    )

    if settings.POSTGRES_HOST.casefold() not in LOCAL_DB_HOSTS:
        print(
            f"Отказ: база на {settings.POSTGRES_HOST} — не локальная.\n"
            "Скрипт задаёт известный пароль администратора; боевой базе это ни к чему.",
            file=sys.stderr,
        )
        return 2

    async with AsyncSessionLocal() as db:
        user = (
            await db.execute(
                select(User).where(or_(User.username == USERNAME, User.email == EMAIL)).limit(1)
            )
        ).scalar_one_or_none()
        changes: list[str] = []
        if user is None:
            user = User(
                email=EMAIL,
                username=USERNAME,
                password_hash=get_password_hash(PASSWORD),
                role=UserRole.ADMIN,
                active=True,
                email_verified=True,
                terms_version_accepted=CURRENT_TERMS_VERSION,
                personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
                privacy_policy_version_presented=CURRENT_PRIVACY_POLICY_VERSION,
                legal_accepted_at=datetime.now(timezone.utc),
            )
            db.add(user)
            changes.append("created")
        else:
            if not user.password_hash or not verify_password(PASSWORD, user.password_hash):
                user.password_hash = get_password_hash(PASSWORD)
                changes.append("password")
            if user.role != UserRole.ADMIN:
                user.role = UserRole.ADMIN
                changes.append("role")
            if not user.active:
                user.active = True
                changes.append("active")
            if not user.email_verified:
                user.email_verified = True
                changes.append("email_verified")
        await db.commit()
        print(f"{USERNAME}: " + (", ".join(changes) if changes else "already in place"))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(ensure()))
