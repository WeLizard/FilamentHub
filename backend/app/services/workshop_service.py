"""The family workshop: who is in it and what its members may reach.

Ownership never moves. A printer, its keys and addresses, a spool and a preset
stay with the account that added them; membership opens only what the owner
shared. Every read and write on someone else's printer goes through
``printer_owner`` (``shared_printer_owner``): there is no other way in.

A shared printer takes the spools of every member who opened their shelf
(``workshop_scope.printer_scope``). When that stops being true for a spool —
its owner leaves or closes the shelf, or the printer stops being shared — the
spool is taken out of the slot here, so no account is left holding another's.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import (
    ERR_DEVICE_NOT_FOUND,
    ERR_EMAIL_NOT_VERIFIED,
    ERR_SPOOL_NOT_ACCESSIBLE,
    ERR_SPOOL_WEIGHT_CONFLICT,
    ERR_WORKSHOP_ADMIN_REQUIRED,
    ERR_WORKSHOP_ALREADY_MEMBER,
    ERR_WORKSHOP_INVITE_EXISTS,
    ERR_WORKSHOP_INVITE_NOT_FOUND,
    ERR_WORKSHOP_LAST_ADMIN,
    ERR_WORKSHOP_MEMBER_LIMIT,
    ERR_WORKSHOP_NOT_FOUND,
    ERR_WORKSHOP_PRINTER_LIMIT,
    ERR_WORKSHOP_PRINTER_NOT_FOUND,
    ERR_WORKSHOP_TRIAL_UNAVAILABLE,
    raise_error,
)
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_gate_state import PresetGateState
from app.models.user import User, UserRole
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.models.workshop import (
    WORKSHOP_MAX_MEMBERS,
    WORKSHOP_MAX_SHARED_PRINTERS,
    WORKSHOP_ROLE_ADMIN,
    Workshop,
    WorkshopEvent,
    WorkshopInvite,
    WorkshopMember,
)
from app.schemas.spool import SpoolResponse
from app.schemas.workshop import (
    WorkshopInviteResponse,
    WorkshopLimits,
    WorkshopMaterialSystemResponse,
    WorkshopMemberResponse,
    WorkshopOverviewResponse,
    WorkshopOwnPrinterResponse,
    WorkshopPendingInviteResponse,
    WorkshopPrinterResponse,
    WorkshopResponse,
    WorkshopShelfOwnerResponse,
    WorkshopShelfResponse,
    WorkshopSlotResponse,
)
from app.services.spool_service import (
    build_spool_responses,
    release_spool_location,
    set_spool_used_weight,
)
from app.services.spool_shelf_filters import AVAILABLE_STATES
from app.services.workshop_scope import (
    held_spool_filter,
    printer_scope,
    shared_printer_spool_ids,
)

INVITE_LIFETIME = timedelta(days=7)
# A member's shelf as the others see it carries at most this many spools.
SHELF_SPOOLS_PER_MEMBER = 300


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _email(value: str) -> str:
    return value.strip().lower()


def can_create_workshop(user: User) -> bool:
    """Trial: only a site administrator starts a workshop; anyone can be invited."""
    return user.role == UserRole.ADMIN


async def get_membership(
    db: AsyncSession, user_id: int, *, lock: bool = False
) -> WorkshopMember | None:
    query = select(WorkshopMember).where(WorkshopMember.user_id == user_id)
    if lock:
        # Held until the caller's write commits: a removal waits for it, so a
        # removed member cannot finish a write started before the removal.
        query = query.with_for_update(read=True)
    return await db.scalar(query)


async def _require_membership(db: AsyncSession, user: User) -> WorkshopMember:
    member = await get_membership(db, user.id)
    if member is None:
        raise_error(404, ERR_WORKSHOP_NOT_FOUND)
    return member


async def _require_admin(db: AsyncSession, user: User) -> WorkshopMember:
    member = await _require_membership(db, user)
    if member.role != WORKSHOP_ROLE_ADMIN:
        raise_error(403, ERR_WORKSHOP_ADMIN_REQUIRED)
    return member


async def _members(db: AsyncSession, workshop_id: int) -> list[WorkshopMember]:
    result = await db.execute(
        select(WorkshopMember)
        .where(WorkshopMember.workshop_id == workshop_id)
        .options(selectinload(WorkshopMember.user))
        .order_by(WorkshopMember.created_at, WorkshopMember.id)
    )
    members = list(result.scalars().all())
    if members and not any(item.role == WORKSHOP_ROLE_ADMIN for item in members):
        # The last administrator's account was deleted: the longest-standing
        # member takes over, so the workshop is never left without one.
        members[0].role = WORKSHOP_ROLE_ADMIN
        await db.flush()
    return members


async def _pending_invites(db: AsyncSession, workshop_id: int) -> list[WorkshopInvite]:
    result = await db.execute(
        select(WorkshopInvite)
        .where(
            WorkshopInvite.workshop_id == workshop_id,
            WorkshopInvite.accepted_at.is_(None),
            WorkshopInvite.revoked_at.is_(None),
            WorkshopInvite.expires_at > _now(),
        )
        .order_by(WorkshopInvite.created_at, WorkshopInvite.id)
    )
    return list(result.scalars().all())


async def _shared_printer_count(db: AsyncSession, workshop_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(UserPrinterDevice)
            .where(UserPrinterDevice.workshop_id == workshop_id)
        )
        or 0
    )


def _record(
    db: AsyncSession,
    workshop_id: int,
    action: str,
    actor: User,
    *,
    target_user_id: int | None = None,
    physical_printer_id: int | None = None,
) -> None:
    db.add(
        WorkshopEvent(
            workshop_id=workshop_id,
            action=action,
            actor_user_id=actor.id,
            target_user_id=target_user_id,
            physical_printer_id=physical_printer_id,
        )
    )


async def _release_foreign_spools(
    db: AsyncSession,
    *,
    involving_user_id: int | None = None,
    of_spool_owner_id: int | None = None,
    in_printer_id: int | None = None,
) -> None:
    """Take spools out of slots that belong to another account.

    ``involving_user_id``: the person is on either side, as the spool's owner
    or the slot's. ``of_spool_owner_id``: only that person's spools, wherever
    they sit. ``in_printer_id``: only that printer's slots. Each spool goes
    back to its owner's shelf; nothing else about it changes.
    """

    def narrowed(holder_user_id, printer_column):
        conditions = [holder_user_id != UserSpool.user_id]
        if involving_user_id is not None:
            conditions.append(
                or_(holder_user_id == involving_user_id, UserSpool.user_id == involving_user_id)
            )
        if of_spool_owner_id is not None:
            conditions.append(UserSpool.user_id == of_spool_owner_id)
        if in_printer_id is not None:
            conditions.append(printer_column == in_printer_id)
        return and_(*conditions)

    assigned = await db.execute(
        select(UserSpool)
        .join(MaterialSlotAssignment, MaterialSlotAssignment.spool_id == UserSpool.id)
        .join(MaterialSlot, MaterialSlot.id == MaterialSlotAssignment.material_slot_id)
        .join(MaterialSystem, MaterialSystem.id == MaterialSlot.material_system_id)
        .where(narrowed(MaterialSlotAssignment.user_id, MaterialSystem.physical_printer_id))
    )
    legacy = await db.execute(
        select(UserSpool)
        .join(PresetGateState, PresetGateState.spool_id == UserSpool.id)
        .where(narrowed(PresetGateState.user_id, PresetGateState.device_id))
    )
    spools = {spool.id: spool for spool in [*assigned.scalars(), *legacy.scalars()]}
    for spool_id in sorted(spools):
        await release_spool_location(db, spools[spool_id])
    if spools:
        await db.flush()


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #
async def overview(db: AsyncSession, user: User) -> WorkshopOverviewResponse:
    member = await get_membership(db, user.id)
    own = await db.execute(
        select(UserPrinterDevice)
        .where(UserPrinterDevice.user_id == user.id)
        .order_by(UserPrinterDevice.created_at, UserPrinterDevice.id)
    )
    own_printers = list(own.scalars().all())
    workshop: WorkshopResponse | None = None
    pending: list[WorkshopPendingInviteResponse] = []
    if member is not None:
        members = await _members(db, member.workshop_id)
        me = next(item for item in members if item.user_id == user.id)
        invites = (
            await _pending_invites(db, member.workshop_id)
            if me.role == WORKSHOP_ROLE_ADMIN
            else []
        )
        workshop = WorkshopResponse(
            id=member.workshop_id,
            my_role=me.role,
            my_share_spools=me.share_spools,
            members=[
                WorkshopMemberResponse(
                    id=item.id,
                    user_id=item.user_id,
                    name=item.user.username,
                    role=item.role,
                    share_spools=item.share_spools,
                    is_me=item.user_id == user.id,
                    joined_at=item.created_at,
                )
                for item in members
            ],
            invites=[
                WorkshopInviteResponse(
                    id=item.id, email=item.email, role=item.role, expires_at=item.expires_at
                )
                for item in invites
            ],
            shared_printer_count=await _shared_printer_count(db, member.workshop_id),
            limits=WorkshopLimits(
                members=WORKSHOP_MAX_MEMBERS, shared_printers=WORKSHOP_MAX_SHARED_PRINTERS
            ),
        )
    else:
        result = await db.execute(
            select(WorkshopInvite, User.username)
            .outerjoin(User, User.id == WorkshopInvite.invited_by_user_id)
            .where(
                WorkshopInvite.email == _email(user.email),
                WorkshopInvite.accepted_at.is_(None),
                WorkshopInvite.revoked_at.is_(None),
                WorkshopInvite.expires_at > _now(),
            )
            .order_by(WorkshopInvite.created_at.desc(), WorkshopInvite.id.desc())
        )
        pending = [
            WorkshopPendingInviteResponse(
                id=invite.id, invited_by_name=name, role=invite.role, expires_at=invite.expires_at
            )
            for invite, name in result.all()
        ]
    return WorkshopOverviewResponse(
        can_create=member is None and can_create_workshop(user),
        workshop=workshop,
        pending_invites=pending,
        my_printers=[
            WorkshopOwnPrinterResponse(
                id=printer.id,
                name=printer.name,
                shared=member is not None and printer.workshop_id == member.workshop_id,
            )
            for printer in own_printers
        ],
    )


# --------------------------------------------------------------------------- #
# People
# --------------------------------------------------------------------------- #
async def create_workshop(db: AsyncSession, user: User) -> None:
    if not can_create_workshop(user):
        raise_error(403, ERR_WORKSHOP_TRIAL_UNAVAILABLE)
    if await get_membership(db, user.id) is not None:
        raise_error(409, ERR_WORKSHOP_ALREADY_MEMBER)
    workshop = Workshop(created_by_user_id=user.id)
    db.add(workshop)
    await db.flush()
    db.add(WorkshopMember(workshop_id=workshop.id, user_id=user.id, role=WORKSHOP_ROLE_ADMIN))
    _record(db, workshop.id, "created", user, target_user_id=user.id)
    await db.flush()


async def invite(db: AsyncSession, user: User, email: str, role: str) -> None:
    admin = await _require_admin(db, user)
    email = _email(email)
    members = await _members(db, admin.workshop_id)
    if any(_email(item.user.email) == email for item in members):
        raise_error(409, ERR_WORKSHOP_ALREADY_MEMBER)
    pending = await _pending_invites(db, admin.workshop_id)
    if any(item.email == email for item in pending):
        raise_error(409, ERR_WORKSHOP_INVITE_EXISTS)
    # An unanswered invitation holds a place, or two of them could be
    # accepted into the last one.
    if len(members) + len(pending) >= WORKSHOP_MAX_MEMBERS:
        raise_error(409, ERR_WORKSHOP_MEMBER_LIMIT, {"limit": WORKSHOP_MAX_MEMBERS})
    db.add(
        WorkshopInvite(
            workshop_id=admin.workshop_id,
            email=email,
            role=role,
            invited_by_user_id=user.id,
            expires_at=_now() + INVITE_LIFETIME,
        )
    )
    _record(db, admin.workshop_id, "invited", user)
    await db.flush()


async def revoke_invite(db: AsyncSession, user: User, invite_id: int) -> None:
    admin = await _require_admin(db, user)
    found = await db.scalar(
        select(WorkshopInvite).where(
            WorkshopInvite.id == invite_id,
            WorkshopInvite.workshop_id == admin.workshop_id,
            WorkshopInvite.accepted_at.is_(None),
            WorkshopInvite.revoked_at.is_(None),
        )
    )
    if found is None:
        raise_error(404, ERR_WORKSHOP_INVITE_NOT_FOUND)
    found.revoked_at = _now()
    _record(db, admin.workshop_id, "invite_revoked", user)
    await db.flush()


async def _own_pending_invite(db: AsyncSession, user: User, invite_id: int) -> WorkshopInvite:
    found = await db.scalar(
        select(WorkshopInvite)
        .where(
            WorkshopInvite.id == invite_id,
            WorkshopInvite.email == _email(user.email),
            WorkshopInvite.accepted_at.is_(None),
            WorkshopInvite.revoked_at.is_(None),
            WorkshopInvite.expires_at > _now(),
        )
        .with_for_update()
    )
    if found is None:
        raise_error(404, ERR_WORKSHOP_INVITE_NOT_FOUND)
    return found


async def accept_invite(db: AsyncSession, user: User, invite_id: int) -> None:
    # The invitation is addressed to an e-mail: only its proven holder accepts.
    if not user.email_verified:
        raise_error(403, ERR_EMAIL_NOT_VERIFIED)
    found = await _own_pending_invite(db, user, invite_id)
    if await get_membership(db, user.id) is not None:
        raise_error(409, ERR_WORKSHOP_ALREADY_MEMBER)
    members = await _members(db, found.workshop_id)
    if len(members) >= WORKSHOP_MAX_MEMBERS:
        raise_error(409, ERR_WORKSHOP_MEMBER_LIMIT, {"limit": WORKSHOP_MAX_MEMBERS})
    found.accepted_at = _now()
    db.add(WorkshopMember(workshop_id=found.workshop_id, user_id=user.id, role=found.role))
    _record(db, found.workshop_id, "joined", user, target_user_id=user.id)
    await db.flush()


async def decline_invite(db: AsyncSession, user: User, invite_id: int) -> None:
    found = await _own_pending_invite(db, user, invite_id)
    found.revoked_at = _now()
    _record(db, found.workshop_id, "invite_declined", user, target_user_id=user.id)
    await db.flush()


async def _target_member(db: AsyncSession, workshop_id: int, member_id: int) -> WorkshopMember:
    target = await db.scalar(
        select(WorkshopMember)
        .where(WorkshopMember.id == member_id, WorkshopMember.workshop_id == workshop_id)
        .with_for_update()
    )
    if target is None:
        raise_error(404, ERR_WORKSHOP_NOT_FOUND)
    return target


async def _other_admins(db: AsyncSession, workshop_id: int, member_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(WorkshopMember)
            .where(
                WorkshopMember.workshop_id == workshop_id,
                WorkshopMember.role == WORKSHOP_ROLE_ADMIN,
                WorkshopMember.id != member_id,
            )
        )
        or 0
    )


async def set_member_role(db: AsyncSession, user: User, member_id: int, role: str) -> None:
    admin = await _require_admin(db, user)
    target = await _target_member(db, admin.workshop_id, member_id)
    if target.role == role:
        return
    if role != WORKSHOP_ROLE_ADMIN and not await _other_admins(db, admin.workshop_id, target.id):
        raise_error(409, ERR_WORKSHOP_LAST_ADMIN)
    target.role = role
    _record(db, admin.workshop_id, "role_" + role, user, target_user_id=target.user_id)
    await db.flush()


async def remove_member(db: AsyncSession, user: User, member_id: int) -> None:
    """Remove someone, or leave. Access ends here; everyone keeps their own data."""
    me = await _require_membership(db, user)
    target = await _target_member(db, me.workshop_id, member_id)
    leaving = target.user_id == user.id
    if not leaving and me.role != WORKSHOP_ROLE_ADMIN:
        raise_error(403, ERR_WORKSHOP_ADMIN_REQUIRED)
    workshop_id = me.workshop_id
    others = int(
        await db.scalar(
            select(func.count())
            .select_from(WorkshopMember)
            .where(WorkshopMember.workshop_id == workshop_id, WorkshopMember.id != target.id)
        )
        or 0
    )
    if (
        others
        and target.role == WORKSHOP_ROLE_ADMIN
        and not await _other_admins(db, workshop_id, target.id)
    ):
        raise_error(409, ERR_WORKSHOP_LAST_ADMIN)
    # Spools sitting in another account's slots go back to their shelves, in
    # both directions, before the printers stop being shared.
    await _release_foreign_spools(db, involving_user_id=target.user_id)
    # The printers of the one who goes stop being shared; nothing is deleted.
    await db.execute(
        update(UserPrinterDevice)
        .where(
            UserPrinterDevice.workshop_id == workshop_id,
            UserPrinterDevice.user_id == target.user_id,
        )
        .values(workshop_id=None)
    )
    _record(
        db, workshop_id, "left" if leaving else "removed", user, target_user_id=target.user_id
    )
    await db.delete(target)
    await db.flush()
    if not others:
        # Nobody is left: the workshop goes with its unanswered invitations.
        workshop = await db.get(Workshop, workshop_id)
        if workshop is not None:
            await db.delete(workshop)
            await db.flush()


async def set_share_spools(db: AsyncSession, user: User, share: bool) -> None:
    member = await _require_membership(db, user)
    if member.share_spools != share:
        if not share:
            # A closed shelf takes its spools back out of the others' printers.
            await _release_foreign_spools(db, of_spool_owner_id=user.id)
        member.share_spools = share
        _record(
            db, member.workshop_id, "shelf_shared" if share else "shelf_hidden", user,
            target_user_id=user.id,
        )
        await db.flush()


# --------------------------------------------------------------------------- #
# Shared printers
# --------------------------------------------------------------------------- #
async def set_printer_shared(db: AsyncSession, user: User, printer_id: int, shared: bool) -> None:
    member = await _require_membership(db, user)
    printer = await db.scalar(
        select(UserPrinterDevice).where(UserPrinterDevice.id == printer_id).with_for_update()
    )
    mine = printer is not None and printer.user_id == user.id
    in_workshop = printer is not None and printer.workshop_id == member.workshop_id
    if printer is None or not (mine or in_workshop):
        raise_error(404, ERR_WORKSHOP_PRINTER_NOT_FOUND)
    if shared:
        # Only the owner offers a printer; an administrator may only take it back.
        if not mine:
            raise_error(404, ERR_WORKSHOP_PRINTER_NOT_FOUND)
        if in_workshop:
            return
        if await _shared_printer_count(db, member.workshop_id) >= WORKSHOP_MAX_SHARED_PRINTERS:
            raise_error(
                409, ERR_WORKSHOP_PRINTER_LIMIT, {"limit": WORKSHOP_MAX_SHARED_PRINTERS}
            )
        printer.workshop_id = member.workshop_id
        action = "printer_shared"
    else:
        if not in_workshop:
            return
        if not mine and member.role != WORKSHOP_ROLE_ADMIN:
            raise_error(403, ERR_WORKSHOP_ADMIN_REQUIRED)
        # The other members' spools leave with the sharing.
        await _release_foreign_spools(db, in_printer_id=printer.id)
        printer.workshop_id = None
        action = "printer_unshared"
    _record(
        db, member.workshop_id, action, user,
        target_user_id=printer.user_id, physical_printer_id=printer.id,
    )
    await db.flush()


async def shared_printer_owner(
    db: AsyncSession,
    user: User,
    printer_id: int,
    *,
    lock: bool = False,
    not_found: str = ERR_WORKSHOP_PRINTER_NOT_FOUND,
) -> tuple[User, bool]:
    """The owner of a printer the user may use, and whether the owner shares spools.

    The user's own printer answers with the user. Someone else's printer
    answers only while both are members of the workshop it is shared with;
    anything else is "not found", so its existence is not revealed.
    """
    printer = await db.scalar(select(UserPrinterDevice).where(UserPrinterDevice.id == printer_id))
    if printer is None:
        raise_error(404, not_found)
    if printer.user_id == user.id:
        return user, True
    member = await get_membership(db, user.id, lock=lock)
    if member is None or printer.workshop_id is None or printer.workshop_id != member.workshop_id:
        raise_error(404, not_found)
    owner_member = await db.scalar(
        select(WorkshopMember)
        .where(
            WorkshopMember.user_id == printer.user_id,
            WorkshopMember.workshop_id == member.workshop_id,
        )
        .options(selectinload(WorkshopMember.user))
    )
    if owner_member is None:
        raise_error(404, not_found)
    return owner_member.user, owner_member.share_spools


async def printer_owner(
    db: AsyncSession, user: User, printer_id: int, *, write: bool = False
) -> User:
    """The one access rule for a printer: the account it is worked on as.

    A person works on their own printer as themselves, and on a printer shared
    with their workshop as its owner: everything set up on it (profiles,
    material systems, slots, presets in the slots) is the owner's and serves
    every member. Removing the printer and its connection keys stay with the
    owner; those paths keep asking for the person's own printer.

    ``write`` holds the membership until the caller commits, so a member who
    is being removed cannot finish a change started before the removal.
    """
    owner, _shares = await shared_printer_owner(
        db, user, printer_id, lock=write, not_found=ERR_DEVICE_NOT_FOUND
    )
    return owner


# What names a spool that has no catalog filament behind it.
_SPOOL_IDENTITY_EXTRA = ("display_name", "material", "vendor", "color_hex")


def _scrubbed(spool: SpoolResponse) -> SpoolResponse:
    """A spool as another member sees it: what it is and how much is left."""
    extra = {
        key: value
        for key, value in (spool.extra or {}).items()
        if key in _SPOOL_IDENTITY_EXTRA and isinstance(value, str)
    }
    return spool.model_copy(
        update={
            "price": None, "currency": None, "comment": None, "lot_nr": None,
            "purchased_on": None, "extra": extra or None, "collection_ids": [],
        }
    )


async def _printer_cards(
    db: AsyncSession, user: User, printers: list[UserPrinterDevice],
    owners: dict[int, WorkshopMember],
) -> list[WorkshopPrinterResponse]:
    spool_ids = {
        slot.assignment.spool_id
        for printer in printers
        for system in printer.material_systems
        for slot in system.slots
        if slot.assignment is not None and slot.assignment.active and slot.assignment.spool_id
    }
    spools: dict[int, SpoolResponse] = {}
    if spool_ids:
        rows = await db.execute(select(UserSpool).where(UserSpool.id.in_(spool_ids)))
        for response in await build_spool_responses(db, list(rows.scalars().all())):
            spools[response.id] = response if response.user_id == user.id else _scrubbed(response)
    cards = []
    for printer in printers:
        owner = owners[printer.user_id]
        systems = []
        for system in sorted(printer.material_systems, key=lambda item: item.id):
            if not system.active:
                continue
            slots = []
            for slot in sorted(system.slots, key=lambda item: (item.provider_index, item.id)):
                if not slot.active:
                    continue
                assignment = slot.assignment if slot.assignment and slot.assignment.active else None
                spool_id = assignment.spool_id if assignment else None
                slots.append(
                    WorkshopSlotResponse(
                        id=slot.id,
                        provider_index=slot.provider_index,
                        label=slot.label,
                        kind=slot.kind,
                        assignment_revision=slot.assignment_revision,
                        preset_id=assignment.preset_id if assignment else None,
                        spool_id=spool_id,
                        spool=spools.get(spool_id) if spool_id else None,
                    )
                )
            systems.append(
                WorkshopMaterialSystemResponse(
                    id=system.id, name=system.name, kind=system.kind,
                    provider=system.provider, slots=slots,
                )
            )
        cards.append(
            WorkshopPrinterResponse(
                id=printer.id,
                name=printer.name,
                printer_id=printer.printer_id,
                owner_user_id=printer.user_id,
                owner_name=owner.user.username,
                is_mine=printer.user_id == user.id,
                owner_shares_spools=owner.share_spools,
                last_seen_at=printer.last_seen_at,
                material_systems=systems,
            )
        )
    return cards


_PRINTER_CARD_OPTIONS = (
    selectinload(UserPrinterDevice.material_systems)
    .selectinload(MaterialSystem.slots)
    .selectinload(MaterialSlot.assignment),
)


async def list_shared_printers(db: AsyncSession, user: User) -> list[WorkshopPrinterResponse]:
    member = await _require_membership(db, user)
    owners = {item.user_id: item for item in await _members(db, member.workshop_id)}
    result = await db.execute(
        select(UserPrinterDevice)
        .where(
            UserPrinterDevice.workshop_id == member.workshop_id,
            UserPrinterDevice.user_id.in_(owners),
        )
        .options(*_PRINTER_CARD_OPTIONS)
        .order_by(UserPrinterDevice.created_at, UserPrinterDevice.id)
        .execution_options(populate_existing=True)
    )
    return await _printer_cards(db, user, list(result.scalars().all()), owners)


async def get_shared_printer(
    db: AsyncSession, user: User, printer_id: int
) -> WorkshopPrinterResponse:
    cards = [item for item in await list_shared_printers(db, user) if item.id == printer_id]
    if not cards:
        raise_error(404, ERR_WORKSHOP_PRINTER_NOT_FOUND)
    return cards[0]


async def _available_spools(
    db: AsyncSession, owner_id: int, limit: int
) -> tuple[list[SpoolResponse], bool]:
    rows = await db.execute(
        select(UserSpool)
        .where(UserSpool.user_id == owner_id, UserSpool.state.in_(AVAILABLE_STATES))
        .order_by(UserSpool.created_at.desc(), UserSpool.id.desc())
        .limit(limit + 1)
    )
    spools = list(rows.scalars().all())
    return await build_spool_responses(db, spools[:limit]), len(spools) > limit


async def printer_spool_choices(
    db: AsyncSession, user: User, printer_id: int
) -> list[SpoolResponse]:
    """The spools that may go into a shared printer.

    Its owner's and those of every member who opened their shelf; a member
    who closed theirs offers none, their own included. The person's own come
    first and in full, the others' without prices and notes.
    """
    owner, _shares = await shared_printer_owner(db, user, printer_id)
    printer = await db.get(UserPrinterDevice, printer_id)
    spool_owner_ids, _slot_owner_ids = await printer_scope(db, printer)
    if owner.id != user.id:
        # The printer's owner always may use their own spools in it; whether
        # the members may is the owner's shelf switch.
        owner_member = await get_membership(db, owner.id)
        if owner_member is None or not owner_member.share_spools:
            spool_owner_ids.discard(owner.id)
    choices: list[SpoolResponse] = []
    for owner_id in sorted(spool_owner_ids, key=lambda item: (item != user.id, item)):
        spools, _truncated = await _available_spools(db, owner_id, SHELF_SPOOLS_PER_MEMBER)
        usable = [item for item in spools if item.remaining_weight_g > 0]
        choices.extend(usable if owner_id == user.id else [_scrubbed(item) for item in usable])
    return choices


async def held_spools(db: AsyncSession, user: User) -> list[SpoolResponse]:
    """Other members' spools that sit in printers the person works with right now.

    That is the person's own printers and the ones other members share with
    the workshop. The spools come without the prices and notes of their owner.
    """
    in_shared = await shared_printer_spool_ids(db, user.id)
    rows = await db.execute(
        select(UserSpool)
        .where(
            or_(held_spool_filter(user.id), UserSpool.id.in_(in_shared)),
            UserSpool.user_id != user.id,
        )
        .order_by(UserSpool.id)
    )
    return [_scrubbed(item) for item in await build_spool_responses(db, list(rows.scalars()))]


async def correct_shared_spool(
    db: AsyncSession,
    user: User,
    spool_id: int,
    remaining_weight_g: float,
    expected_used_weight_g: float,
) -> SpoolResponse:
    """Set what is left on another member's spool; the history names who did it.

    Any member may do it for a spool on a shelf its owner opened to the
    workshop (owner decision 2026-12-09). The person's own spools go through
    the ordinary spool edit; anything else is "not found".
    """
    member = await _require_membership(db, user)
    spool = await db.scalar(
        select(UserSpool)
        .where(UserSpool.id == spool_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    owner_member = None
    if spool is not None and spool.user_id != user.id:
        owner_member = await db.scalar(
            select(WorkshopMember).where(
                WorkshopMember.user_id == spool.user_id,
                WorkshopMember.workshop_id == member.workshop_id,
            )
        )
    if spool is None or owner_member is None or not owner_member.share_spools:
        raise_error(404, ERR_SPOOL_NOT_ACCESSIBLE, {"spool_id": spool_id})
    if abs(spool.used_weight_g - expected_used_weight_g) > 0.05:
        raise_error(409, ERR_SPOOL_WEIGHT_CONFLICT)
    await set_spool_used_weight(
        db,
        spool,
        spool.initial_weight_g - remaining_weight_g,
        meta={"actor_user_id": user.id, "reason": "workshop_correction"},
    )
    _record(db, member.workshop_id, "spool_corrected", user, target_user_id=spool.user_id)
    await db.commit()
    await db.refresh(spool)
    return _scrubbed((await build_spool_responses(db, [spool]))[0])


async def spool_owner_id(db: AsyncSession, spool_id: int) -> int | None:
    return await db.scalar(select(UserSpool.user_id).where(UserSpool.id == spool_id))


async def shared_shelf(db: AsyncSession, user: User) -> WorkshopShelfResponse:
    """The other members' shelves, for those of them who share."""
    member = await _require_membership(db, user)
    owners = []
    for item in await _members(db, member.workshop_id):
        if item.user_id == user.id or not item.share_spools:
            continue
        spools, truncated = await _available_spools(db, item.user_id, SHELF_SPOOLS_PER_MEMBER)
        owners.append(
            WorkshopShelfOwnerResponse(
                user_id=item.user_id,
                name=item.user.username,
                spools=[_scrubbed(spool) for spool in spools],
                truncated=truncated,
            )
        )
    return WorkshopShelfResponse(owners=owners)
