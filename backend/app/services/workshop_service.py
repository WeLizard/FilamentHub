"""The family workshop: who is in it, and the access rule for its printers.

A workshop has one set of printers and one set of spools: everything its
members own serves all of them (``workshop_scope``). Ownership never moves:
a printer, its keys and address, a spool and a preset stay with the account
that added them, and leaving takes them back. Every read and write on another
member's printer goes through ``printer_owner``: there is no other way in.
When someone leaves, spools sitting in another account's slots go back to
their owner's shelf, so no account is left holding another's.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import (
    ERR_DEVICE_NOT_FOUND,
    ERR_EMAIL_NOT_VERIFIED,
    ERR_WORKSHOP_ADMIN_REQUIRED,
    ERR_WORKSHOP_ALREADY_MEMBER,
    ERR_WORKSHOP_INVITE_EXISTS,
    ERR_WORKSHOP_INVITE_NOT_FOUND,
    ERR_WORKSHOP_LAST_ADMIN,
    ERR_WORKSHOP_MEMBER_LIMIT,
    ERR_WORKSHOP_NOT_FOUND,
    ERR_WORKSHOP_TRIAL_UNAVAILABLE,
    raise_error,
)
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_gate_state import PresetGateState
from app.models.spool_collection import SpoolCollection, SpoolCollectionMember
from app.models.user import User, UserRole
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.models.workshop import (
    WORKSHOP_MAX_MEMBERS,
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
    WorkshopMemberResponse,
    WorkshopOverviewResponse,
    WorkshopPendingInviteResponse,
    WorkshopResponse,
)
from app.services.spool_service import (
    build_spool_responses,
    name_spool_owners,
    release_spool_location,
)
from app.services.workshop_scope import held_spool_filter, shared_printer_spool_ids

INVITE_LIFETIME = timedelta(days=7)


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
            members=[
                WorkshopMemberResponse(
                    id=item.id,
                    user_id=item.user_id,
                    name=item.user.username,
                    role=item.role,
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
            limits=WorkshopLimits(members=WORKSHOP_MAX_MEMBERS),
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
    # both directions: everyone takes their own with them.
    await _release_foreign_spools(db, involving_user_id=target.user_id)
    await _drop_foreign_folder_entries(db, target.user_id)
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


async def _drop_foreign_folder_entries(db: AsyncSession, user_id: int) -> None:
    """Take other accounts' spools out of the person's folders, and the
    person's spools out of other accounts' folders."""
    rows = await db.execute(
        select(SpoolCollectionMember.collection_id, SpoolCollectionMember.spool_id)
        .join(SpoolCollection, SpoolCollection.id == SpoolCollectionMember.collection_id)
        .join(UserSpool, UserSpool.id == SpoolCollectionMember.spool_id)
        .where(
            SpoolCollection.user_id != UserSpool.user_id,
            or_(SpoolCollection.user_id == user_id, UserSpool.user_id == user_id),
        )
    )
    for collection_id, spool_id in rows.all():
        await db.execute(
            delete(SpoolCollectionMember).where(
                SpoolCollectionMember.collection_id == collection_id,
                SpoolCollectionMember.spool_id == spool_id,
            )
        )


# --------------------------------------------------------------------------- #
# Printers
# --------------------------------------------------------------------------- #
async def printer_owner(
    db: AsyncSession, user: User, printer_id: int, *, write: bool = False
) -> User:
    """The one access rule for a printer: the account it is worked on as.

    A person works on their own printer as themselves, and on another member's
    printer as its owner: everything set up on it (profiles, material systems,
    slots, presets in the slots) is the owner's and serves every member.
    Removing the printer and its connection keys stay with the owner; those
    paths keep asking for the person's own printer. Anything outside the
    person's workshop is "not found", so its existence is not revealed.

    ``write`` holds the membership until the caller commits, so a member who
    is being removed cannot finish a change started before the removal.
    """
    printer = await db.scalar(select(UserPrinterDevice).where(UserPrinterDevice.id == printer_id))
    if printer is None:
        raise_error(404, ERR_DEVICE_NOT_FOUND)
    if printer.user_id == user.id:
        return user
    member = await get_membership(db, user.id, lock=write)
    owner_member = (
        await db.scalar(
            select(WorkshopMember)
            .where(
                WorkshopMember.user_id == printer.user_id,
                WorkshopMember.workshop_id == member.workshop_id,
            )
            .options(selectinload(WorkshopMember.user))
        )
        if member is not None
        else None
    )
    if owner_member is None:
        raise_error(404, ERR_DEVICE_NOT_FOUND)
    return owner_member.user


async def held_spools(db: AsyncSession, user: User) -> list[SpoolResponse]:
    """Other accounts' spools that sit in printers the person works with right now."""
    in_shared = await shared_printer_spool_ids(db, user.id)
    rows = await db.execute(
        select(UserSpool)
        .where(
            or_(held_spool_filter(user.id), UserSpool.id.in_(in_shared)),
            UserSpool.user_id != user.id,
        )
        .order_by(UserSpool.id)
    )
    return await name_spool_owners(
        db, await build_spool_responses(db, list(rows.scalars())), user.id
    )
