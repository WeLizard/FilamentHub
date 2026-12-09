"""Whose spools may sit in a printer, and whose slots a spool move may touch.

Outside a workshop both answers are the printer's owner alone, so every caller
behaves exactly as before. A printer shared with a workshop also takes the
spools of the members who opened their shelf.

A spool that already sits in someone else's slot stays reachable to that
slot's owner for as long as it sits there: the printer has to read it, count
what it uses and let it go. ``held_spool_filter`` is that rule.

Only models are imported here: the spool and assignment services use this
module, and the workshop service uses them.
"""

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_gate_state import PresetGateState
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.models.workshop import WorkshopMember


async def _members(db: AsyncSession, workshop_id: int) -> list[tuple[int, bool]]:
    rows = await db.execute(
        select(WorkshopMember.user_id, WorkshopMember.share_spools).where(
            WorkshopMember.workshop_id == workshop_id
        )
    )
    return [(int(user_id), bool(shares)) for user_id, shares in rows.all()]


async def printer_scope(db: AsyncSession, printer: UserPrinterDevice) -> tuple[set[int], set[int]]:
    """``(spool_owner_ids, slot_owner_ids)`` for a move into this printer.

    The first are the accounts whose spools may be put into it. The second are
    the accounts whose slots such a spool may be coming from, so that the move
    locks and updates them too.
    """
    owner_id = printer.user_id
    if printer.workshop_id is None:
        return {owner_id}, {owner_id}
    members = await _members(db, printer.workshop_id)
    if owner_id not in {user_id for user_id, _shares in members}:
        # Shared with a workshop its owner has left: not shared with anyone.
        return {owner_id}, {owner_id}
    return (
        {owner_id} | {user_id for user_id, shares in members if shares},
        {owner_id} | {user_id for user_id, _shares in members},
    )


async def workshop_peer_ids(db: AsyncSession, user_id: int) -> set[int]:
    """The person and everyone in their workshop; the person alone outside one."""
    workshop_id = await db.scalar(
        select(WorkshopMember.workshop_id).where(WorkshopMember.user_id == user_id)
    )
    if workshop_id is None:
        return {user_id}
    return {user_id} | {member_id for member_id, _shares in await _members(db, workshop_id)}


async def visible_printer_clause(db: AsyncSession, user_id: int) -> ColumnElement[bool]:
    """Printers the person works with: their own and those shared with their workshop.

    A printer stays shared only while its owner is still a member; one shared
    by someone who left is the owner's alone again.
    """
    own = UserPrinterDevice.user_id == user_id
    workshop_id = await db.scalar(
        select(WorkshopMember.workshop_id).where(WorkshopMember.user_id == user_id)
    )
    if workshop_id is None:
        return own
    member_ids = [member_id for member_id, _shares in await _members(db, workshop_id)]
    return or_(
        own,
        and_(
            UserPrinterDevice.workshop_id == workshop_id,
            UserPrinterDevice.user_id.in_(member_ids),
        ),
    )


async def _shared_printer_slot_values(db: AsyncSession, user_id: int, column) -> set[int]:
    """One column of the active slot assignments on other members' shared printers."""
    scope = await visible_printer_clause(db, user_id)
    rows = await db.execute(
        select(column)
        .join(MaterialSlot, MaterialSlot.id == MaterialSlotAssignment.material_slot_id)
        .join(MaterialSystem, MaterialSystem.id == MaterialSlot.material_system_id)
        .join(UserPrinterDevice, UserPrinterDevice.id == MaterialSystem.physical_printer_id)
        .where(
            scope,
            UserPrinterDevice.user_id != user_id,
            MaterialSlotAssignment.active.is_(True),
            column.is_not(None),
        )
    )
    return {int(value) for value in rows.scalars()}


async def shared_printer_preset_ids(db: AsyncSession, user_id: int) -> set[int]:
    """Presets sitting in the slots of other members' printers shared with the person.

    They are what the shared printer is set up with, so they reach the
    person's OrcaSlicer like their own saved presets (owner decision
    2026-12-09: the presets of a shared printer are shared).
    """
    return await _shared_printer_slot_values(db, user_id, MaterialSlotAssignment.preset_id)


async def shared_printer_spool_ids(db: AsyncSession, user_id: int) -> set[int]:
    """Spools sitting in the slots of other members' printers shared with the person."""
    return await _shared_printer_slot_values(db, user_id, MaterialSlotAssignment.spool_id)


def held_spool_filter(user_id: int) -> ColumnElement[bool]:
    """A spool that is the person's own, or sits in one of the person's slots."""
    return or_(
        UserSpool.user_id == user_id,
        exists().where(
            MaterialSlotAssignment.spool_id == UserSpool.id,
            MaterialSlotAssignment.user_id == user_id,
            MaterialSlotAssignment.active.is_(True),
        ),
        exists().where(
            PresetGateState.spool_id == UserSpool.id,
            PresetGateState.user_id == user_id,
        ),
    )
