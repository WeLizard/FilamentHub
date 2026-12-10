"""Resume printer setup on the same physical device, regardless of transport."""

import hashlib
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ERR_MATERIAL_SYSTEM_EXISTS,
    ERR_PRINTER_IDENTITY_CONFLICT,
    ERR_PRINTER_IN_WORKSHOP,
    raise_error,
)
from app.models.material_system import MaterialSystem
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.schemas.material_contract import MaterialSystemCreate, PrinterSetupConnection
from app.services.printer_identity_service import (
    identity_printer,
    remember_identity,
    remember_workshop_identity,
    workshop_identity_printer,
)


async def find_setup_printer(
    db: AsyncSession, user_id: int, connection: PrinterSetupConnection | None,
) -> int | None:
    if connection is None:
        return None
    bindings = (await db.execute(select(PrinterConnectionBinding).where(
        PrinterConnectionBinding.user_id == user_id,
        PrinterConnectionBinding.source_instance_id == connection.source_instance_id,
        or_(
            PrinterConnectionBinding.connection_ref == connection.connection_ref,
            PrinterConnectionBinding.endpoint_token == connection.endpoint_token,
        ),
    ))).scalars().all()
    exact = next((binding for binding in bindings if binding.connection_ref == connection.connection_ref), None)
    if (exact is not None and exact.status == "detached"
            or exact is None and any(binding.status == "detached" for binding in bindings)):
        # Only explicit assignment can restore a detached connection, not an
        # old setup request or a new alias for the same local endpoint.
        raise_error(409, ERR_PRINTER_IDENTITY_CONFLICT)
    ids = {binding.physical_printer_id for binding in bindings if binding.status != "detached"}
    if connection.device_identity:
        identified = await identity_printer(db, user_id, connection.device_identity)
        if identified is not None:
            ids.add(identified)
    if len(ids) > 1:
        raise_error(409, ERR_PRINTER_IDENTITY_CONFLICT)
    if not ids and connection.shared_identity:
        shared_id = await workshop_identity_printer(db, user_id, connection.shared_identity)
        if shared_id is not None:
            await _refuse_peer_printer(db, user_id, shared_id)
            return shared_id
    if not ids:
        return await same_host_printer(
            db, user_id,
            source_instance_id=connection.source_instance_id,
            host_token=connection.host_token,
            provider=connection.provider,
        )
    return next(iter(ids), None)


async def _refuse_peer_printer(db: AsyncSession, user_id: int, printer_id: int) -> None:
    """Another member's machine is the workshop's already: no second card, no second link.

    Its connection stays with its owner (owner decision 2026-12-09); the person
    sees it among the workshop's printers.
    """
    row = (await db.execute(
        select(UserPrinterDevice.user_id, UserPrinterDevice.name, User.username)
        .join(User, User.id == UserPrinterDevice.user_id)
        .where(UserPrinterDevice.id == printer_id)
    )).first()
    if row is not None and row.user_id != user_id:
        raise_error(409, ERR_PRINTER_IN_WORKSHOP, params={"name": row.name, "owner": row.username})


async def same_host_printer(
    db: AsyncSession, user_id: int, *, source_instance_id: str | None,
    host_token: str | None, provider: str | None,
) -> int | None:
    """The one card already reached at this address by another connection type.

    A machine that answers several protocols shows up in OrcaSlicer as several
    connections. Without this they would each get a card. It is a last resort,
    after the connection itself and the device's own identity have named no
    card, and it holds only inside one installation: the same private address
    in another network is another machine. Two connections of one type at one
    address are two printers behind one host, so the same type never matches.
    More than one card at the address answers nothing: the person decides.
    """
    if not host_token or not source_instance_id:
        return None
    rows = (await db.execute(select(
        PrinterConnectionBinding.physical_printer_id, PrinterConnectionBinding.provider,
    ).where(
        PrinterConnectionBinding.user_id == user_id,
        PrinterConnectionBinding.source_instance_id == source_instance_id,
        PrinterConnectionBinding.host_token == host_token,
        PrinterConnectionBinding.status == "bound",
        PrinterConnectionBinding.provider.is_not(None),
    ))).all()
    # A card that already has a connection of this type at the address has
    # its instance; this one is another printer behind the same host.
    taken = {printer_id for printer_id, known in rows if known == provider}
    ids = {printer_id for printer_id, known in rows if known != provider} - taken
    return next(iter(ids)) if len(ids) == 1 else None


async def attach_setup_connection(
    db: AsyncSession, user_id: int, printer_id: int, connection: PrinterSetupConnection | None,
) -> None:
    if connection is None:
        return
    known_id = await find_setup_printer(db, user_id, connection)
    if known_id is not None and known_id != printer_id:
        raise_error(409, ERR_PRINTER_IDENTITY_CONFLICT)
    if connection.device_identity and not await remember_identity(
        db, user_id, printer_id, connection.device_identity,
    ):
        raise_error(409, ERR_PRINTER_IDENTITY_CONFLICT)
    await remember_workshop_identity(db, user_id, printer_id, connection.shared_identity)
    binding = await db.scalar(select(PrinterConnectionBinding).where(
        PrinterConnectionBinding.user_id == user_id,
        PrinterConnectionBinding.source_instance_id == connection.source_instance_id,
        PrinterConnectionBinding.connection_ref == connection.connection_ref,
    ))
    if binding is not None and binding.status == "conflict":
        # Reconnection is not a substitute for the explicit replacement flow.
        raise_error(409, ERR_PRINTER_IDENTITY_CONFLICT)
    if binding is None:
        key = hashlib.sha256(
            f"{connection.source_instance_id}\0{connection.connection_ref}".encode()
        ).hexdigest()
        binding = PrinterConnectionBinding(
            user_id=user_id, physical_printer_id=printer_id,
            source_instance_id=connection.source_instance_id,
            connection_ref=connection.connection_ref,
            normalized_endpoint=f"setup:{key}",
        )
        db.add(binding)
    binding.source = (
        "local_setup" if connection.origin == "local_manual" else "orcaslicer_plugin"
    )
    binding.provider = connection.provider
    binding.endpoint_token = connection.endpoint_token
    if connection.host_token:
        binding.host_token = connection.host_token
    binding.assignment_confirmed = True
    binding.status = "bound"
    binding.last_seen_at = datetime.now(timezone.utc)
    if connection.device_identity:
        binding.identity_kind = connection.device_identity.kind
        binding.identity_token = connection.device_identity.token
    await db.flush()


async def setup_material_system(
    db: AsyncSession, user_id: int, printer_id: int, payload: MaterialSystemCreate | None,
) -> None:
    if payload is None:
        return
    system = await db.scalar(select(MaterialSystem).where(
        MaterialSystem.user_id == user_id, MaterialSystem.physical_printer_id == printer_id,
    ))
    if system is not None:
        if system.provider not in {"manual", payload.provider}:
            raise_error(409, ERR_MATERIAL_SYSTEM_EXISTS)
        # Keep existing slot IDs and assignments. A verified provider snapshot
        # can enrich the manual topology through the existing ingestion service.
        return
    from app.services.material_contract_service import create_material_system
    await create_material_system(db, user_id, printer_id, payload, commit=False)
