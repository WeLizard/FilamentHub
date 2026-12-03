"""Create the one account the browser scenarios sign in with (development only).

The scenarios in frontend/e2e add a spool, start the printer wizard and write
filament off. They need an account of their own: not the owner's, and not one
somebody checks screens on by hand. This script makes sure it exists, with the
password from scripts/e2e_account.json, a signed agreement and a subscription
that does not expire. It is safe to run again; it changes only that account.

    docker cp scripts filamenthub_backend_dev:/tmp/fh-scripts
    docker exec filamenthub_backend_dev python /tmp/fh-scripts/seed_e2e_account.py

What the scenarios create they remove themselves; `--clean` removes the
account's spools and printers left by an interrupted run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND_DIR = next(
    (path for path in (HERE.parent / "backend", Path("/app")) if (path / "app").is_dir()), None
)
if BACKEND_DIR is None:
    sys.exit("backend sources not found next to this script or in /app")
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

for stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")

LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres-dev"}
ACCOUNT = json.loads((HERE / "e2e_account.json").read_text(encoding="utf-8"))


async def seed(clean: bool) -> int:
    from sqlalchemy import delete, select

    from app.core.config import settings
    from app.core.security import get_password_hash
    from app.db.session import AsyncSessionLocal
    from app.models.subscription import Subscription, SubscriptionStatus
    from app.models.user import User, UserRole
    from app.models.user_printer_device import UserPrinterDevice
    from app.models.user_spool import UserSpool
    from app.services.legal_acceptance_service import (
        CURRENT_PERSONAL_DATA_CONSENT_VERSION,
        CURRENT_PRIVACY_POLICY_VERSION,
        CURRENT_TERMS_VERSION,
    )

    if settings.POSTGRES_HOST.casefold() not in LOCAL_DB_HOSTS:
        print(f"Refused: the database on {settings.POSTGRES_HOST} is not local.", file=sys.stderr)
        return 2

    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == ACCOUNT["email"]))
        created = user is None
        if user is None:
            user = User(email=ACCOUNT["email"], username=ACCOUNT["username"], role=UserRole.USER)
            db.add(user)
        user.password_hash = get_password_hash(ACCOUNT["password"])
        user.active = True
        user.email_verified = True
        user.terms_version_accepted = CURRENT_TERMS_VERSION
        user.personal_data_consent_version = CURRENT_PERSONAL_DATA_CONSENT_VERSION
        user.privacy_policy_version_presented = CURRENT_PRIVACY_POLICY_VERSION
        user.legal_accepted_at = user.legal_accepted_at or now
        await db.flush()

        subscription = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
        if subscription is None:
            db.add(Subscription(
                user_id=user.id, status=SubscriptionStatus.ACTIVE, is_comp=True,
                current_period_end=now + timedelta(days=3650),
            ))

        removed = 0
        if clean:
            for model in (UserSpool, UserPrinterDevice):
                result = await db.execute(delete(model).where(model.user_id == user.id))
                removed += result.rowcount or 0
        await db.commit()
        print("%s account id %d%s" % (
            "created" if created else "refreshed", user.id,
            ", removed %d leftover rows" % removed if clean else "",
        ))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean", action="store_true",
                        help="also remove this account's spools and printers")
    return asyncio.run(seed(parser.parse_args().clean))


if __name__ == "__main__":
    raise SystemExit(main())
