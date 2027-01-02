"""Proof of mailbox ownership for a registration from an administrator's invitation."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ERR_BRAND_INVITE_EMAIL_MISMATCH,
    ERR_BRAND_INVITE_INVALID,
    ERR_BRAND_INVITE_NOT_FOUND,
    raise_error,
)
from app.core.utils import normalize_email
from app.models.brand_invite import BrandInvite
from app.services.email_validator import is_personal_email


def is_active_invite(invite: BrandInvite) -> bool:
    if invite.accepted_at is not None or invite.revoked_at is not None:
        return False
    expires = invite.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > datetime.now(timezone.utc)


def can_verify_registration(invite: BrandInvite) -> bool:
    # Team and regional inviters can see the URL themselves. Their links must
    # never let them certify a third party's email address.
    return (
        invite.purpose in {"platform", "representative"}
        and invite.pre_verified
        and invite.send_status == "sent"
        and invite.sent_at is not None
        and invite.registration_verified_at is None
        and is_active_invite(invite)
    )


async def claim_registration_email(db: AsyncSession, token: str, email: str) -> bool:
    """Consume only the email proof in the account creation transaction."""
    invite = await db.scalar(
        select(BrandInvite).where(BrandInvite.token == token).with_for_update()
    )
    if invite is None:
        raise_error(400, ERR_BRAND_INVITE_NOT_FOUND)
    if not is_active_invite(invite):
        raise_error(400, ERR_BRAND_INVITE_INVALID)
    recipient = normalize_email(invite.email)
    address = normalize_email(email)
    if address != recipient:
        if (
            invite.purpose == "team"
            or is_personal_email(recipient)
            or address.rpartition("@")[2] != recipient.rpartition("@")[2]
        ):
            raise_error(400, ERR_BRAND_INVITE_EMAIL_MISMATCH)
        # A colleague may join the brand but still needs to verify their own mailbox.
        return False
    if not can_verify_registration(invite):
        return False
    invite.registration_verified_at = datetime.now(timezone.utc)
    return True
