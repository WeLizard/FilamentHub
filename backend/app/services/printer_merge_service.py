"""Explicit, previewed repair of duplicate printer cards without dropping history.

Two cards of one machine appear when it was set up twice: from two OrcaSlicer
installations, or by two members of a workshop before they joined it. Merging
keeps one card and moves everything the other one carries onto it.

A second OrcaSlicer that watched the machine through the removed card keeps
watching it: its connection joins the kept card's feed system as a helper.
Only one connection of a feed system deducts usage
(``printer_usage_route_service.hold_usage_authority``), so the helper never
charges a print twice.

Within a workshop the kept card may belong to another member. The removed card
goes the way deletion does: its owner or an administrator of the owner's
workshop may merge it away (``may_remove_for``).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ERR_DEVICE_NOT_FOUND,
    ERR_PRINTER_MERGE_CONFLICT,
    raise_error,
)
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem, PhysicalPrinterConnector
from app.models.orca_slice_report import OrcaSliceReport
from app.models.physical_printer_profile import UserPrinterProfileLink
from app.models.preset_gate_state import PresetGateState
from app.models.preset_usage_event import PresetUsageEvent
from app.models.print_job import PrintJob
from app.models.printer_bridge_observation import MaterialSlotObservation
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.printer_connection_recovery import PrinterConnectionRecovery
from app.models.printer_identity import PrinterIdentity, WorkshopPrinterIdentity
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.services.orca_import_guard import hold_account_import_lock
from app.services.printer_confirmation_service import (
    confirm_printer_if_needed,
    confirmed_printer_clause,
)
from app.services.workshop_scope import may_remove_for, visible_printer_clause

REFERENCES = (
    (PrinterConnectionBinding, "physical_printer_id"),
    (PrintJob, "physical_printer_id"),
    (PresetUsageEvent, "device_id"),
    (OrcaSliceReport, "physical_printer_id"),
    (User, "recommend_physical_printer_id"),
)
# Moved by hand: identities are copied for the kept card's owner, connectors
# join the kept card's feed system.
COUNTED = (
    (PrinterIdentity, "physical_printer_id"),
    (WorkshopPrinterIdentity, "physical_printer_id"),
    (PhysicalPrinterConnector, "physical_printer_id"),
    (MaterialSystem, "physical_printer_id"),
    (PresetGateState, "device_id"),
    (UserPrinterProfileLink, "physical_printer_id"),
)
FACTS = (
    "printer_id",
    "device_fingerprint",
    "purchase_cost",
    "residual_value",
    "useful_life_hours",
    "average_power_watts",
    "power_hotend_w",
    "power_bed_w",
    "power_steppers_w",
    "power_electronics_w",
    "maintenance_cost_per_hour",
    "machine_hour_rate",
    "economics_currency",
)
# Two connections watching one machine report the same print within seconds;
# a print of the same file minutes apart is another print.
SAME_PRINT_WITHIN = timedelta(minutes=5)


def _aware(moment):
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def same_print_pairs(
    source_jobs: list[PrintJob], target_jobs: list[PrintJob]
) -> list[tuple[PrintJob, PrintJob]]:
    """Prints both cards recorded of one run: same file, started together.

    Each print is paired at most once, nearest start first.
    """
    candidates = []
    for source in source_jobs:
        for target in target_jobs:
            if (
                not source.file_name_snapshot
                or source.file_name_snapshot != target.file_name_snapshot
                or source.started_at is None
                or target.started_at is None
            ):
                continue
            gap = abs(_aware(source.started_at) - _aware(target.started_at))
            if gap <= SAME_PRINT_WITHIN:
                candidates.append((gap, source.id, target.id, source, target))
    pairs: list[tuple[PrintJob, PrintJob]] = []
    used_source: set[int] = set()
    used_target: set[int] = set()
    for _gap, source_id, target_id, source, target in sorted(candidates, key=lambda c: c[:3]):
        if source_id in used_source or target_id in used_target:
            continue
        used_source.add(source_id)
        used_target.add(target_id)
        pairs.append((source, target))
    return pairs


async def _jobs(db: AsyncSession, printer_id: int) -> list[PrintJob]:
    return list(
        (await db.scalars(select(PrintJob).where(PrintJob.physical_printer_id == printer_id))).all()
    )


async def _repeated_prints(db: AsyncSession, source_id: int, target_id: int) -> list[int]:
    """Source prints that only repeat one the kept card already holds.

    A repeat that deducted filament stays: removing it would hide a charge.
    """
    pairs = same_print_pairs(await _jobs(db, source_id), await _jobs(db, target_id))
    if not pairs:
        return []
    charged = set(
        (
            await db.scalars(
                select(PresetUsageEvent.print_job_id).where(
                    PresetUsageEvent.print_job_id.in_([source.id for source, _ in pairs])
                )
            )
        ).all()
    )
    return sorted(source.id for source, _ in pairs if source.id not in charged)


async def _systems(db: AsyncSession, printer_id: int) -> list[MaterialSystem]:
    return list(
        (
            await db.scalars(
                select(MaterialSystem)
                .where(MaterialSystem.physical_printer_id == printer_id)
                .order_by(MaterialSystem.id)
            )
        ).all()
    )


async def _loaded(db: AsyncSession, system_ids: list[int]) -> bool:
    """Whether any of these feed systems holds a spool or a preset in a slot."""
    if not system_ids:
        return False
    slot_ids = select(MaterialSlot.id).where(MaterialSlot.material_system_id.in_(system_ids))
    assigned = await db.scalar(
        select(MaterialSlotAssignment.id)
        .where(MaterialSlotAssignment.material_slot_id.in_(slot_ids), MaterialSlotAssignment.active.is_(True))
        .limit(1)
    )
    gate = await db.scalar(
        select(PresetGateState.id)
        .where(PresetGateState.material_slot_id.in_(slot_ids), PresetGateState.is_active.is_(True))
        .limit(1)
    )
    return assigned is not None or gate is not None


async def _feed_plan(
    db: AsyncSession, source: UserPrinterDevice, target: UserPrinterDevice
) -> tuple[str | None, dict[int, int]]:
    """``(reason, {source_system_id: kept_system_id})`` for the source's feed systems.

    A source feed system may only fold into an active one of the same provider
    on the kept card, and only while nothing is loaded in it: a loaded slot is
    a decision the person has to make on the printer first.
    """
    source_systems = await _systems(db, source.id)
    target_systems = [s for s in await _systems(db, target.id) if s.active]
    if not source_systems:
        return None, {}
    if await _loaded(db, [s.id for s in source_systems]):
        return "source_loaded", {}
    joins: dict[int, int] = {}
    for system in source_systems:
        kept = next((s for s in target_systems if s.provider == system.provider), None)
        if kept is None:
            return "source_connected", {}
        joins[system.id] = kept.id
    return None, joins


async def _locked_pair(
    db: AsyncSession, user_id: int, source_id: int, target_id: int
) -> tuple[UserPrinterDevice, UserPrinterDevice]:
    if source_id == target_id:
        raise_error(409, ERR_PRINTER_MERGE_CONFLICT)
    printers = {
        p.id: p
        for p in (
            await db.execute(
                select(UserPrinterDevice)
                .where(
                    await visible_printer_clause(db, user_id),
                    UserPrinterDevice.id.in_([source_id, target_id]),
                )
                .order_by(UserPrinterDevice.id)
                .with_for_update()
            )
        ).scalars()
    }
    if len(printers) != 2:
        raise_error(404, ERR_DEVICE_NOT_FOUND)
    return printers[source_id], printers[target_id]


async def preview_printer_merge(
    db: AsyncSession, user_id: int, source_id: int, target_id: int
) -> dict:
    preview, _source, _target = await _preview(db, user_id, source_id, target_id)
    return preview


async def _preview(
    db: AsyncSession, user_id: int, source_id: int, target_id: int
) -> tuple[dict, UserPrinterDevice, UserPrinterDevice]:
    source, target = await _locked_pair(db, user_id, source_id, target_id)
    counts = {}
    for model, column in (*REFERENCES, *COUNTED):
        counts[model.__tablename__] = await db.scalar(
            select(func.count()).select_from(model).where(getattr(model, column) == source_id)
        )
    repeated = await _repeated_prints(db, source_id, target_id)
    reason, _joins = await _feed_plan(db, source, target)
    if not await may_remove_for(db, user_id, source.user_id):
        # Merging removes the card, so it goes the way deletion does.
        reason = "owner_decides"
    if reason is None and (
        counts[PresetGateState.__tablename__]
        or any((source.api_key, source.printer_hostname, source.supports_hh))
    ):
        # Keys, a Klipper address or Happy Hare gates are configured on this
        # card itself; folding them into another card is not a duplicate repair.
        reason = "source_connected"
    if reason is None and any(
        getattr(source, f) is not None
        and getattr(target, f) is not None
        and getattr(source, f) != getattr(target, f)
        for f in FACTS
    ):
        reason = "facts_conflict"
    revision = hashlib.sha256(
        json.dumps(
            {
                "source": source_id,
                "target": target_id,
                "counts": counts,
                "repeated": repeated,
                "source_updated": str(source.updated_at),
                "target_updated": str(target.updated_at),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    preview = {
        "source_id": source_id,
        "target_id": target_id,
        "source_name": source.name,
        "target_name": target.name,
        "allowed": reason is None,
        "reason": reason,
        "revision": revision,
        "configurations": counts["user_printer_profile_links"],
        "connections": counts["printer_connection_bindings"]
        + counts["physical_printer_connectors"],
        "history": counts["print_jobs"]
        - len(repeated)
        + counts["preset_usage_events"]
        + counts["orca_slice_reports"],
        "repeated_prints": len(repeated),
    }
    return preview, source, target


async def _hold_accounts(db: AsyncSession, user_ids: set[int]) -> None:
    for owner_id in sorted(user_ids):
        await hold_account_import_lock(db, owner_id)
    await db.execute(
        select(User.id).where(User.id.in_(sorted(user_ids))).order_by(User.id).with_for_update()
    )


async def merge_printers(
    db: AsyncSession, user_id: int, source_id: int, target_id: int, revision: str
) -> None:
    owners = set(
        (
            await db.scalars(
                select(UserPrinterDevice.user_id).where(
                    UserPrinterDevice.id.in_([source_id, target_id])
                )
            )
        ).all()
    )
    await _hold_accounts(db, {user_id, *owners})
    preview, source, target = await _preview(db, user_id, source_id, target_id)
    if not preview["allowed"] or preview["revision"] != revision:
        raise_error(409, ERR_PRINTER_MERGE_CONFLICT)
    _reason, joins = await _feed_plan(db, source, target)
    repeated = await _repeated_prints(db, source_id, target_id)

    confirm_printer_if_needed(target)
    if source.reports_feed:
        target.reports_feed = True
    source_fingerprint = source.device_fingerprint
    source.device_fingerprint = None
    await db.flush()
    for field in FACTS:
        if getattr(target, field) is None:
            setattr(
                target,
                field,
                source_fingerprint if field == "device_fingerprint" else getattr(source, field),
            )
    await db.flush()

    target_profiles = select(UserPrinterProfileLink.printer_profile_id).where(
        UserPrinterProfileLink.physical_printer_id == target_id,
    )
    await db.execute(
        delete(UserPrinterProfileLink).where(
            UserPrinterProfileLink.physical_printer_id == source_id,
            UserPrinterProfileLink.printer_profile_id.in_(target_profiles),
        )
    )
    await db.execute(
        update(UserPrinterProfileLink)
        .where(UserPrinterProfileLink.physical_printer_id == source_id)
        .values(physical_printer_id=target_id)
    )
    await db.execute(
        update(PrinterConnectionBinding)
        .where(PrinterConnectionBinding.physical_printer_id.in_([source_id, target_id]))
        .values(assignment_confirmed=True)
    )
    if repeated:
        await db.execute(delete(PrintJob).where(PrintJob.id.in_(repeated)))
    for model, column in REFERENCES:
        await db.execute(
            update(model).where(getattr(model, column) == source_id).values({column: target_id})
        )
    await _move_identities(db, source, target)
    await _join_feeds(db, source, target, joins)
    await db.execute(delete(UserPrinterDevice).where(UserPrinterDevice.id == source_id))
    await db.flush()

    from app.services.physical_printer_discovery_service import reconcile_user_printers

    for owner_id in sorted(owners):
        await reconcile_user_printers(db, owner_id)


async def _move_identities(
    db: AsyncSession, source: UserPrinterDevice, target: UserPrinterDevice
) -> None:
    """The source's device evidence now names the kept card.

    Each person's OrcaSlicer signs a serial number with that person's key, so
    the evidence stays with the person who reported it: their next sync finds
    the kept card instead of creating the duplicate again. A connection that
    joins the kept card works as the card owner's from now on and may still
    report the evidence it already holds, so the kept card's owner gets a copy.
    """
    identities = list(
        (
            await db.scalars(
                select(PrinterIdentity).where(PrinterIdentity.physical_printer_id == source.id)
            )
        ).all()
    )
    for identity in identities:
        identity.physical_printer_id = target.id
        if identity.user_id == target.user_id:
            continue
        copy = await db.scalar(
            select(PrinterIdentity).where(
                PrinterIdentity.user_id == target.user_id,
                PrinterIdentity.kind == identity.kind,
                PrinterIdentity.token == identity.token,
            )
        )
        if copy is None:
            db.add(
                PrinterIdentity(
                    user_id=target.user_id,
                    physical_printer_id=target.id,
                    kind=identity.kind,
                    token=identity.token,
                    last_seen_at=identity.last_seen_at,
                )
            )
    # The workshop's own evidence: a token names one card in the workshop,
    # so it simply moves.
    shared = list(
        (
            await db.scalars(
                select(WorkshopPrinterIdentity).where(
                    WorkshopPrinterIdentity.physical_printer_id == source.id
                )
            )
        ).all()
    )
    for identity in shared:
        identity.physical_printer_id = target.id
    await db.flush()


async def _join_feeds(
    db: AsyncSession,
    source: UserPrinterDevice,
    target: UserPrinterDevice,
    joins: dict[int, int],
) -> None:
    """Move the source's connections onto the kept card as helpers.

    A joined connection belongs to the kept card's owner, like the card's feed
    system and slots: usage routes require the connection, slot and assignment
    to share one owner. It neither deducts nor sets the slot layout until the
    kept card's own connection falls silent.

    OrcaSlicer helpers installed before the merge keep naming the old feed
    system; the connection remembers it so their readings are still accepted.
    A connection the kept card already has (the same OrcaSlicer set up both
    cards) is redundant and goes away with its key.
    """
    def identity(connector: PhysicalPrinterConnector) -> tuple:
        return (connector.provider, connector.transport, connector.source_instance_id or "")

    kept = {
        identity(connector)
        for connector in (
            await db.scalars(
                select(PhysicalPrinterConnector).where(
                    PhysicalPrinterConnector.physical_printer_id == target.id
                )
            )
        ).all()
    }
    connectors = list(
        (
            await db.scalars(
                select(PhysicalPrinterConnector).where(
                    PhysicalPrinterConnector.physical_printer_id == source.id
                )
            )
        ).all()
    )
    for connector in connectors:
        if identity(connector) in kept:
            await db.delete(connector)
            continue
        connector.physical_printer_id = target.id
        connector.user_id = target.user_id
        connector.usage_authority = False
        connector.topology_authority = False
        if connector.material_system_id is not None:
            previous = connector.material_system_id
            connector.material_system_id = joins.get(previous)
            connector.merged_material_system_id = (
                previous if connector.material_system_id is not None else None
            )
    await db.flush()
    if not joins:
        return
    systems = list(joins)
    slot_ids = select(MaterialSlot.id).where(MaterialSlot.material_system_id.in_(systems))
    await db.execute(delete(MaterialSlotObservation).where(MaterialSlotObservation.material_slot_id.in_(slot_ids)))
    await db.execute(
        update(PresetGateState)
        .where(PresetGateState.material_slot_id.in_(slot_ids))
        .values(material_slot_id=None)
    )
    await db.execute(delete(MaterialSlotAssignment).where(MaterialSlotAssignment.material_slot_id.in_(slot_ids)))
    await db.execute(delete(MaterialSlot).where(MaterialSlot.material_system_id.in_(systems)))
    await db.execute(
        delete(PrinterConnectionRecovery).where(PrinterConnectionRecovery.material_system_id.in_(systems))
    )
    await db.execute(delete(MaterialSystem).where(MaterialSystem.id.in_(systems)))
    await db.flush()


DUPLICATE_LOOKBACK = timedelta(days=180)


async def find_duplicate_printers(db: AsyncSession, user_id: int) -> list[dict]:
    """Cards that look like one machine: they recorded the same prints at once.

    Two OrcaSlicers watching one printer report every run within seconds of
    each other, under the same file name. Two machines of one model rarely
    start the same file together, so a shared run is the evidence; a known,
    different catalog model rules a pair out.
    """
    printers = {
        printer.id: printer
        for printer in (
            await db.scalars(
                select(UserPrinterDevice).where(
                    await visible_printer_clause(db, user_id), confirmed_printer_clause()
                )
            )
        ).all()
    }
    if len(printers) < 2:
        return []
    since = datetime.now(timezone.utc) - DUPLICATE_LOOKBACK
    rows = (
        await db.execute(
            select(PrintJob.physical_printer_id, PrintJob.file_name_snapshot, PrintJob.started_at)
            .where(
                PrintJob.physical_printer_id.in_(list(printers)),
                PrintJob.file_name_snapshot.is_not(None),
                PrintJob.started_at.is_not(None),
                PrintJob.started_at >= since,
            )
            .order_by(PrintJob.file_name_snapshot, PrintJob.started_at)
        )
    ).all()
    shared: dict[tuple[int, int], int] = {}
    by_file: dict[str, list[tuple[int, datetime]]] = {}
    for printer_id, file_name, started_at in rows:
        by_file.setdefault(file_name, []).append((printer_id, _aware(started_at)))
    for runs in by_file.values():
        for index, (printer_id, started_at) in enumerate(runs):
            seen: set[int] = set()
            for other_id, other_start in runs[index + 1 :]:
                if other_start - started_at > SAME_PRINT_WITHIN:
                    break
                if other_id == printer_id or other_id in seen:
                    continue
                seen.add(other_id)
                pair = (min(printer_id, other_id), max(printer_id, other_id))
                shared[pair] = shared.get(pair, 0) + 1
    found = []
    for (first, second), count in shared.items():
        models = {printers[first].printer_id, printers[second].printer_id}
        if None not in models and len(models) > 1:
            continue
        found.append({"printer_ids": [first, second], "shared_prints": count})
    return sorted(found, key=lambda item: (-item["shared_prints"], item["printer_ids"]))
