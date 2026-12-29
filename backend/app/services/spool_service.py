"""Business logic for user spool (filament inventory) management."""

from __future__ import annotations

import base64
import binascii
import json
import math
from collections.abc import Iterable
from datetime import datetime, timezone

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value

from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_FILAMENT_NOT_FOUND,
    ERR_SPOOL_CURSOR_INVALID,
    ERR_SPOOL_EMPTY_ON_CREATE,
    ERR_SPOOL_HAS_RESERVATIONS,
    ERR_SPOOL_LOCATION_CONFLICT,
    ERR_SPOOL_USED_EXCEEDS_INITIAL,
    ERR_SPOOL_WEIGHT_CONFLICT,
    ERR_WORKSHOP_ADMIN_REQUIRED,
    raise_error,
)
from app.models.crm import CrmOrderSpoolReservation
from app.models.filament import Filament
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_gate_state import PresetGateState, PresetGateStateSource
from app.models.preset_usage_event import PresetUsageEventType
from app.models.print_job import PrintJobMaterial
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.schemas.spool import (
    SpoolCreateFields,
    SpoolCreateRequest,
    SpoolFeedResponse,
    SpoolFeedSummary,
    SpoolFilamentInfo,
    SpoolResponse,
    SpoolStateCounts,
    SpoolUpdateRequest,
)
from app.services.spool_material_service import set_spool_filament_with_qr_guard
from app.services.spool_shelf_filters import collection_ids_by_spool, shelf_filters
from app.services.spool_usage_service import record_spool_usage
from app.services.stock_alert_service import refresh_stock_alerts
from app.services.workshop_scope import (
    may_remove_for,
    printer_scope,
    visible_spool_clause,
    workshop_peer_ids,
)


def _read_projected_location(extra: dict) -> tuple[str, int]:
    try:
        printer = json.loads(extra.get("printer_name") or '""')
    except (json.JSONDecodeError, TypeError):
        printer = str(extra.get("printer_name") or "")
    try:
        gate = int(json.loads(extra.get("mmu_gate_map") or "-1"))
    except (json.JSONDecodeError, TypeError, ValueError):
        gate = -1
    return printer, gate


def clear_spool_location_projection(spool: UserSpool) -> None:
    extra = dict(spool.extra or {})
    # Keep the released location as a hint: identical spools of one catalog
    # SKU stay tellable apart by where each one was loaded last.
    printer, gate = _read_projected_location(extra)
    if printer and gate >= 0:
        extra["fhub_last_printer"] = json.dumps(printer)
        extra["fhub_last_gate"] = json.dumps(gate)
        extra["fhub_last_unloaded_at"] = json.dumps(datetime.now(timezone.utc).isoformat())
    extra["printer_name"] = json.dumps("")
    extra["mmu_gate_map"] = json.dumps(-1)
    spool.extra = extra


def set_spool_location_projection(
    spool: UserSpool, device: UserPrinterDevice, gate_index: int
) -> None:
    extra = dict(spool.extra or {})
    extra["printer_name"] = json.dumps(device.printer_hostname or device.name)
    extra["mmu_gate_map"] = json.dumps(gate_index)
    spool.extra = extra


async def lock_spool_row(db: AsyncSession, spool_id: int) -> None:
    """Serialize concurrent moves of the same physical spool (no-op on SQLite)."""
    await db.execute(select(UserSpool.id).where(UserSpool.id == spool_id).with_for_update())


async def lock_material_slots_for_spools(
    db: AsyncSession,
    spool_ids: set[int],
    *,
    user_id: int,
    additional_material_slot_ids: set[int] | None = None,
    slot_owner_ids: set[int] | None = None,
) -> dict[int, MaterialSlot]:
    """Lock one tenant's stable routes involved in a spool move, in ID order.

    Callers lock the physical spool rows first.  Discovering the route IDs is
    safe after that because every desired-assignment writer follows the same
    spool-first order.  The optional IDs cover the destination route before a
    legacy gate row is claimed.

    The tenant is ``user_id`` alone unless ``slot_owner_ids`` names the
    workshop members whose shared printers a spool may be coming from.
    """
    owner_ids = {user_id} | (slot_owner_ids or set())
    material_slot_ids = set(additional_material_slot_ids or ())
    if spool_ids:
        legacy_ids = await db.scalars(
            select(PresetGateState.material_slot_id).where(
                PresetGateState.user_id.in_(owner_ids),
                PresetGateState.spool_id.in_(spool_ids),
                PresetGateState.material_slot_id.is_not(None),
            )
        )
        material_slot_ids.update(legacy_ids.all())
        assignment_ids = await db.scalars(
            select(MaterialSlotAssignment.material_slot_id).where(
                MaterialSlotAssignment.user_id.in_(owner_ids),
                MaterialSlotAssignment.spool_id.in_(spool_ids),
            )
        )
        material_slot_ids.update(assignment_ids.all())
    if not material_slot_ids:
        return {}
    material_slots = list(
        (
            await db.scalars(
                select(MaterialSlot)
                .where(
                    MaterialSlot.id.in_(material_slot_ids),
                    MaterialSlot.user_id.in_(owner_ids),
                )
                .order_by(MaterialSlot.id)
                .with_for_update()
            )
        ).all()
    )
    return {slot.id: slot for slot in material_slots}


async def material_slot_ids_for_gate(
    db: AsyncSession,
    *,
    device_id: int,
    gate_index: int,
) -> set[int]:
    """Resolve legacy provider coordinates to their stable feed-route IDs."""
    return set(
        (
            await db.scalars(
                select(MaterialSlot.id)
                .join(MaterialSystem, MaterialSystem.id == MaterialSlot.material_system_id)
                .where(
                    MaterialSystem.physical_printer_id == device_id,
                    MaterialSystem.active.is_(True),
                    MaterialSlot.provider_index == gate_index,
                    MaterialSlot.active.is_(True),
                )
            )
        ).all()
    )


async def shelf_spool_if_unassigned(db: AsyncSession, spool: UserSpool) -> None:
    """Return a spool to the shelf once it has no current slot binding."""
    # The binding was usually cleared a moment ago and is not saved yet: the query
    # below would still find it and leave the spool "in the printer" for good.
    await db.flush()
    if await spool_has_gate_assignment(db, spool.id):
        return
    clear_spool_location_projection(spool)
    if spool.state not in {UserSpoolState.archived, UserSpoolState.empty}:
        spool.state = UserSpoolState.shelf
    await refresh_stock_alerts(db, spool)


async def assign_spool_to_gate(
    db: AsyncSession,
    *,
    user_id: int,
    spool: UserSpool,
    device: UserPrinterDevice,
    gate_index: int,
    source: PresetGateStateSource,
) -> tuple[PresetGateState, int | None]:
    """Atomically move a physical spool into a specific device slot.

    Locks the spool row, releases every previous binding of this spool,
    then claims the target gate; a spool displaced from the target gate
    goes back to the shelf. Does not commit. Raises 409 when a concurrent
    move wins the race (unique index on active spool_id is the backstop).
    """
    displaced_spool_id = await db.scalar(
        select(PresetGateState.spool_id).where(
            PresetGateState.device_id == device.id,
            PresetGateState.gate_index == gate_index,
        )
    )
    involved_spool_ids = {
        spool_id for spool_id in {spool.id, displaced_spool_id} if spool_id is not None
    }
    for spool_id in sorted(involved_spool_ids):
        await lock_spool_row(db, spool_id)

    from app.services.material_contract_service import ensure_material_topology

    await ensure_material_topology(
        db,
        device,
        gate_indices={gate_index},
        sync_legacy_assignments=False,
    )
    target_material_slot_ids = await material_slot_ids_for_gate(
        db, device_id=device.id, gate_index=gate_index
    )
    _spool_owner_ids, slot_owner_ids = await printer_scope(db, device)
    await lock_material_slots_for_spools(
        db,
        involved_spool_ids,
        user_id=user_id,
        additional_material_slot_ids=target_material_slot_ids,
        slot_owner_ids=slot_owner_ids,
    )

    await clear_spool_gate_assignments(
        db,
        spool,
        source=source,
        except_device_id=device.id,
        except_gate_index=gate_index,
        except_material_slot_id=min(target_material_slot_ids, default=None),
    )
    # Old bindings must hit the DB before the new one to satisfy the
    # single-location unique index within the transaction.
    await db.flush()

    target_result = await db.execute(
        select(PresetGateState)
        .where(
            PresetGateState.device_id == device.id,
            PresetGateState.gate_index == gate_index,
        )
        .with_for_update()
    )
    target_state = target_result.scalars().first()
    displaced_spool_id = target_state.spool_id if target_state is not None else None
    now = datetime.now(timezone.utc)

    if target_state is None:
        target_state = PresetGateState(
            user_id=user_id,
            device_id=device.id,
            gate_index=gate_index,
            preset_id=None,
            spool_id=spool.id,
            source=source,
            source_ts=now,
            is_active=True,
        )
        db.add(target_state)
    else:
        target_state.spool_id = spool.id
        target_state.source = source
        target_state.source_ts = now
        target_state.is_active = True

    try:
        await db.flush()
    except IntegrityError:
        raise_error(409, ERR_SPOOL_LOCATION_CONFLICT)

    await ensure_material_topology(db, device, gate_indices={gate_index})

    if displaced_spool_id is not None and displaced_spool_id != spool.id:
        # The gate itself named this spool; in a shared printer it may be
        # another member's.
        displaced_result = await db.execute(
            select(UserSpool).where(UserSpool.id == displaced_spool_id)
        )
        displaced_spool = displaced_result.scalars().first()
        if displaced_spool is not None:
            await shelf_spool_if_unassigned(db, displaced_spool)

    set_spool_location_projection(spool, device, gate_index)
    spool.state = UserSpoolState.active
    await refresh_stock_alerts(db, spool)
    return target_state, displaced_spool_id


async def release_spool_location(
    db: AsyncSession,
    spool: UserSpool,
    *,
    source: PresetGateStateSource = PresetGateStateSource.web_manual,
) -> None:
    """Atomically take a physical spool off any slot (shelf semantics).

    Does not commit; keeps archived/empty state untouched.
    """
    await lock_spool_row(db, spool.id)
    await clear_spool_gate_assignments(db, spool, source=source)
    await db.flush()
    clear_spool_location_projection(spool)
    if spool.state not in {UserSpoolState.archived, UserSpoolState.empty}:
        spool.state = UserSpoolState.shelf
    await refresh_stock_alerts(db, spool)


async def clear_spool_gate_assignments(
    db: AsyncSession,
    spool: UserSpool,
    *,
    source: PresetGateStateSource = PresetGateStateSource.web_manual,
    except_device_id: int | None = None,
    except_gate_index: int | None = None,
    except_material_slot_id: int | None = None,
) -> int:
    """Clear current slot bindings for a physical spool without committing."""
    await lock_spool_row(db, spool.id)
    # A shared spool may sit in a printer of another workshop member.
    locked_material_slots = await lock_material_slots_for_spools(
        db,
        {spool.id},
        user_id=spool.user_id,
        slot_owner_ids=await workshop_peer_ids(db, spool.user_id),
    )

    assignment_result = await db.execute(
        select(MaterialSlotAssignment)
        .where(MaterialSlotAssignment.spool_id == spool.id)
        .with_for_update()
    )
    assignments = list(assignment_result.scalars().all())

    result = await db.execute(
        select(PresetGateState).where(PresetGateState.spool_id == spool.id).with_for_update()
    )
    states = list(result.scalars().all())
    now = datetime.now(timezone.utc)
    cleared = 0
    revision_slot_ids: set[int] = set()
    for gate_state in states:
        if (
            except_device_id is not None
            and except_gate_index is not None
            and gate_state.device_id == except_device_id
            and gate_state.gate_index == except_gate_index
        ):
            continue
        gate_state.spool_id = None
        gate_state.source = source
        gate_state.source_ts = now
        gate_state.is_active = True
        if gate_state.material_slot_id is not None:
            revision_slot_ids.add(gate_state.material_slot_id)
        cleared += 1

    for assignment in assignments:
        if assignment.material_slot_id == except_material_slot_id:
            continue
        assignment.spool_id = None
        assignment.source = source.value
        assignment.source_ts = now
        revision_slot_ids.add(assignment.material_slot_id)
        if assignment.preset_id is None:
            await db.delete(assignment)
            material_slot = locked_material_slots.get(assignment.material_slot_id)
            if material_slot is not None:
                set_committed_value(material_slot, "assignment", None)
        cleared += 1

    for material_slot_id in revision_slot_ids:
        material_slot = locked_material_slots.get(material_slot_id)
        if material_slot is not None:
            material_slot.assignment_revision += 1

    if cleared:
        clear_spool_location_projection(spool)
    return cleared


async def spool_has_gate_assignment(db: AsyncSession, spool_id: int) -> bool:
    result = await db.execute(
        select(PresetGateState.id).where(PresetGateState.spool_id == spool_id).limit(1)
    )
    if result.scalar_one_or_none() is not None:
        return True
    assignment_result = await db.execute(
        select(MaterialSlotAssignment.id)
        .where(MaterialSlotAssignment.spool_id == spool_id)
        .limit(1)
    )
    return assignment_result.scalar_one_or_none() is not None


def _validate_spool_weights(initial_weight_g: float, used_weight_g: float) -> None:
    if used_weight_g > initial_weight_g:
        raise_error(400, ERR_SPOOL_USED_EXCEEDS_INITIAL)


async def _load_filament_info(db: AsyncSession, filament_id: int) -> Filament | None:
    result = await db.execute(
        select(Filament).options(joinedload(Filament.brand)).where(Filament.id == filament_id)
    )
    return result.unique().scalars().first()


def _build_response(spool: UserSpool, filament: Filament | None) -> SpoolResponse:
    fil_info: SpoolFilamentInfo | None = None
    if filament is not None:
        fil_info = SpoolFilamentInfo(
            id=filament.id,
            name=filament.name,
            material_type=filament.material_type,
            color_name=filament.color_name,
            color_hex=filament.color_hex,
            brand_name=filament.brand.name if filament.brand is not None else None,
            price_per_kg=filament.price_per_kg,
            currency=filament.brand.currency if filament.brand is not None else None,
            required_nozzle_hrc=filament.required_nozzle_hrc,
            qr_code=filament.qr_code,
            visual_settings=filament.visual_settings,
        )
    extra = dict(spool.extra or {})
    ref = spool.compat_filament_ref
    if filament is None and ref is not None:
        imported = ref.latest_payload or {}
        vendor = imported.get("vendor")
        for key, value in {
            "display_name": imported.get("name"),
            "material": imported.get("material"),
            "vendor": vendor.get("name") if isinstance(vendor, dict) else imported.get("brand_name"),
            "color_hex": imported.get("color_hex"),
        }.items():
            if value is not None and not extra.get(key):
                extra[key] = value
    raw_currency = extra.get("currency")
    currency = raw_currency if isinstance(raw_currency, str) and raw_currency else None
    return SpoolResponse(
        id=spool.id,
        user_id=spool.user_id,
        filament_id=spool.filament_id,
        preferred_preset_id=spool.preferred_preset_id,
        compat_import_id=spool.compat_import_id,
        empty_spool_weight_g=spool.empty_spool_weight_g,
        filament=fil_info,
        initial_weight_g=spool.initial_weight_g,
        used_weight_g=spool.used_weight_g,
        remaining_weight_g=spool.remaining_weight_g,
        remaining_pct=spool.remaining_pct,
        price=spool.price,
        currency=currency,
        state=spool.state.value,
        source=spool.source,
        lot_nr=spool.lot_nr,
        comment=spool.comment,
        purchased_on=spool.purchased_on,
        created_at=spool.created_at,
        updated_at=spool.updated_at,
        last_used_at=spool.last_used_at,
        extra=extra or None,
    )


async def latest_price_per_kg_by_filament(
    db: AsyncSession, user_id: int, filament_ids: Iterable[int]
) -> dict[int, float]:
    """Price per kg of the workshop's most recently added priced spool, per filament."""
    ids = {fid for fid in filament_ids if fid is not None}
    if not ids:
        return {}
    rows = await db.execute(
        select(UserSpool.filament_id, UserSpool.price, UserSpool.initial_weight_g)
        .where(
            await visible_spool_clause(db, user_id),
            UserSpool.filament_id.in_(ids),
            UserSpool.price > 0,
            UserSpool.initial_weight_g > 0,
        )
        .order_by(UserSpool.created_at.desc(), UserSpool.id.desc())
    )
    prices: dict[int, float] = {}
    for filament_id, price, weight_g in rows:
        if filament_id not in prices:
            prices[filament_id] = round(price / weight_g * 1000, 2)
    return prices


async def latest_price_per_kg(
    db: AsyncSession, user_id: int, filament_id: int
) -> float | None:
    return (await latest_price_per_kg_by_filament(db, user_id, [filament_id])).get(filament_id)


async def list_spools(
    db: AsyncSession,
    user_id: int,
    *,
    filament_id: int | None = None,
) -> list[SpoolResponse]:
    query = select(UserSpool).where(await visible_spool_clause(db, user_id))
    if filament_id is not None:
        query = query.where(UserSpool.filament_id == filament_id)

    result = await db.execute(query.order_by(UserSpool.created_at.desc()))
    return await name_spool_owners(
        db, await build_spool_responses(db, list(result.scalars().all())), user_id
    )


async def build_spool_responses(db: AsyncSession, spools: list[UserSpool]) -> list[SpoolResponse]:
    """Spool rows as responses, their catalog filaments loaded in one query."""
    fil_ids = {s.filament_id for s in spools if s.filament_id}
    filaments: dict[int, Filament] = {}
    if fil_ids:
        fil_result = await db.execute(
            select(Filament).options(joinedload(Filament.brand)).where(Filament.id.in_(fil_ids))
        )
        filaments = {f.id: f for f in fil_result.unique().scalars().all()}

    return [
        _build_response(s, filaments.get(s.filament_id) if s.filament_id else None) for s in spools
    ]


def _encode_spool_cursor(spool: UserSpool) -> str:
    created_at = spool.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    payload = json.dumps(
        [created_at.astimezone(timezone.utc).isoformat(), spool.id], separators=(",", ":")
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_spool_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(payload, list)
            or len(payload) != 2
            or not isinstance(payload[0], str)
            or not isinstance(payload[1], int)
            or isinstance(payload[1], bool)
            or not 1 <= payload[1] <= 2_147_483_647
        ):
            raise ValueError("invalid cursor payload")
        created_at = datetime.fromisoformat(payload[0])
        if created_at.tzinfo is None:
            raise ValueError("cursor timestamp must include timezone")
        return created_at.astimezone(timezone.utc), payload[1]
    except (
        binascii.Error,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        TypeError,
        OverflowError,
    ):
        raise_error(422, ERR_SPOOL_CURSOR_INVALID)


async def name_spool_owners(
    db: AsyncSession, items: list[SpoolResponse], user_id: int
) -> list[SpoolResponse]:
    """Mark the other workshop members' spools with their owner's name."""
    others = {item.user_id for item in items if item.user_id != user_id}
    if others:
        rows = await db.execute(select(User.id, User.username).where(User.id.in_(others)))
        names = {int(owner_id): name for owner_id, name in rows.all()}
        for item in items:
            if item.user_id != user_id:
                item.owner_name = names.get(item.user_id)
    return items


async def lock_reachable_spool(db: AsyncSession, user: User, spool_id: int) -> UserSpool:
    """A spool of the person's workshop, locked for a change."""
    spool = await db.scalar(
        select(UserSpool)
        .where(UserSpool.id == spool_id, await visible_spool_clause(db, user.id))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if spool is None:
        raise_error(404, ERR_ACCESS_DENIED)
    return spool


def actor_meta(user: User, spool: UserSpool) -> dict:
    """Names who changed a spool in its history when it was not the owner."""
    return {"actor_user_id": user.id} if user.id != spool.user_id else {}


async def get_spool(db: AsyncSession, user_id: int, spool_id: int) -> SpoolResponse:
    spool = await db.scalar(
        select(UserSpool).where(
            UserSpool.id == spool_id, await visible_spool_clause(db, user_id)
        )
    )
    if spool is None:
        raise_error(404, ERR_ACCESS_DENIED)
    filament = await _load_filament_info(db, spool.filament_id) if spool.filament_id else None
    return (await name_spool_owners(db, [_build_response(spool, filament)], user_id))[0]


async def list_spool_feed(
    db: AsyncSession,
    user_id: int,
    *,
    limit: int,
    cursor: str | None = None,
    state: UserSpoolState | None = None,
    state_group: str | None = None,
    filament_id: int | None = None,
    group_key: str | None = None,
    collection_id: int | None = None,
    no_collection: bool = False,
) -> SpoolFeedResponse:
    base_filters = shelf_filters(
        user_id,
        owner_ids=await workshop_peer_ids(db, user_id),
        filament_id=filament_id,
        group_key=group_key,
        collection_id=collection_id,
        no_collection=no_collection,
    )

    counts_result = await db.execute(
        select(UserSpool.state, func.count(UserSpool.id))
        .where(*base_filters)
        .group_by(UserSpool.state)
    )
    counts = {row_state.value: count for row_state, count in counts_result.all()}
    total = sum(counts.values())
    available_remaining: float | None = None
    if filament_id is not None or group_key is not None or collection_id is not None:
        available_remaining = float(
            await db.scalar(
                select(
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    UserSpool.state.in_(
                                        [
                                            UserSpoolState.active,
                                            UserSpoolState.shelf,
                                        ]
                                    ),
                                    case(
                                        (
                                            UserSpool.initial_weight_g > UserSpool.used_weight_g,
                                            UserSpool.initial_weight_g - UserSpool.used_weight_g,
                                        ),
                                        else_=0,
                                    ),
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    )
                ).where(*base_filters)
            )
            or 0
        )

    query = select(UserSpool).where(*base_filters)
    if state is not None:
        query = query.where(UserSpool.state == state)
    elif state_group == "available":
        query = query.where(UserSpool.state.in_([UserSpoolState.active, UserSpoolState.shelf]))
    elif state_group == "archived":
        query = query.where(UserSpool.state.in_([UserSpoolState.archived, UserSpoolState.empty]))
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_spool_cursor(cursor)
        query = query.where(
            or_(
                UserSpool.created_at < cursor_created_at,
                and_(UserSpool.created_at == cursor_created_at, UserSpool.id < cursor_id),
            )
        )
    result = await db.execute(
        query.order_by(UserSpool.created_at.desc(), UserSpool.id.desc()).limit(limit + 1)
    )
    rows = list(result.scalars().all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    fil_ids = {row.filament_id for row in rows if row.filament_id}
    filaments: dict[int, Filament] = {}
    if fil_ids:
        fil_result = await db.execute(
            select(Filament).options(joinedload(Filament.brand)).where(Filament.id.in_(fil_ids))
        )
        filaments = {item.id: item for item in fil_result.unique().scalars().all()}
    folders = await collection_ids_by_spool(db, [row.id for row in rows], user_id)
    items = [_build_response(row, filaments.get(row.filament_id)) for row in rows]
    for item in items:
        item.collection_ids = folders.get(item.id, [])
    await name_spool_owners(db, items, user_id)
    return SpoolFeedResponse(
        items=items,
        next_cursor=_encode_spool_cursor(rows[-1]) if has_more and rows else None,
        summary=SpoolFeedSummary(
            total=total,
            state_counts=SpoolStateCounts(**counts),
            available_remaining_weight_g=available_remaining,
        ),
    )


def validate_new_spool_fields(payload: SpoolCreateFields) -> None:
    _validate_spool_weights(payload.initial_weight_g, payload.used_weight_g)
    if (
        payload.used_weight_g >= payload.initial_weight_g
        or payload.state == UserSpoolState.empty.value
    ):
        raise_error(400, ERR_SPOOL_EMPTY_ON_CREATE)


async def stage_new_spool(
    db: AsyncSession,
    user: User,
    payload: SpoolCreateFields,
    price: float | None,
    *,
    preferred_preset_id: int | None = None,
) -> UserSpool:
    """Add a spool and its opening usage event to the session without committing."""
    spool = UserSpool(
        user_id=user.id,
        filament_id=payload.filament_id,
        preferred_preset_id=preferred_preset_id,
        initial_weight_g=payload.initial_weight_g,
        used_weight_g=payload.used_weight_g,
        price=price,
        empty_spool_weight_g=payload.empty_spool_weight_g,
        extra={"currency": payload.currency} if payload.currency is not None else {},
        state=UserSpoolState(payload.state),
        source=payload.source,
        lot_nr=payload.lot_nr,
        comment=payload.comment,
    )
    db.add(spool)
    await db.flush()
    # A new spool is stock arriving, never a crossing: it starts armed or fired silently.
    await refresh_stock_alerts(db, spool, announce=False)
    if payload.used_weight_g > 0:
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.reconcile_adjust,
            delta_weight_g=payload.used_weight_g,
            meta={
                "reason": "opening_balance",
                "balance_observed_at": datetime.now(timezone.utc).isoformat(),
                "measured_remaining_g": spool.remaining_weight_g,
            },
        )
    return spool


async def create_spool(
    db: AsyncSession,
    user: User,
    payload: SpoolCreateRequest,
) -> SpoolResponse:
    validate_new_spool_fields(payload)

    if payload.filament_id is not None:
        filament = await _load_filament_info(db, payload.filament_id)
        if filament is None:
            raise_error(404, ERR_FILAMENT_NOT_FOUND)
    else:
        filament = None

    spool = await stage_new_spool(db, user, payload, payload.price)
    await db.commit()
    await db.refresh(spool)
    return _build_response(spool, filament)


async def update_spool(
    db: AsyncSession,
    user: User,
    spool_id: int,
    payload: SpoolUpdateRequest,
) -> SpoolResponse:
    spool = await lock_reachable_spool(db, user, spool_id)

    if (
        payload.expected_initial_weight_g is not None
        and payload.expected_initial_weight_g != spool.initial_weight_g
    ) or (
        payload.expected_used_weight_g is not None
        and payload.expected_used_weight_g != spool.used_weight_g
    ):
        raise_error(409, ERR_SPOOL_WEIGHT_CONFLICT)

    if "filament_id" in payload.model_fields_set:
        if payload.filament_id is not None:
            filament = await _load_filament_info(db, payload.filament_id)
            if filament is None:
                raise_error(404, ERR_FILAMENT_NOT_FOUND)
        else:
            filament = None
        spool = await set_spool_filament_with_qr_guard(
            db,
            spool=spool,
            filament_id=payload.filament_id,
            compat_filament_ref_id=(
                spool.compat_filament_ref_id
                if payload.filament_id == spool.filament_id and payload.filament_id is not None
                else None
            ),
        )
    else:
        filament = await _load_filament_info(db, spool.filament_id) if spool.filament_id else None

    previous_initial_weight = spool.initial_weight_g
    previous_used_weight = spool.used_weight_g
    previous_remaining_weight = spool.remaining_weight_g
    # A balance boundary is a statement about what is on the spool right now.
    # Correcting the label weight alone is not one: a delayed printer report
    # observed before such an edit must still be charged.
    asserts_balance = (
        "used_weight_g" in payload.model_fields_set and payload.used_weight_g is not None
    )

    next_initial_weight = (
        payload.initial_weight_g if payload.initial_weight_g is not None else spool.initial_weight_g
    )
    next_used_weight = (
        payload.used_weight_g if payload.used_weight_g is not None else spool.used_weight_g
    )
    _validate_spool_weights(next_initial_weight, next_used_weight)
    spool.initial_weight_g = next_initial_weight
    spool.used_weight_g = next_used_weight
    if payload.state is not None:
        spool.state = UserSpoolState(payload.state)
    if "price" in payload.model_fields_set:
        spool.price = payload.price
    if "currency" in payload.model_fields_set:
        next_extra = dict(spool.extra or {})
        if payload.currency is None:
            next_extra.pop("currency", None)
        else:
            next_extra["currency"] = payload.currency
        spool.extra = next_extra
    if "lot_nr" in payload.model_fields_set:
        spool.lot_nr = payload.lot_nr
    if "empty_spool_weight_g" in payload.model_fields_set:
        spool.empty_spool_weight_g = payload.empty_spool_weight_g
    if "comment" in payload.model_fields_set:
        spool.comment = payload.comment

    if (
        spool.state == UserSpoolState.empty
        and payload.state is None
        and asserts_balance
        and next_used_weight < next_initial_weight
    ):
        # Entering a remaining amount on an empty spool says it is not empty.
        spool.state = UserSpoolState.shelf

    if spool.state == UserSpoolState.empty:
        spool.used_weight_g = spool.initial_weight_g
    elif spool.remaining_weight_g <= 0:
        spool.state = UserSpoolState.empty

    if (
        spool.initial_weight_g != previous_initial_weight
        or spool.used_weight_g != previous_used_weight
        or asserts_balance
    ):
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.manual_adjust,
            delta_weight_g=spool.used_weight_g - previous_used_weight,
            meta={
                "reason": "spool_edit",
                **actor_meta(user, spool),
                "previous_initial_weight_g": previous_initial_weight,
                "previous_remaining_weight_g": previous_remaining_weight,
                **(
                    {"balance_observed_at": datetime.now(timezone.utc).isoformat()}
                    if asserts_balance
                    else {}
                ),
            },
        )

    if spool.state in {
        UserSpoolState.shelf,
        UserSpoolState.archived,
        UserSpoolState.empty,
    }:
        await clear_spool_gate_assignments(db, spool)
        clear_spool_location_projection(spool)

    await refresh_stock_alerts(db, spool)
    await db.commit()
    await db.refresh(spool)
    return (await name_spool_owners(db, [_build_response(spool, filament)], user.id))[0]


async def use_spool(
    db: AsyncSession,
    user: User,
    spool_id: int,
    delta_weight_g: float,
) -> SpoolResponse:
    spool = await lock_reachable_spool(db, user, spool_id)

    # A manual write-off must be all or nothing, even when the form was
    # opened before a different consumer used this spool.
    remaining = spool.remaining_weight_g
    empties_spool = math.isclose(delta_weight_g, remaining, rel_tol=0, abs_tol=1e-9)
    if remaining <= 0 or (delta_weight_g > remaining and not empties_spool):
        raise_error(409, ERR_SPOOL_WEIGHT_CONFLICT, params={"remaining_weight_g": remaining})

    await set_spool_used_weight(
        db,
        spool,
        spool.initial_weight_g if empties_spool else spool.used_weight_g + delta_weight_g,
        meta=actor_meta(user, spool) or None,
    )
    filament = await _load_filament_info(db, spool.filament_id) if spool.filament_id else None
    await db.commit()
    await db.refresh(spool)
    return (await name_spool_owners(db, [_build_response(spool, filament)], user.id))[0]


async def set_spool_used_weight(
    db: AsyncSession, spool: UserSpool, used_weight_g: float, *, meta: dict | None = None
) -> None:
    """Change how much of a locked spool is used up, by hand, and note it.

    ``meta`` goes into the history next to the change (who made it, when it
    was not the owner). A spool that comes to nothing leaves its slot.
    """
    before = spool.used_weight_g
    spool.used_weight_g = max(0.0, min(spool.initial_weight_g, used_weight_g))
    await record_spool_usage(
        db,
        spool=spool,
        event_type=PresetUsageEventType.manual_adjust,
        delta_weight_g=spool.used_weight_g - before,
        meta=meta,
    )
    spool.last_used_at = datetime.now(timezone.utc)
    if spool.first_used_at is None:
        spool.first_used_at = spool.last_used_at

    if spool.remaining_weight_g <= 0:
        spool.state = UserSpoolState.empty
        await clear_spool_gate_assignments(db, spool)
        clear_spool_location_projection(spool)


async def spool_has_reservations(db: AsyncSession, spool_id: int) -> bool:
    """A reservation keeps its spool (RESTRICT); the owner archives it instead."""
    return (
        await db.scalar(
            select(CrmOrderSpoolReservation.id)
            .where(CrmOrderSpoolReservation.spool_id == spool_id)
            .limit(1)
        )
    ) is not None


async def delete_spool(db: AsyncSession, user: User, spool_id: int) -> None:
    """The owner deletes a spool; so does an administrator of the owner's workshop."""
    spool = await db.scalar(
        select(UserSpool).where(UserSpool.id == spool_id, await visible_spool_clause(db, user.id))
    )
    if spool is None:
        raise_error(404, ERR_ACCESS_DENIED)
    if not await may_remove_for(db, user.id, spool.user_id):
        raise_error(403, ERR_WORKSHOP_ADMIN_REQUIRED)
    if await spool_has_reservations(db, spool.id):
        raise_error(409, ERR_SPOOL_HAS_RESERVATIONS)
    await db.execute(
        update(PrintJobMaterial).where(PrintJobMaterial.spool_id == spool.id).values(spool_id=None)
    )
    await db.delete(spool)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise_error(409, ERR_SPOOL_HAS_RESERVATIONS)
