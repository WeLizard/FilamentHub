"""Privacy-preserving device evidence shared by all local execution surfaces."""

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.field_encryption import decrypt_field, encrypt_field
from app.models.printer_identity import PrinterIdentity, WorkshopPrinterIdentity
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.workshop import Workshop, WorkshopMember
from app.schemas.printer_connection_observation import PrinterIdentityEvidence

DEFAULT_PORTS = {
    "http": 80,
    "https": 443,
    "mqtt": 1883,
    "mqtts": 8883,
}


async def discovery_key(db: AsyncSession, user_id: int) -> str:
    """Stable across encryption-key rotation, app reinstall and local transports."""
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not user.printer_discovery_key:
        user.printer_discovery_key = encrypt_field(secrets.token_hex(32))
        await db.flush()
    return decrypt_field(user.printer_discovery_key)


def normalize_endpoint(print_host: str | None, host_type: str | None) -> dict:
    provider = (host_type or "generic").strip().lower()
    raw = (print_host or "").strip()
    if raw and "://" not in raw:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        scheme = (parts.scheme or "http").lower()
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return {
            "provider": provider,
            "scheme": "",
            "host": "",
            "port": None,
            "path": "",
            "normalized": "",
        }
    path = (parts.path or "").rstrip("/")
    if port is None:
        port = DEFAULT_PORTS.get(scheme)
    normalized = "|".join([provider, scheme, host, str(port or ""), path]) if host else ""
    return {
        "provider": provider,
        "scheme": scheme,
        "host": host,
        "port": port,
        "path": path,
        "normalized": normalized,
    }


def host_token(key: str, host: str | None) -> str | None:
    """The address alone, whatever the connection type, port or path.

    One machine is often reachable several ways at one address (a Centauri
    Carbon as ElegooLink, Moonraker and OctoPrint profiles). The endpoint token
    differs for each; this one is the same. It is evidence within one
    installation only, and not proof: a host can serve two printers.
    """
    name = normalize_endpoint(host, None)["host"]
    if not name:
        return None
    return hmac.new(bytes.fromhex(key), ("host\0" + name).encode(), hashlib.sha256).hexdigest()


def endpoint_token(key: str, host: str | None, provider: str | None) -> str | None:
    canonical = normalize_endpoint(host, provider)["normalized"]
    if not canonical:
        return None
    return hmac.new(
        bytes.fromhex(key),
        ("endpoint\0" + canonical).encode(),
        hashlib.sha256,
    ).hexdigest()


async def identity_printer(
    db: AsyncSession,
    user_id: int,
    evidence: PrinterIdentityEvidence,
) -> int | None:
    return await db.scalar(
        select(PrinterIdentity.physical_printer_id).where(
            PrinterIdentity.user_id == user_id,
            PrinterIdentity.kind == evidence.kind,
            PrinterIdentity.token == evidence.token,
        )
    )


async def remember_identity(
    db: AsyncSession,
    user_id: int,
    physical_printer_id: int,
    evidence: PrinterIdentityEvidence,
    *,
    allow_replacement: bool = False,
) -> bool:
    """Caller holds the account lock. Never move an existing identity implicitly."""
    identity = await db.scalar(
        select(PrinterIdentity).where(
            PrinterIdentity.user_id == user_id,
            PrinterIdentity.kind == evidence.kind,
            PrinterIdentity.token == evidence.token,
        )
    )
    if identity is not None:
        if identity.physical_printer_id != physical_printer_id:
            return False
        identity.last_seen_at = datetime.now(timezone.utc)
    else:
        if not allow_replacement and await db.scalar(
            select(PrinterIdentity.id)
            .where(
                PrinterIdentity.user_id == user_id,
                PrinterIdentity.physical_printer_id == physical_printer_id,
                PrinterIdentity.kind == evidence.kind,
                PrinterIdentity.token != evidence.token,
            )
            .limit(1)
        ):
            return False
        db.add(
            PrinterIdentity(
                user_id=user_id,
                physical_printer_id=physical_printer_id,
                kind=evidence.kind,
                token=evidence.token,
            )
        )
        await db.flush()
    return True
# One machine, several accounts: a workshop's members each sign a serial with
# their own key, so their personal tokens never meet. Each plugin also signs it
# with the workshop's key; that token is the same for every member and names
# the card the workshop already has for the machine.


async def _workshop_id(db: AsyncSession, user_id: int) -> int | None:
    return await db.scalar(
        select(WorkshopMember.workshop_id).where(WorkshopMember.user_id == user_id)
    )


async def workshop_discovery_key(db: AsyncSession, user_id: int) -> str | None:
    """The workshop's key, made on first use; none outside a workshop."""
    workshop_id = await _workshop_id(db, user_id)
    if workshop_id is None:
        return None
    stored = await db.scalar(
        select(Workshop.printer_discovery_key).where(Workshop.id == workshop_id)
    )
    if not stored:
        workshop = await db.scalar(
            select(Workshop)
            .where(Workshop.id == workshop_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not workshop.printer_discovery_key:
            workshop.printer_discovery_key = encrypt_field(secrets.token_hex(32))
            await db.flush()
        stored = workshop.printer_discovery_key
    return decrypt_field(stored)


def _workshop_identity_query(workshop_id: int):
    """Rows of ``(identity, card owner if still a member)``."""
    return (
        select(WorkshopPrinterIdentity, WorkshopMember.user_id)
        .join(UserPrinterDevice, UserPrinterDevice.id == WorkshopPrinterIdentity.physical_printer_id)
        .join(
            WorkshopMember,
            (WorkshopMember.user_id == UserPrinterDevice.user_id)
            & (WorkshopMember.workshop_id == workshop_id),
            isouter=True,
        )
        .where(WorkshopPrinterIdentity.workshop_id == workshop_id)
    )


async def workshop_identity_printer(
    db: AsyncSession, user_id: int, evidence: PrinterIdentityEvidence | None,
) -> int | None:
    """The workshop card this machine already has, if a member's printer.

    A card whose owner has left the workshop no longer counts: the machine
    left with them.
    """
    if evidence is None:
        return None
    workshop_id = await _workshop_id(db, user_id)
    if workshop_id is None:
        return None
    row = (
        await db.execute(
            _workshop_identity_query(workshop_id).where(
                WorkshopMember.user_id.is_not(None),
                WorkshopPrinterIdentity.kind == evidence.kind,
                WorkshopPrinterIdentity.token == evidence.token,
            )
        )
    ).first()
    return row[0].physical_printer_id if row else None


async def workshop_identities(db: AsyncSession, user_id: int, *, limit: int = 1024) -> list[dict]:
    """Shared tokens of the workshop's printers, for a plugin matching what it finds on the network."""
    workshop_id = await _workshop_id(db, user_id)
    if workshop_id is None:
        return []
    rows = (
        await db.execute(
            _workshop_identity_query(workshop_id)
            .where(WorkshopMember.user_id.is_not(None))
            .order_by(WorkshopPrinterIdentity.last_seen_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {"physical_printer_id": row[0].physical_printer_id, "kind": row[0].kind, "token": row[0].token}
        for row in rows
    ]


async def remember_workshop_identity(
    db: AsyncSession,
    user_id: int,
    physical_printer_id: int,
    evidence: PrinterIdentityEvidence | None,
    *,
    allow_replacement: bool = False,
) -> None:
    """Record that this workshop machine is this card; best effort, never moves a live claim.

    A token another member's card already holds stays where it is: the
    duplicate hint lets people merge the cards. A token left behind by a card
    whose owner has left the workshop is taken over.
    """
    if evidence is None:
        return
    workshop_id = await _workshop_id(db, user_id)
    if workshop_id is None:
        return
    printer_owner = await db.scalar(
        select(UserPrinterDevice.user_id).where(UserPrinterDevice.id == physical_printer_id)
    )
    if printer_owner is None or (
        printer_owner != user_id and await _workshop_id(db, printer_owner) != workshop_id
    ):
        return
    found = (
        await db.execute(
            _workshop_identity_query(workshop_id).where(
                WorkshopPrinterIdentity.kind == evidence.kind,
                WorkshopPrinterIdentity.token == evidence.token,
            )
        )
    ).first()
    now = datetime.now(timezone.utc)
    if found is not None:
        identity, member = found
        if identity.physical_printer_id == physical_printer_id:
            identity.last_seen_at = now
        elif member is None:
            identity.physical_printer_id = physical_printer_id
            identity.last_seen_at = now
        await db.flush()
        return
    if allow_replacement:
        await db.execute(
            delete(WorkshopPrinterIdentity).where(
                WorkshopPrinterIdentity.workshop_id == workshop_id,
                WorkshopPrinterIdentity.physical_printer_id == physical_printer_id,
                WorkshopPrinterIdentity.kind == evidence.kind,
            )
        )
    try:
        async with db.begin_nested():
            db.add(
                WorkshopPrinterIdentity(
                    workshop_id=workshop_id,
                    physical_printer_id=physical_printer_id,
                    kind=evidence.kind,
                    token=evidence.token,
                    last_seen_at=now,
                )
            )
            await db.flush()
    except IntegrityError:
        # Another member recorded the same machine a moment earlier.
        pass

