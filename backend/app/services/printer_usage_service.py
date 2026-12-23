"""Canonical application of replay-protected printer usage evidence."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_MATERIAL_ASSIGNMENT_CONFLICT,
    ERR_MATERIAL_SLOT_NOT_FOUND,
    ERR_PRINT_JOB_REPLAY_CONFLICT,
    ERR_PRINTER_BRIDGE_EVENT_CONFLICT,
    ERR_PRINTER_BRIDGE_NOT_CONFIGURED,
    raise_error,
)
from app.models.filament import Filament
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, PhysicalPrinterConnector
from app.models.preset import Preset
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.print_job import PrintJob, PrintJobEvent, PrintJobStatus
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.user_spool import UserSpool
from app.schemas.printer_usage import PrinterUsageEvent
from app.services.material_contract_service import require_physical_printer
from app.services.material_reference_service import load_material_reference
from app.services.print_job_service import (
    TERMINAL_STATUSES,
    confirmed_consumption_for_job,
    ensure_provider_job_event,
    ensure_provider_job_materials,
)
from app.services.printer_usage_coverage_service import (
    CLOCK_TOLERANCE,
    find_shared_print_job,
    shift_usage_times,
    uncharged_items,
)
from app.services.printer_usage_route_service import identity_timestamp, resolve_usage_routes
from app.services.spool_usage_service import (
    SPOOL_SHORTAGE,
    latest_spool_balance_observation,
    record_spool_usage,
    resolve_assigned_preset_id,
)
from app.services.stock_alert_service import announce_spool_out_by_estimate
from app.services.workshop_scope import held_spool_filter

DEFAULT_DIAMETER_MM = 1.75
USAGE_RECEIPT_KIND = "usage_event"
# Both the mark on an uncharged entry and the reason shown for the print.
SPOOL_DELETED = "spool_deleted"
LEGACY_EDGE_BATCH_PAGE_SIZE = 64


@dataclass(frozen=True)
class PrinterUsageResult:
    event_id: str
    deduplicated: bool
    consumed_weight_g: float


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def usage_payload_data(payload: PrinterUsageEvent) -> dict:
    payload_data = payload.model_dump(mode="json")
    if payload.contract_version == 1:
        payload_data.pop("contract_version", None)
    if payload.segment_sequence is None:
        payload_data.pop("segment_sequence", None)
    if not payload.skipped:
        # Reports sent before reasons existed keep the hash they were stored with.
        payload_data.pop("skipped", None)
    for skip in payload_data.get("skipped", []):
        for field in ("slot_index", "used_length_mm", "used_weight_g"):
            if skip.get(field) is None:
                skip.pop(field, None)
    for item in payload_data["items"]:
        if item.get("usage_route_proof") is None:
            item.pop("usage_route_proof", None)
        if item.get("tool_index") is None:
            item.pop("tool_index", None)
        if item.get("evidence") is None:
            item.pop("evidence", None)
        for field in (
            "consumption_kind",
            "estimate_source",
            "usage_started_at",
            "usage_ended_at",
            "position_axis",
            "position_from",
            "position_to",
        ):
            if item.get(field) is None:
                item.pop(field, None)
    return payload_data


def usage_payload_hash(payload: PrinterUsageEvent) -> str:
    payload_data = usage_payload_data(payload)
    if payload.event_type == "terminal":
        # Preserve hashes written by the native OctoPrint Bridge before the
        # provider-neutral contract was extracted.
        payload_data.pop("event_type", None)
    if not payload.reasons:
        payload_data.pop("reasons", None)
    if payload.started_at is None:
        payload_data.pop("started_at", None)
    if payload.observed_at is None:
        payload_data.pop("observed_at", None)
    return hashlib.sha256(
        json.dumps(
            payload_data,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def _terminal_payload_hash(payload: PrinterUsageEvent) -> str:
    payload_data = usage_payload_data(payload)
    payload_data.pop("event_id", None)
    payload_data.pop("event_type", None)
    if not payload.reasons:
        payload_data.pop("reasons", None)
    if payload.started_at is None:
        payload_data.pop("started_at", None)
    if payload.observed_at is None:
        payload_data.pop("observed_at", None)
    return hashlib.sha256(
        json.dumps(
            payload_data,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def _received_source_time(value: datetime | None, received_at: datetime) -> datetime:
    if value is None:
        return received_at
    return min(_as_utc(value), received_at)


def _weight_from_length(length_mm: float, density: float, diameter_mm: float) -> float:
    radius = diameter_mm / 2.0
    return max(length_mm * math.pi * radius * radius / 1000.0 * density, 0.0)


async def _unexplained_empty_job_issues(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    print_job_source: str,
    print_job_source_ref: str,
) -> list[dict]:
    """What the server itself can say about a finished job that reported no usage.

    Reporters that predate reasons send an empty terminal event. A job that
    already counted something in earlier segments needs no explanation.
    """
    counted = await db.scalar(
        select(PresetUsageEvent.id)
        .join(PrintJob, PrintJob.id == PresetUsageEvent.print_job_id)
        .where(
            PrintJob.user_id == connector.user_id,
            PrintJob.source == print_job_source,
            PrintJob.source_ref == print_job_source_ref,
        )
        .limit(1)
    )
    if counted is not None:
        return []
    assigned = await db.scalar(
        select(MaterialSlotAssignment.id)
        .join(MaterialSlot, MaterialSlot.id == MaterialSlotAssignment.material_slot_id)
        .where(
            MaterialSlot.material_system_id == connector.material_system_id,
            MaterialSlotAssignment.active.is_(True),
            MaterialSlotAssignment.spool_id.is_not(None),
        )
        .limit(1)
    )
    return [{"reason": "no_spool_assigned" if assigned is None else "unknown"}]


async def _missing_spool_issues(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    print_job_source: str,
    print_job_source_ref: str,
    slots: set[int],
) -> list[dict]:
    """The slots of a finished job whose spool was gone when its usage arrived."""
    earlier = await db.scalars(
        select(PresetUsageEvent.meta)
        .join(PrintJob, PrintJob.id == PresetUsageEvent.print_job_id)
        .where(
            PrintJob.user_id == connector.user_id,
            PrintJob.source == print_job_source,
            PrintJob.source_ref == print_job_source_ref,
            PresetUsageEvent.spool_id.is_(None),
        )
    )
    slots = slots | {meta["slot_index"] for meta in earlier if (meta or {}).get(SPOOL_DELETED)}
    return [{"reason": SPOOL_DELETED, "slot_index": index} for index in sorted(slots)]


async def replay_edge_usage_receipt(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    receipt: PrinterBridgeReceipt,
) -> PrinterUsageResult:
    if receipt.payload_hash == usage_payload_hash(payload):
        return PrinterUsageResult(payload.event_id, True, receipt.consumed_weight_g)
    skipped = (receipt.response_payload or {}).get("not_applied_event")
    if isinstance(skipped, dict):
        return _resolve_edge_event_collision(payload, skipped, receipt.payload_hash, 0.0)

    prefix = f"printer_bridge:{connector.id}:{payload.event_id}:"
    recorded = await db.scalar(
        select(PresetUsageEvent.meta)
        .where(
            PresetUsageEvent.user_id == connector.user_id,
            PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
            func.substr(PresetUsageEvent.job_ref, 1, len(prefix)) == prefix,
            PresetUsageEvent.meta["source_instance_id"].as_string() == source_instance_id,
            PresetUsageEvent.meta["event_id"].as_string() == payload.event_id,
        )
        .limit(1)
    )
    return _resolve_edge_event_collision(
        payload, recorded, receipt.payload_hash, receipt.consumed_weight_g
    )


def replay_suppressed_edge_usage_event(
    payload: PrinterUsageEvent, recorded: dict
) -> PrinterUsageResult:
    recorded_hash = usage_payload_hash(PrinterUsageEvent.model_validate(recorded))
    if recorded_hash == usage_payload_hash(payload):
        return PrinterUsageResult(payload.event_id, True, 0.0)
    return _resolve_edge_event_collision(payload, recorded, recorded_hash, 0.0)


def _resolve_edge_event_collision(
    payload: PrinterUsageEvent,
    recorded: dict | None,
    recorded_hash: str,
    recorded_weight_g: float,
) -> PrinterUsageResult:
    """Distinguish an old receipt from a new event using recorded source evidence."""
    can_rename = False
    if isinstance(recorded, dict):
        old_job = recorded.get("job_id")
        old_segment = recorded.get("segment_sequence")
        old_observed = recorded.get("observed_at")
        old_time = (
            datetime.fromisoformat(old_observed)
            if recorded.get("source_time_known") is not False and isinstance(old_observed, str)
            else None
        )
        if (
            old_job == payload.job_id
            and recorded.get("contract_version") == 2
            and payload.contract_version == 2
        ):
            if payload.segment_sequence == old_segment and old_time is not None:
                original_observation = payload.model_copy(update={"observed_at": old_time})
                if usage_payload_hash(original_observation) == recorded_hash:
                    return PrinterUsageResult(payload.event_id, True, recorded_weight_g)
            can_rename = (
                type(old_segment) is int
                and payload.segment_sequence is not None
                and payload.segment_sequence > old_segment
            )
        elif isinstance(old_job, str) and old_job != payload.job_id:
            # Job IDs are generated locally and may change after restoring a
            # backup. Different files or disjoint source times identify new work.
            old_file = recorded.get("file_name")
            can_rename = (
                isinstance(old_file, str)
                and bool(old_file)
                and bool(payload.file_name)
                and old_file != payload.file_name
            ) or (
                old_time is not None
                and payload.started_at is not None
                and payload.observed_at is not None
                and _as_utc(old_time)
                <= _as_utc(payload.started_at)
                <= _received_source_time(payload.observed_at, _now())
                and all(
                    item.usage_started_at is None
                    or _as_utc(item.usage_started_at) >= _as_utc(old_time)
                    for item in payload.items
                )
            )

    raise_error(
        409,
        ERR_PRINTER_BRIDGE_EVENT_CONFLICT,
        {"event_id": payload.event_id, "retry_with_new_event_id": can_rename},
    )


async def _suppressed_edge_predecessors(
    db: AsyncSession,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    first_missing: int,
) -> list[dict]:
    """Bridge a v2 gap only when every intervening segment has a zero receipt."""
    next_sequence = payload.segment_sequence
    if next_sequence is None:
        return []
    missing_count = next_sequence - first_missing
    predecessors: dict[int, dict] = {}

    def collect(events: Iterable[dict]) -> bool:
        for event in events:
            sequence = event.get("segment_sequence")
            if (
                event.get("job_id") != payload.job_id
                or event.get("contract_version") != 2
                or type(sequence) is not int
                or not first_missing <= sequence < next_sequence
            ):
                continue
            # A finished job cannot have a successor. Conflicting copies also
            # cannot establish where the next segment's measurement starts.
            if event.get("event_type") != "checkpoint" or (
                sequence in predecessors and predecessors[sequence] != event
            ):
                return False
            predecessors[sequence] = event
        return True

    scoped = (
        PrinterBridgeReceipt.connector_id == connector.id,
        PrinterBridgeReceipt.source_instance_id == source_instance_id,
    )
    stored_event = PrinterBridgeReceipt.response_payload["not_applied_event"]
    rows = await db.scalars(
        select(stored_event).where(
            *scoped,
            PrinterBridgeReceipt.receipt_kind == USAGE_RECEIPT_KIND,
            stored_event["job_id"].as_string() == payload.job_id,
        )
    )
    if not collect(rows):
        return []

    sequence_column = PrinterBridgeReceipt.sequence
    stored_batch = PrinterBridgeReceipt.response_payload["not_applied_events"]
    history = (
        select(sequence_column, stored_batch)
        .where(
            *scoped,
            PrinterBridgeReceipt.receipt_kind == "usage_batch",
            sequence_column.is_not(None),
            stored_batch.as_string().is_not(None),
        )
        .order_by(sequence_column.desc())
        .limit(LEGACY_EDGE_BATCH_PAGE_SIZE)
    )
    # Older servers acknowledged the whole batch without recording each
    # suppressed event. Seek back by batch sequence only as far as this gap needs.
    before = None
    while len(predecessors) < missing_count:
        page = (await db.execute(
            history if before is None else history.where(sequence_column < before)
        )).all()
        if not collect(event for _, events in page for event in events):
            return []
        if len(page) < LEGACY_EDGE_BATCH_PAGE_SIZE:
            break
        before = page[-1][0]

    if len(predecessors) != missing_count:
        return []
    return [
        {**event, "source_time_known": event.get("observed_at") is not None}
        for event in predecessors.values()
    ]


async def _status_after(
    db: AsyncSession, job: PrintJob, status: PrintJobStatus, occurred_at: datetime
) -> PrintJobStatus:
    """The state of an open job after a report that may have come late."""
    if job.status in TERMINAL_STATUSES:
        return job.status
    last = await db.scalar(
        select(func.max(PrintJobEvent.occurred_at)).where(PrintJobEvent.print_job_id == job.id)
    )
    return job.status if last is not None and occurred_at < _as_utc(last) else status


def _saw_all_of(job: PrintJob, payload: PrinterUsageEvent) -> bool:
    return (
        job.started_at is not None
        and payload.started_at is not None
        and _as_utc(payload.started_at) <= _as_utc(job.started_at) + CLOCK_TOLERANCE
    )


async def _forget_usage_issues(db: AsyncSession, job: PrintJob) -> None:
    """The print was counted after all: the reasons it was not no longer hold."""
    for event in await db.scalars(
        select(PrintJobEvent).where(PrintJobEvent.print_job_id == job.id)
    ):
        issues = (event.details or {}).get("usage_issues")
        if issues:
            kept = {key: value for key, value in event.details.items() if key != "usage_issues"}
            event.details = {**kept, "answered_usage_issues": issues}


async def process_printer_usage_event(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    print_job_source: str,
    print_job_source_ref: str,
    adapter: str,
    conflict_error: str = ERR_PRINTER_BRIDGE_EVENT_CONFLICT,
    positioned: bool = False,
    clock_offset: timedelta = timedelta(),
    spools_in_slot: frozenset[int] = frozenset(),
) -> PrinterUsageResult:
    """Apply one transport event once through PrintJob and the shared spool ledger.

    The caller serializes its connector/connection and owns the transaction.
    This function never commits, which lets a whole Edge batch be acknowledged
    only after all of its receipts and ledger rows are durable together.

    A ``positioned`` event says where in the print each amount was used. Its
    helper is not the only one that may report the print: what another helper
    was charged for is left out, the print keeps one entry in the history, and
    the event's segments may arrive in any order. ``clock_offset`` brings its
    times to the server's clock.

    ``spools_in_slot`` were found in the slots the event names when it was
    received, and are charged even if another spool has been loaded since.
    """
    payload_hash = usage_payload_hash(payload)
    edge_event = (
        connector.transport == "edge_agent" and conflict_error == ERR_PRINTER_BRIDGE_EVENT_CONFLICT
    )
    existing = await db.scalar(
        select(PrinterBridgeReceipt).where(
            PrinterBridgeReceipt.connector_id == connector.id,
            PrinterBridgeReceipt.source_instance_id == source_instance_id,
            PrinterBridgeReceipt.receipt_kind == USAGE_RECEIPT_KIND,
            PrinterBridgeReceipt.receipt_id == payload.event_id,
        )
    )
    if existing is not None:
        if existing.payload_hash != payload_hash:
            if edge_event:
                return await replay_edge_usage_receipt(
                    db,
                    connector=connector,
                    source_instance_id=source_instance_id,
                    payload=payload,
                    receipt=existing,
                )
            raise_error(409, conflict_error)
        return PrinterUsageResult(
            event_id=payload.event_id,
            deduplicated=True,
            consumed_weight_g=existing.consumed_weight_g,
        )

    if connector.material_system_id is None:
        raise_error(409, ERR_PRINTER_BRIDGE_NOT_CONFIGURED)
    physical_printer = await require_physical_printer(
        db, connector.user_id, connector.physical_printer_id
    )

    routes = await resolve_usage_routes(
        db, connector=connector, source_instance_id=source_instance_id, items=payload.items
    )
    stale = [
        item for item in payload.items
        if item.usage_route_proof is not None and item.slot_index not in routes
    ]
    if stale:
        # Routes to a slot of a card merged into this one. The slot is gone, so
        # the run is recorded and nothing is charged through it; refusing would
        # stall every later report of the helper behind this one.
        payload = payload.model_copy(
            update={"items": [item for item in payload.items if item not in stale]}
        )
    shared_job: PrintJob | None = None
    if positioned:
        if clock_offset:
            payload = shift_usage_times(payload, clock_offset)
        shared_job = await find_shared_print_job(
            db,
            connector=connector,
            source_instance_id=source_instance_id,
            payload=payload,
            source=print_job_source,
            source_ref=print_job_source_ref,
        )
        reported = payload
        payload = payload.model_copy(
            update={
                "items": await uncharged_items(
                    db,
                    connector=connector,
                    source_instance_id=source_instance_id,
                    payload=payload,
                )
            }
        )
        ended = shared_job is not None and shared_job.status in TERMINAL_STATUSES
        if (
            ended
            and reported.event_type == "terminal"
            and not reported.skipped
            and _saw_all_of(shared_job, reported)
        ):
            # This helper counted all of the print the other one could not.
            await _forget_usage_issues(db, shared_job)
        if not payload.items and (
            ended or payload.event_type == "checkpoint" or (reported.items and shared_job is None)
        ):
            # All of it was charged before, and the print has nothing to learn.
            db.add(
                PrinterBridgeReceipt(
                    connector_id=connector.id,
                    source_instance_id=source_instance_id,
                    receipt_kind=USAGE_RECEIPT_KIND,
                    receipt_id=payload.event_id,
                    payload_hash=payload_hash,
                    consumed_weight_g=0.0,
                )
            )
            await db.flush()
            return PrinterUsageResult(payload.event_id, False, 0.0)
        if shared_job is not None:
            print_job_source_ref = shared_job.source_ref
    spool_ids = {item.spool_id for item in payload.items}
    spools = list(
        (
            await db.execute(
                select(UserSpool)
                # In a shared printer the spool may be another member's: it
                # is charged while it sits in one of this owner's slots.
                .where(
                    UserSpool.id.in_(spool_ids),
                    or_(
                        held_spool_filter(connector.user_id), UserSpool.id.in_(spools_in_slot)
                    ),
                )
                .order_by(UserSpool.id)
                .options(selectinload(UserSpool.filament).selectinload(Filament.brand))
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        ).scalars()
    )
    spools_by_id = {spool.id: spool for spool in spools}
    unproved_ids = {
        item.spool_id
        for item in payload.items
        if item.spool_id not in spools_by_id and item.slot_index not in routes
    }
    if unproved_ids and await db.scalar(
        select(UserSpool.id).where(UserSpool.id.in_(unproved_ids)).limit(1)
    ):
        raise_error(404, ERR_ACCESS_DENIED)
    # What is still missing was deleted or given away after the filament had
    # run. There is nothing to deduct it from, and a refusal would hold every
    # later report of the helper behind this one: it is written down uncharged.
    for item in payload.items:
        route = routes.get(item.slot_index)
        spool = spools_by_id.get(item.spool_id)
        if (
            route is not None
            and spool is not None
            and route["spool_created_at"] != identity_timestamp(spool.created_at)
        ):
            raise_error(409, ERR_MATERIAL_ASSIGNMENT_CONFLICT)

    legacy_items = [
        item
        for item in payload.items
        if item.usage_route_proof is None
        and item.spool_id in spools_by_id
        and item.spool_id not in spools_in_slot
    ]
    if legacy_items:
        slot_rows = (
            await db.execute(
                select(MaterialSlot.provider_index, MaterialSlotAssignment.spool_id)
                .outerjoin(
                    MaterialSlotAssignment,
                    MaterialSlotAssignment.material_slot_id == MaterialSlot.id,
                )
                .where(MaterialSlot.material_system_id == connector.material_system_id)
            )
        ).all()
        assigned_spools = {int(index): spool_id for index, spool_id in slot_rows}
        if any(item.slot_index not in assigned_spools for item in legacy_items):
            raise_error(404, ERR_MATERIAL_SLOT_NOT_FOUND)
        if any(assigned_spools[item.slot_index] != item.spool_id for item in legacy_items):
            raise_error(409, ERR_MATERIAL_ASSIGNMENT_CONFLICT)

    route_preset_ids = {route["preset_id"] for route in routes.values()} - {None}
    existing_presets = (
        dict(
            (
                await db.execute(
                    select(Preset.id, Preset.created_at).where(Preset.id.in_(route_preset_ids))
                )
            ).all()
        )
        if route_preset_ids
        else {}
    )

    received_at = _now()
    occurred_at = _received_source_time(payload.observed_at, received_at)
    started_at = (
        min(_as_utc(payload.started_at), occurred_at) if payload.started_at is not None else None
    )
    if payload.event_type == "terminal":
        if payload.outcome is None:  # guarded by the request model
            raise ValueError("terminal usage event requires an outcome")
        status = PrintJobStatus(payload.outcome)
        job_payload_hash = _terminal_payload_hash(payload)
    else:
        status = PrintJobStatus.paused if "paused" in payload.reasons else PrintJobStatus.printing
        job_payload_hash = payload_hash
    # False when a later segment starts at a guessed time (the job start stands in
    # for a previous report whose own time the source did not provide).
    segment_start_known = True
    if positioned:
        # Every item says itself when it began.
        segment_started_at = started_at
        segment_start_known = False
        if shared_job is not None and payload.event_type == "checkpoint":
            status = await _status_after(db, shared_job, status, occurred_at)
    elif payload.contract_version == 2:
        existing_job_id = await db.scalar(
            select(PrintJob.id)
            .where(
                PrintJob.user_id == connector.user_id,
                PrintJob.source == print_job_source,
                PrintJob.source_ref == print_job_source_ref,
            )
            .with_for_update()
        )
        previous_meta = list(
            await db.scalars(
                select(PresetUsageEvent.meta)
                .where(
                    PresetUsageEvent.print_job_id == existing_job_id,
                    PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
                )
                .with_for_update()
            )
            if existing_job_id is not None
            else []
        )
        previous_sequences = [
            meta.get("segment_sequence")
            for meta in previous_meta
            if isinstance(meta, dict)
            and meta.get("contract_version") == 2
            and isinstance(meta.get("segment_sequence"), int)
        ]
        expected_sequence = max(previous_sequences, default=0) + 1
        if edge_event and payload.segment_sequence > expected_sequence:
            suppressed = await _suppressed_edge_predecessors(
                db, connector, source_instance_id, payload, expected_sequence
            )
            if suppressed:
                previous_meta.extend(suppressed)
                previous_sequences.append(payload.segment_sequence - 1)
                expected_sequence = payload.segment_sequence
        if payload.segment_sequence != expected_sequence:
            params = {"expected_sequence": expected_sequence}
            if edge_event:
                params["event_id"] = payload.event_id
            raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT, params)

        if previous_sequences:
            previous_segment = next(
                meta for meta in previous_meta
                if isinstance(meta, dict)
                and meta.get("segment_sequence") == max(previous_sequences)
            )
            previous_observed = previous_segment.get("observed_at")
            segment_start_known = (
                isinstance(previous_observed, str)
                and previous_segment.get("source_time_known") is True
            )
            segment_started_at = (
                _as_utc(datetime.fromisoformat(previous_observed))
                if segment_start_known
                else started_at
            )
        else:
            segment_started_at = started_at
    else:
        segment_started_at = started_at

    details: dict = {"reasons": payload.reasons, "adapter": adapter}
    if payload.event_type == "terminal":
        usage_issues = [skip.model_dump(exclude_none=True) for skip in payload.skipped]
        if not usage_issues and not payload.items:
            usage_issues = await _unexplained_empty_job_issues(
                db,
                connector=connector,
                print_job_source=print_job_source,
                print_job_source_ref=print_job_source_ref,
            )
        usage_issues += await _missing_spool_issues(
            db,
            connector=connector,
            print_job_source=print_job_source,
            print_job_source_ref=print_job_source_ref,
            slots={
                item.slot_index for item in payload.items if item.spool_id not in spools_by_id
            },
        )
        if usage_issues:
            details["usage_issues"] = usage_issues

    if positioned and shared_job is not None:
        if started_at is not None and (
            shared_job.started_at is None or started_at < _as_utc(shared_job.started_at)
        ):
            shared_job.started_at = started_at
    materials = [
        (spools_by_id[item.spool_id], f"slot:{item.slot_index}", None)
        for item in payload.items
        if item.spool_id in spools_by_id
    ]
    try:
        if shared_job is not None and shared_job.status in TERMINAL_STATUSES:
            # The print is over and stays so; only what it used is added.
            await ensure_provider_job_materials(db, job=shared_job, materials=materials)
            print_job, should_record_usage = shared_job, True
        else:
            print_job, should_record_usage = await ensure_provider_job_event(
                db,
                user_id=connector.user_id,
                physical_printer_id=connector.physical_printer_id,
                printer_name=physical_printer.name,
                source=print_job_source,
                source_ref=print_job_source_ref,
                event_key=f"{payload.event_type}:{payload.event_id}",
                payload_hash=job_payload_hash,
                status=status,
                title=payload.file_name or payload.job_id,
                file_name=payload.file_name,
                actual_duration_s=payload.duration_s,
                materials=materials,
                occurred_at=occurred_at,
                started_at=started_at,
                details=details,
            )
    except HTTPException as exc:
        if edge_event and exc.status_code == 409 and exc.detail == {
            "code": ERR_PRINT_JOB_REPLAY_CONFLICT
        }:
            raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT, {"event_id": payload.event_id})
        raise
    if not should_record_usage:
        consumed_weight_g = await confirmed_consumption_for_job(db, print_job.id)
        db.add(
            PrinterBridgeReceipt(
                connector_id=connector.id,
                source_instance_id=source_instance_id,
                receipt_kind=USAGE_RECEIPT_KIND,
                receipt_id=payload.event_id,
                payload_hash=payload_hash,
                consumed_weight_g=consumed_weight_g,
            )
        )
        await db.flush()
        return PrinterUsageResult(payload.event_id, True, consumed_weight_g)

    total_consumed = 0.0
    reference = await load_material_reference(db)
    for item in payload.items:
        spool = spools_by_id.get(item.spool_id)
        route = routes.get(item.slot_index)
        filament = spool.filament if spool is not None else None
        density = (
            filament.density
            if filament is not None and filament.density and filament.density > 0
            else reference.density(filament.material_type if filament is not None else None)
        )
        diameter = (
            filament.diameter
            if filament is not None and filament.diameter and filament.diameter > 0
            else DEFAULT_DIAMETER_MM
        )
        if route is not None:
            density = route["density_g_cm3"]
            diameter = route["diameter_mm"]
        reported_weight = (
            item.used_weight_g
            if item.used_weight_g is not None
            else _weight_from_length(item.used_length_mm or 0.0, density, diameter)
        )
        balance_observed_at = (
            await latest_spool_balance_observation(db, spool.id) if spool is not None else None
        )
        balance_accounting = None
        prorated_fraction = 1.0
        item_ended_at = (
            min(_as_utc(item.usage_ended_at), occurred_at)
            if item.usage_ended_at is not None else occurred_at
        )
        item_started_at = (
            min(_as_utc(item.usage_started_at), item_ended_at)
            if item.usage_started_at is not None else segment_started_at
        )
        if balance_observed_at is not None:
            if payload.observed_at is None:
                # Without a source time nothing proves the report is newer than
                # the weighing: charging it could subtract the same grams twice.
                balance_accounting = "needs_reconciliation"
            elif item_ended_at <= balance_observed_at:
                balance_accounting = "already_in_balance"
            elif item_started_at is None:
                balance_accounting = "needs_reconciliation"
            elif item_started_at < balance_observed_at:
                if item.usage_started_at is not None or segment_start_known:
                    # The weighing fell inside the segment: only the part
                    # printed after it is missing from the balance, assuming
                    # steady flow.
                    balance_accounting = "prorated_after_balance"
                    prorated_fraction = (item_ended_at - balance_observed_at) / (
                        item_ended_at - item_started_at
                    )
                else:
                    # A guessed start would skew the fraction either way.
                    balance_accounting = "needs_reconciliation"
        meta = {
            "adapter": adapter,
            "contract_version": payload.contract_version,
            "event_id": payload.event_id,
            "job_id": payload.job_id,
            "segment_sequence": payload.segment_sequence,
            "outcome": payload.outcome,
            "event_type": payload.event_type,
            "reasons": payload.reasons,
            "observed_at": occurred_at.isoformat(),
            "source_time_known": payload.observed_at is not None,
            "slot_index": item.slot_index,
            "tool_index": item.tool_index,
            "spool_id": item.spool_id,
            "evidence": "route_proof" if route is not None else "current_assignment",
            "file_name": payload.file_name,
            "duration_s": payload.duration_s,
            "used_length_mm": item.used_length_mm,
            "consumption_kind": item.consumption_kind,
            "estimate_source": item.estimate_source,
            "usage_started_at": item_started_at.isoformat() if item_started_at else None,
            **({
                "usage_ended_at": item_ended_at.isoformat(),
            } if item.usage_ended_at is not None else {}),
            **({
                "position_axis": item.position_axis,
                "position_from": item.position_from,
                "position_to": item.position_to,
            } if item.position_axis is not None else {}),
            "source_instance_id": source_instance_id,
            **({
                "balance_accounting": balance_accounting,
                "balance_observed_at": balance_observed_at.isoformat(),
                **(
                    {"prorated_fraction": round(prorated_fraction, 6)}
                    if balance_accounting == "prorated_after_balance"
                    else {}
                ),
            } if balance_accounting is not None else {}),
            **({"usage_route": route} if route is not None else {}),
        }
        job_ref = f"printer_bridge:{connector.id}:{payload.event_id}:{item.spool_id}"
        if spool is None:
            db.add(
                PresetUsageEvent(
                    user_id=connector.user_id,
                    device_id=connector.physical_printer_id,
                    print_job_id=print_job.id,
                    event_type=PresetUsageEventType.printer_report,
                    delta_weight_g=0.0,
                    job_ref=job_ref,
                    meta={**meta, "reported_weight_g": reported_weight, SPOOL_DELETED: True},
                )
            )
            continue
        consumed = 0.0
        if balance_accounting != "already_in_balance" and (
            balance_accounting != "needs_reconciliation"
        ):
            available = max(0.0, spool.initial_weight_g - spool.used_weight_g)
            due = reported_weight * prorated_fraction
            consumed = min(due, available)
            spool.used_weight_g += consumed
            if due > consumed:
                # The spool held more than its balance says: a spool is never
                # charged below zero, so the print keeps what did not fit.
                meta[SPOOL_SHORTAGE] = due - consumed
        total_consumed += consumed
        spool.last_used_at = received_at
        if spool.first_used_at is None:
            spool.first_used_at = received_at
        if route is None:
            preset_id = await resolve_assigned_preset_id(
                db,
                user_id=spool.user_id,
                spool_id=spool.id,
                physical_printer_id=connector.physical_printer_id,
                material_system_id=connector.material_system_id,
                slot_index=item.slot_index,
            )
        else:
            preset_id = route["preset_id"]
            created_at = existing_presets.get(preset_id)
            if created_at is None or identity_timestamp(created_at) != route["preset_created_at"]:
                preset_id = None
        await record_spool_usage(
            db,
            spool=spool,
            event_type=PresetUsageEventType.printer_report,
            delta_weight_g=consumed,
            device_id=connector.physical_printer_id,
            preset_id=preset_id,
            print_job_id=print_job.id,
            job_ref=job_ref,
            reported_weight_g=reported_weight,
            meta=meta,
        )
        if consumed > 0 and spool.remaining_weight_g <= 0:
            await announce_spool_out_by_estimate(db, spool)

    db.add(
        PrinterBridgeReceipt(
            connector_id=connector.id,
            source_instance_id=source_instance_id,
            receipt_kind=USAGE_RECEIPT_KIND,
            receipt_id=payload.event_id,
            payload_hash=payload_hash,
            consumed_weight_g=total_consumed,
        )
    )
    await db.flush()
    return PrinterUsageResult(payload.event_id, False, total_consumed)
