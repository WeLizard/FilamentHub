"""One provider-neutral source of truth for print attempts and their lifecycle."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_PRINT_JOB_INVALID_TRANSITION,
    ERR_PRINT_JOB_NOT_FOUND,
    ERR_PRINT_JOB_REFERENCE_INVALID,
    ERR_PRINT_JOB_REPLAY_CONFLICT,
    raise_error,
)
from app.models.calculator_history_entry import CalculatorHistoryEntry
from app.models.filament import Filament
from app.models.orca_slice_report import OrcaSliceReport
from app.models.preset_usage_event import PresetUsageEvent
from app.models.print_job import PrintJob, PrintJobEvent, PrintJobMaterial, PrintJobStatus
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool
from app.schemas.print_job import (
    PrintJobCreate,
    PrintJobEventResponse,
    PrintJobListResponse,
    PrintJobMaterialResponse,
    PrintJobResponse,
    PrintJobTransitionCreate,
    PrintJobUsageIssueResponse,
    PrintJobUsageSegmentItemResponse,
    PrintJobUsageSegmentResponse,
)
from app.services.material_reference_service import (
    filament_geometry,
    load_material_reference,
    material_reference,
    weight_from_length,
)
from app.services.spool_usage_service import (
    OWNER_PRINT_CHARGE,
    SPOOL_SHORTAGE,
    confirmed_event_weight,
    estimated_event_weight,
)
from app.services.workshop_scope import (
    visible_printer_clause,
    visible_spool_clause,
    workshop_peer_ids,
)

TERMINAL_STATUSES = {
    PrintJobStatus.completed,
    PrintJobStatus.cancelled,
    PrintJobStatus.failed,
}
# Both the mark on an uncharged entry and the reason shown for the print.
SPOOL_DELETED = "spool_deleted"
SPOOL_EMPTY = "spool_empty"
# A running job is reported every few minutes while its reporter is watching;
# a paused one sends nothing until it resumes, so it is given a day.
TRACKING_SILENCE = {
    PrintJobStatus.printing: timedelta(hours=2),
    PrintJobStatus.paused: timedelta(hours=24),
}
# Every spool holds a little more or less than its label: a gram is not news.
NOTICEABLE_SHORTAGE_G = 1.0
# After this long nothing is expected of an open job any more.
OUTCOME_SILENCE = {
    PrintJobStatus.printing: timedelta(hours=24),
    PrintJobStatus.paused: timedelta(days=7),
}
ALLOWED_TRANSITIONS: dict[PrintJobStatus, set[PrintJobStatus]] = {
    PrintJobStatus.prepared: {
        PrintJobStatus.sent,
        PrintJobStatus.printing,
        PrintJobStatus.cancelled,
        PrintJobStatus.failed,
    },
    PrintJobStatus.sent: {
        PrintJobStatus.printing,
        PrintJobStatus.cancelled,
        PrintJobStatus.failed,
    },
    PrintJobStatus.printing: {
        PrintJobStatus.paused,
        PrintJobStatus.completed,
        PrintJobStatus.cancelled,
        PrintJobStatus.failed,
    },
    PrintJobStatus.paused: {
        PrintJobStatus.printing,
        PrintJobStatus.completed,
        PrintJobStatus.cancelled,
        PrintJobStatus.failed,
    },
    PrintJobStatus.completed: set(),
    PrintJobStatus.cancelled: set(),
    PrintJobStatus.failed: set(),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_payload(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _job_load_options() -> tuple:
    return (
        selectinload(PrintJob.physical_printer),
        selectinload(PrintJob.calculator_history),
        selectinload(PrintJob.orca_slice_report),
        selectinload(PrintJob.events),
        selectinload(PrintJob.materials),
        selectinload(PrintJob.usage_events),
    )


async def load_print_job(db: AsyncSession, *, user_id: int, job_id: int) -> PrintJob:
    """A job of the person's workshop: its print history is common."""
    job = await db.scalar(
        select(PrintJob)
        .where(PrintJob.id == job_id, PrintJob.user_id.in_(await workshop_peer_ids(db, user_id)))
        .options(*_job_load_options())
    )
    if job is None:
        raise_error(404, ERR_PRINT_JOB_NOT_FOUND)
    return job


def _material_snapshot(spool: UserSpool) -> dict:
    filament = spool.filament
    brand = filament.brand if filament is not None else None
    filament_label = filament.name if filament is not None else None
    spool_name = " · ".join(
        part for part in (brand.name if brand is not None else None, filament_label) if part
    )
    # A spool that is not linked to the catalog has the names it came with.
    own = spool.extra or {}
    return {
        "spool_name": spool_name or own.get("display_name") or f"Spool #{spool.id}",
        "filament_name": filament_label,
        "material_type": (
            filament.material_type if filament is not None else own.get("material")
        ),
        "color_hex": filament.color_hex if filament is not None else own.get("color_hex"),
    }


def _estimated_duration_from_calculation(
    calculation: CalculatorHistoryEntry | None, calculator_job_key: str | None
) -> float | None:
    if calculation is None:
        return None
    parsed = calculation.parsed_gcode or {}
    if parsed.get("format") == "calculator_batch_v1":
        jobs = [row for row in parsed.get("jobs", []) if isinstance(row, dict)]
        if calculator_job_key is not None:
            jobs = [row for row in jobs if row.get("job_key") == calculator_job_key]
        values = [(row.get("parsed_gcode") or {}).get("print_time_seconds") for row in jobs]
        numeric = [float(value) for value in values if isinstance(value, (int, float))]
        return sum(numeric) if numeric else None
    value = parsed.get("print_time_seconds")
    return float(value) if isinstance(value, (int, float)) else None


def _silent_for(job: PrintJob) -> timedelta | None:
    """How long ago a printer-reported job that is still open was last heard of.

    Nothing is changed in a silent job: when its reporter returns, the next
    report continues it. A user's own job is theirs to move.
    """
    if job.status not in TRACKING_SILENCE or job.source == "manual":
        return None
    heard = [job.updated_at, *(event.received_at for event in job.events)]
    heard += [usage.created_at for usage in job.usage_events]
    last = max(
        value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        for value in heard
        if value is not None
    )
    return _now() - last


async def _printed_after(db: AsyncSession, jobs: list[PrintJob]) -> set[int]:
    """Which of these open jobs their printer has followed with another one."""
    waiting = {
        job.id
        for job in jobs
        if job.physical_printer_id is not None
        and (silent := _silent_for(job)) is not None
        and silent > TRACKING_SILENCE[job.status]
    }
    if not waiting:
        return set()
    later = aliased(PrintJob)
    return set(
        await db.scalars(
            select(PrintJob.id).where(
                PrintJob.id.in_(waiting),
                select(later.id)
                .where(
                    later.physical_printer_id == PrintJob.physical_printer_id,
                    later.source != "manual",
                    later.id != PrintJob.id,
                    func.coalesce(later.started_at, later.finished_at, later.created_at)
                    > func.coalesce(PrintJob.started_at, PrintJob.created_at),
                )
                .exists(),
            )
        )
    )


async def _responses(db: AsyncSession, jobs: list[PrintJob]) -> list[PrintJobResponse]:
    followed = await _printed_after(db, jobs)
    await load_material_reference(db)
    return [_response(job, followed=job.id in followed) for job in jobs]


def _amount(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


@dataclass(frozen=True)
class UsageIssue:
    """Filament of a print that no spool was charged for, and why."""

    reason: str
    slot_index: int | None
    used_length_mm: float | None = None
    used_weight_g: float | None = None
    # The charges that did not fit on their spools, where that is the reason.
    usage_event_ids: tuple[int, ...] = ()
    spool_ids: frozenset[int] = frozenset()


def _slot(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _sum(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def open_usage_issues(job: PrintJob) -> list[UsageIssue]:
    """What of the job is still uncharged: neither its helpers nor its owner did it.

    An owner's charge names what it answers, so undoing it opens the issue again.
    """
    answers = [
        meta.get("answers") or {}
        for usage in job.usage_events
        if (meta := usage.meta or {}).get("reason") == OWNER_PRINT_CHARGE
        and not meta.get("reverted")
    ]
    settled_events = {event_id for answer in answers for event_id in answer["usage_event_ids"]}
    settled = {
        (answer["reason"], answer["slot_index"])
        for answer in answers
        if not answer["usage_event_ids"]
    }

    reported: dict[tuple[str, int | None], list[dict]] = {}
    for event in job.events:
        for issue in (event.details or {}).get("usage_issues") or []:
            if isinstance(issue, dict) and issue.get("reason"):
                key = (str(issue["reason"]), _slot(issue.get("slot_index")))
                if key not in settled:
                    reported.setdefault(key, []).append(issue)
    deleted: dict[int | None, float] = {}
    shortages: dict[int | None, list[tuple[float, PresetUsageEvent]]] = {}
    for usage in job.usage_events:
        meta = usage.meta or {}
        slot_index = _slot(meta.get("slot_index"))
        if meta.get(SPOOL_DELETED):
            deleted[slot_index] = deleted.get(slot_index, 0.0) + (
                _amount(meta.get("reported_weight_g")) or 0.0
            )
        shortage = _amount(meta.get(SPOOL_SHORTAGE))
        if shortage is not None and not meta.get("reverted") and usage.id not in settled_events:
            shortages.setdefault(slot_index, []).append((shortage, usage))

    issues = [
        UsageIssue(
            reason=reason,
            slot_index=slot_index,
            used_length_mm=_sum(_amount(entry.get("used_length_mm")) for entry in entries),
            used_weight_g=(
                _amount(deleted.get(slot_index))
                if reason == SPOOL_DELETED
                else _sum(_amount(entry.get("used_weight_g")) for entry in entries)
            ),
        )
        for (reason, slot_index), entries in reported.items()
    ]
    for slot_index, lacking in sorted(
        shortages.items(), key=lambda item: -1 if item[0] is None else item[0]
    ):
        shortage = sum(weight for weight, _ in lacking)
        if shortage >= NOTICEABLE_SHORTAGE_G:
            issues.append(
                UsageIssue(
                    reason=SPOOL_EMPTY,
                    slot_index=slot_index,
                    used_weight_g=round(shortage, 4),
                    usage_event_ids=tuple(usage.id for _, usage in lacking),
                    spool_ids=frozenset(
                        usage.spool_id for _, usage in lacking if usage.spool_id is not None
                    ),
                )
            )
    return issues


def _usage_issues(job: PrintJob) -> list[PrintJobUsageIssueResponse]:
    return [
        PrintJobUsageIssueResponse(
            reason=issue.reason,
            slot_index=issue.slot_index,
            used_length_mm=issue.used_length_mm,
            used_weight_g=issue.used_weight_g,
            estimated_weight_g=(
                weight_from_length(
                    issue.used_length_mm, *filament_geometry(None, material_reference())
                )
                if issue.used_weight_g is None and issue.used_length_mm is not None
                else None
            ),
        )
        for issue in open_usage_issues(job)
    ]


def _response(job: PrintJob, *, followed: bool) -> PrintJobResponse:
    silent = _silent_for(job)
    interrupted = silent is not None and silent > TRACKING_SILENCE[job.status]
    outcome_unknown = interrupted and (followed or silent > OUTCOME_SILENCE[job.status])
    grouped_usage_segments: dict[tuple[str, int | None], PrintJobUsageSegmentResponse] = {}
    for usage_event in job.usage_events:
        meta = usage_event.meta or {}
        event_id = meta.get("event_id")
        slot_index = meta.get("slot_index")
        observed_at = meta.get("observed_at")
        if not isinstance(event_id, str) or not isinstance(slot_index, int):
            continue
        try:
            observed_at_value = datetime.fromisoformat(str(observed_at))
        except (TypeError, ValueError):
            observed_at_value = usage_event.created_at
        segment_sequence = (
            meta.get("segment_sequence") if isinstance(meta.get("segment_sequence"), int) else None
        )
        key = (event_id, segment_sequence)
        segment = grouped_usage_segments.get(key)
        if segment is None:
            segment = PrintJobUsageSegmentResponse(
                contract_version=2 if meta.get("contract_version") == 2 else 1,
                event_id=event_id,
                segment_sequence=segment_sequence,
                event_type=("terminal" if meta.get("event_type") == "terminal" else "checkpoint"),
                reasons=[str(reason) for reason in meta.get("reasons", [])],
                observed_at=observed_at_value,
                recorded_at=usage_event.created_at,
                items=[],
            )
            grouped_usage_segments[key] = segment
        segment.items.append(
            PrintJobUsageSegmentItemResponse(
                slot_index=slot_index,
                tool_index=(
                    meta.get("tool_index") if isinstance(meta.get("tool_index"), int) else None
                ),
                spool_id=(
                    meta.get("spool_id")
                    if isinstance(meta.get("spool_id"), int)
                    else usage_event.spool_id
                ),
                evidence=(
                    "route_proof" if meta.get("evidence") == "route_proof" else "current_assignment"
                ),
                confirmed_weight_g=round(confirmed_event_weight(usage_event), 4),
                estimated_weight_g=round(estimated_event_weight(usage_event), 4),
                unreconciled_weight_g=(
                    float(meta.get("reported_weight_g") or 0.0)
                    if meta.get("balance_accounting") == "needs_reconciliation"
                    and not meta.get("reverted") else 0.0
                ),
            )
        )
    usage_segments = list(grouped_usage_segments.values())
    for segment in usage_segments:
        segment.items.sort(
            key=lambda item: (item.slot_index, item.tool_index is None, item.tool_index or 0)
        )
    usage_segments.sort(
        key=lambda segment: (
            segment.segment_sequence is None,
            segment.segment_sequence or 0,
            segment.recorded_at,
            segment.event_id,
        )
    )
    return PrintJobResponse(
        id=job.id,
        logical_id=job.logical_id,
        physical_printer_id=job.physical_printer_id,
        printer_name=(
            job.physical_printer.name
            if job.physical_printer is not None
            else job.printer_name_snapshot
        ),
        calculator_history_id=job.calculator_history_id,
        calculation_title=(
            job.calculator_history.title
            if job.calculator_history is not None
            else job.calculation_title_snapshot
        ),
        calculator_job_key=job.calculator_job_key,
        orca_slice_report_id=job.orca_slice_report_id,
        file_name=(
            job.orca_slice_report.file_name
            if job.orca_slice_report is not None
            else job.file_name_snapshot
        ),
        title=job.title,
        status=job.status,
        source=job.source,
        estimated_duration_s=job.estimated_duration_s,
        actual_duration_s=job.actual_duration_s,
        confirmed_consumption_g=round(
            sum(confirmed_event_weight(event) for event in job.usage_events), 4
        ),
        estimated_consumption_g=round(
            sum(estimated_event_weight(event) for event in job.usage_events), 4
        ),
        unreconciled_consumption_g=round(sum(
            float((event.meta or {}).get("reported_weight_g") or 0.0)
            for event in job.usage_events
            if (event.meta or {}).get("balance_accounting") == "needs_reconciliation"
            and not (event.meta or {}).get("reverted")
        ), 4),
        started_at=job.started_at,
        finished_at=job.finished_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        materials=[
            PrintJobMaterialResponse(
                id=material.id,
                spool_id=material.spool_id,
                material_line_key=material.material_line_key,
                tool_index=material.tool_index,
                planned_weight_g=material.planned_weight_g,
                spool_name=str(material.spool_snapshot.get("spool_name") or "Spool"),
                filament_name=material.spool_snapshot.get("filament_name"),
                material_type=material.spool_snapshot.get("material_type"),
                color_hex=material.spool_snapshot.get("color_hex"),
            )
            for material in job.materials
        ],
        events=[
            PrintJobEventResponse(
                id=event.id,
                status=event.status,
                source=event.source,
                note=(event.details or {}).get("note"),
                occurred_at=event.occurred_at,
                received_at=event.received_at,
            )
            for event in job.events
        ],
        usage_segments=usage_segments,
        usage_issues=_usage_issues(job),
        tracking_interrupted=interrupted and not outcome_unknown,
        outcome_unknown=outcome_unknown,
    )


async def list_print_jobs(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int | None,
    page: int,
    size: int,
) -> PrintJobListResponse:
    # A workshop has one print history, as it has one set of printers and spools.
    filters = [PrintJob.user_id.in_(await workshop_peer_ids(db, user_id))]
    if physical_printer_id is not None:
        filters.append(PrintJob.physical_printer_id == physical_printer_id)
    total = await db.scalar(select(func.count()).select_from(PrintJob).where(*filters))
    jobs = list(
        (
            await db.execute(
                select(PrintJob)
                .where(*filters)
                .options(*_job_load_options())
                .order_by(PrintJob.created_at.desc(), PrintJob.id.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        )
        .scalars()
        .unique()
    )
    return PrintJobListResponse(items=await _responses(db, jobs), total=total or 0)


async def get_print_job(db: AsyncSession, *, user_id: int, job_id: int) -> PrintJobResponse:
    job = await load_print_job(db, user_id=user_id, job_id=job_id)
    return (await _responses(db, [job]))[0]


async def create_print_job(
    db: AsyncSession, *, user_id: int, payload: PrintJobCreate
) -> PrintJobResponse:
    # Serialize idempotent creates for one account. SQLite ignores FOR UPDATE;
    # PostgreSQL, which serves production, closes the no-row insertion race.
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    payload_hash = _hash_payload(payload.model_dump(mode="json"))
    existing = await db.scalar(
        select(PrintJob).where(
            PrintJob.user_id == user_id,
            PrintJob.source == "manual",
            PrintJob.source_ref == payload.idempotency_key,
        )
    )
    if existing is not None:
        if existing.source_payload_hash != payload_hash:
            raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
        return await get_print_job(db, user_id=user_id, job_id=existing.id)

    printer = await db.scalar(
        select(UserPrinterDevice).where(
            UserPrinterDevice.id == payload.physical_printer_id,
            await visible_printer_clause(db, user_id),
        )
    )
    if printer is None:
        raise_error(404, ERR_ACCESS_DENIED)

    calculation = None
    if payload.calculator_history_id is not None:
        calculation = await db.scalar(
            select(CalculatorHistoryEntry).where(
                CalculatorHistoryEntry.id == payload.calculator_history_id,
                CalculatorHistoryEntry.user_id == user_id,
            )
        )
        if calculation is None:
            raise_error(409, ERR_PRINT_JOB_REFERENCE_INVALID)
        if payload.calculator_job_key is not None:
            parsed = calculation.parsed_gcode or {}
            known_keys = {
                row.get("job_key") for row in parsed.get("jobs", []) if isinstance(row, dict)
            }
            if payload.calculator_job_key not in known_keys:
                raise_error(409, ERR_PRINT_JOB_REFERENCE_INVALID)

    slice_report = None
    if payload.orca_slice_report_id is not None:
        slice_report = await db.scalar(
            select(OrcaSliceReport).where(
                OrcaSliceReport.id == payload.orca_slice_report_id,
                OrcaSliceReport.user_id == user_id,
            )
        )
        if slice_report is None or (
            slice_report.physical_printer_id is not None
            and slice_report.physical_printer_id != printer.id
        ):
            raise_error(409, ERR_PRINT_JOB_REFERENCE_INVALID)

    spool_ids = {item.spool_id for item in payload.materials}
    spools = list(
        (
            await db.execute(
                select(UserSpool)
                .where(UserSpool.id.in_(spool_ids), await visible_spool_clause(db, user_id))
                .options(selectinload(UserSpool.filament).selectinload(Filament.brand))
            )
        ).scalars()
    )
    spools_by_id = {spool.id: spool for spool in spools}
    if set(spools_by_id) != spool_ids:
        raise_error(404, ERR_ACCESS_DENIED)

    now = _now()
    job = PrintJob(
        user_id=user_id,
        physical_printer_id=printer.id,
        calculator_history_id=calculation.id if calculation is not None else None,
        calculator_job_key=payload.calculator_job_key,
        orca_slice_report_id=slice_report.id if slice_report is not None else None,
        title=payload.title,
        status=PrintJobStatus.prepared,
        source="manual",
        source_ref=payload.idempotency_key,
        source_payload_hash=payload_hash,
        printer_name_snapshot=printer.name,
        calculation_title_snapshot=calculation.title if calculation is not None else None,
        file_name_snapshot=slice_report.file_name if slice_report is not None else None,
        estimated_duration_s=(
            payload.estimated_duration_s
            if payload.estimated_duration_s is not None
            else _estimated_duration_from_calculation(calculation, payload.calculator_job_key)
        ),
    )
    db.add(job)
    await db.flush()
    for item in payload.materials:
        db.add(
            PrintJobMaterial(
                print_job_id=job.id,
                spool_id=item.spool_id,
                material_line_key=item.material_line_key,
                tool_index=item.tool_index,
                planned_weight_g=item.planned_weight_g,
                spool_snapshot=_material_snapshot(spools_by_id[item.spool_id]),
            )
        )
    db.add(
        PrintJobEvent(
            print_job_id=job.id,
            user_id=user_id,
            status=PrintJobStatus.prepared,
            source="user",
            event_key=f"create:{payload.idempotency_key}",
            payload_hash=payload_hash,
            occurred_at=now,
        )
    )
    await db.commit()
    return await get_print_job(db, user_id=user_id, job_id=job.id)


async def transition_print_job(
    db: AsyncSession,
    *,
    user_id: int,
    job_id: int,
    payload: PrintJobTransitionCreate,
) -> PrintJobResponse:
    job = await db.scalar(
        select(PrintJob)
        .where(PrintJob.id == job_id, PrintJob.user_id.in_(await workshop_peer_ids(db, user_id)))
        .with_for_update()
    )
    if job is None:
        raise_error(404, ERR_PRINT_JOB_NOT_FOUND)

    payload_hash = _hash_payload(payload.model_dump(mode="json"))
    event_key = f"user:{payload.idempotency_key}"
    existing = await db.scalar(
        select(PrintJobEvent).where(
            PrintJobEvent.print_job_id == job.id,
            PrintJobEvent.event_key == event_key,
        )
    )
    if existing is not None:
        if existing.payload_hash != payload_hash:
            raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
        return await get_print_job(db, user_id=user_id, job_id=job.id)

    if payload.status not in ALLOWED_TRANSITIONS[job.status]:
        raise_error(
            409,
            ERR_PRINT_JOB_INVALID_TRANSITION,
            params={"from": job.status.value, "to": payload.status.value},
        )

    now = _now()
    job.status = payload.status
    if payload.status == PrintJobStatus.printing and job.started_at is None:
        job.started_at = now
    if payload.status in TERMINAL_STATUSES:
        job.finished_at = now
    db.add(
        PrintJobEvent(
            print_job_id=job.id,
            user_id=user_id,
            status=payload.status,
            source="user",
            event_key=event_key,
            payload_hash=payload_hash,
            details={"note": payload.note} if payload.note else None,
            occurred_at=now,
        )
    )
    await db.commit()
    return await get_print_job(db, user_id=user_id, job_id=job.id)


async def ensure_provider_job_materials(
    db: AsyncSession,
    *,
    job: PrintJob,
    materials: list[tuple[UserSpool, str | None, int | None]],
) -> list[PrintJobMaterial]:
    """Name these spools in the job's history; returns the ones it did not have."""
    existing = set(
        (
            await db.execute(
                select(
                    PrintJobMaterial.spool_id,
                    PrintJobMaterial.material_line_key,
                ).where(PrintJobMaterial.print_job_id == job.id)
            )
        ).all()
    )
    added = []
    for spool, material_line_key, tool_index in materials:
        key = (spool.id, material_line_key)
        if key in existing:
            continue
        added.append(
            PrintJobMaterial(
                print_job_id=job.id,
                spool_id=spool.id,
                material_line_key=material_line_key,
                tool_index=tool_index,
                spool_snapshot=_material_snapshot(spool),
            )
        )
        existing.add(key)
    db.add_all(added)
    return added


async def ensure_provider_job_event(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    printer_name: str,
    source: str,
    source_ref: str,
    event_key: str,
    payload_hash: str,
    status: PrintJobStatus,
    title: str,
    file_name: str | None,
    actual_duration_s: float | None,
    materials: list[tuple[UserSpool, str | None, int | None]],
    occurred_at: datetime,
    started_at: datetime | None = None,
    details: dict | None = None,
) -> tuple[PrintJob, bool]:
    """Create or advance one provider job and reject terminal replays.

    The adapter owns transport replay. This job-level identity additionally
    prevents a terminal retry under a different transport event from consuming
    material twice, while checkpoints may add new deltas to the same attempt.
    """
    if status not in {PrintJobStatus.printing, PrintJobStatus.paused, *TERMINAL_STATUSES}:
        raise ValueError("unsupported provider job status")
    existing = await db.scalar(
        select(PrintJob)
        .where(
            PrintJob.user_id == user_id,
            PrintJob.source == source,
            PrintJob.source_ref == source_ref,
        )
        .with_for_update()
    )
    if existing is not None:
        previous_status = existing.status
        if existing.status in TERMINAL_STATUSES:
            if existing.status != status or existing.source_payload_hash != payload_hash:
                raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
            return existing, False
        if status in TERMINAL_STATUSES:
            if status not in ALLOWED_TRANSITIONS[existing.status]:
                raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
            existing.status = status
            existing.source_payload_hash = payload_hash
            existing.actual_duration_s = actual_duration_s
            existing.finished_at = occurred_at
        elif status != existing.status:
            if status not in ALLOWED_TRANSITIONS[existing.status]:
                raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
            existing.status = status
            if status == PrintJobStatus.printing and existing.started_at is None:
                existing.started_at = started_at or occurred_at
        if existing.file_name_snapshot is None and file_name is not None:
            existing.file_name_snapshot = file_name
        if existing.started_at is None and started_at is not None:
            existing.started_at = started_at
        await ensure_provider_job_materials(db, job=existing, materials=materials)
        if status != previous_status:
            # Lifecycle events stay compact: periodic/tool checkpoints do not
            # duplicate the current state, while pause/resume/terminal do.
            db.add(
                PrintJobEvent(
                    print_job_id=existing.id,
                    user_id=user_id,
                    status=status,
                    source=source,
                    event_key=event_key,
                    payload_hash=payload_hash,
                    details=details,
                    occurred_at=occurred_at,
                )
            )
        await db.flush()
        return existing, True

    if status in TERMINAL_STATUSES:
        source_payload_hash = payload_hash
        finished_at = occurred_at
    else:
        source_payload_hash = _hash_payload({"source": source, "source_ref": source_ref})
        finished_at = None
    if started_at is None and status in {PrintJobStatus.printing, PrintJobStatus.paused}:
        started_at = occurred_at
    job = PrintJob(
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        title=title,
        status=status,
        source=source,
        source_ref=source_ref,
        source_payload_hash=source_payload_hash,
        printer_name_snapshot=printer_name,
        file_name_snapshot=file_name,
        actual_duration_s=actual_duration_s,
        started_at=started_at,
        finished_at=finished_at,
    )
    db.add(job)
    await db.flush()
    await ensure_provider_job_materials(db, job=job, materials=materials)
    db.add(
        PrintJobEvent(
            print_job_id=job.id,
            user_id=user_id,
            status=status,
            source=source,
            event_key=event_key,
            payload_hash=payload_hash,
            details=details,
            occurred_at=occurred_at,
        )
    )
    await db.flush()
    return job, True


async def confirmed_consumption_for_job(db: AsyncSession, job_id: int) -> float:
    events = await db.scalars(
        select(PresetUsageEvent).where(
            PresetUsageEvent.print_job_id == job_id
        )
    )
    return sum(confirmed_event_weight(event) for event in events)
