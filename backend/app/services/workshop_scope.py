"""What a person reaches through their workshop.

A workshop has one set of printers and one set of spools: everything its
members own is common to all of them (owner decision 2026-12-09). Outside a
workshop a person reaches only their own, so every caller behaves exactly as
before. Ownership itself never moves: leaving a workshop takes one's printers
and spools back.

A spool that already sits in someone else's slot stays reachable to that
slot's owner for as long as it sits there: the printer has to read it, count
what it uses and let it go. ``held_spool_filter`` is that rule.

Only models are imported here: the spool and assignment services use this
module, and the workshop service uses them.
"""

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_gate_state import PresetGateState
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.models.workshop import WORKSHOP_ROLE_ADMIN, WorkshopMember


async def workshop_peer_ids(db: AsyncSession, user_id: int) -> set[int]:
    """The person and everyone in their workshop; the person alone outside one."""
    workshop_id = await db.scalar(
        select(WorkshopMember.workshop_id).where(WorkshopMember.user_id == user_id)
    )
    if workshop_id is None:
        return {user_id}
    rows = await db.execute(
        select(WorkshopMember.user_id).where(WorkshopMember.workshop_id == workshop_id)
    )
    return {user_id} | {int(member_id) for member_id in rows.scalars()}


async def may_remove_for(db: AsyncSession, user_id: int, owner_id: int) -> bool:
    """Whether the person may delete something the owner added.

    The owner always may; so may an administrator of the owner's workshop.
    """
    if user_id == owner_id:
        return True
    rows = await db.execute(
        select(WorkshopMember.user_id, WorkshopMember.workshop_id, WorkshopMember.role).where(
            WorkshopMember.user_id.in_((user_id, owner_id))
        )
    )
    found = {int(member_id): (workshop_id, role) for member_id, workshop_id, role in rows.all()}
    me, owner = found.get(user_id), found.get(owner_id)
    return (
        me is not None
        and owner is not None
        and me[0] == owner[0]
        and me[1] == WORKSHOP_ROLE_ADMIN
    )


async def printer_scope(db: AsyncSession, printer: UserPrinterDevice) -> tuple[set[int], set[int]]:
    """``(spool_owner_ids, slot_owner_ids)`` for a move into this printer.

    The first are the accounts whose spools may be put into it. The second are
    the accounts whose slots such a spool may be coming from, so that the move
    locks and updates them too. Both are the printer owner's workshop.
    """
    peers = await workshop_peer_ids(db, printer.user_id)
    return set(peers), set(peers)


async def visible_printer_clause(db: AsyncSession, user_id: int) -> ColumnElement[bool]:
    """Printers the person works with: those of everyone in their workshop."""
    peers = await workshop_peer_ids(db, user_id)
    if len(peers) == 1:
        return UserPrinterDevice.user_id == user_id
    return UserPrinterDevice.user_id.in_(peers)


async def visible_spool_clause(db: AsyncSession, user_id: int) -> ColumnElement[bool]:
    """Spools the person works with: those of everyone in their workshop."""
    peers = await workshop_peer_ids(db, user_id)
    if len(peers) == 1:
        return UserSpool.user_id == user_id
    return UserSpool.user_id.in_(peers)


async def _shared_printer_slot_values(db: AsyncSession, user_id: int, column) -> set[int]:
    """One column of the active slot assignments on other members' printers."""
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
    """Presets sitting in the slots of other members' printers.

    They are what the workshop's printer is set up with, so they reach the
    person's OrcaSlicer like their own saved presets (owner decision
    2026-12-09: the presets of a shared printer are shared).
    """
    return await _shared_printer_slot_values(db, user_id, MaterialSlotAssignment.preset_id)


async def shared_printer_spool_ids(db: AsyncSession, user_id: int) -> set[int]:
    """Spools sitting in the slots of other members' printers."""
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
