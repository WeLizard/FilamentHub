"""The owner says which spool a print used when the printer could not.

A print keeps the filament nobody was charged for together with the reason.
Here it is charged to the spool a person names. The record can be undone from
the spool's own history, and the print is then uncharged again.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import (
    ERR_PRINT_JOB_REPLAY_CONFLICT,
    ERR_PRINT_JOB_USAGE_ANSWERED,
    ERR_SPOOL_NOTHING_LEFT,
    raise_error,
)
from app.models.filament import Filament
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.print_job import PrintJob
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.schemas.print_job import (
    PrintJobChargeCreate,
    PrintJobChargeOption,
    PrintJobChargeOptionsResponse,
    PrintJobChargeResponse,
)
from app.services.material_reference_service import (
    filament_geometry,
    load_material_reference,
    weight_from_length,
)
from app.services.print_job_service import (
    UsageIssue,
    ensure_provider_job_materials,
    get_print_job,
    load_print_job,
    open_usage_issues,
)
from app.services.spool_service import (
    actor_meta,
    build_spool_responses,
    lock_reachable_spool,
    name_spool_owners,
)
from app.services.spool_usage_service import (
    OWNER_PRINT_CHARGE,
    SPOOL_SHORTAGE,
    deduct_from_balance,
    latest_spool_balance_observations,
    place_against_balance,
    record_spool_usage,
)
from app.services.stock_alert_service import announce_spool_out_by_estimate
from app.services.workshop_scope import visible_spool_clause

# A spool this printer used within this time is likely the one that is asked for.
RECENTLY_USED = timedelta(days=60)
MOST_LIKELY = 5


def _utc(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _open_issue(job: PrintJob, reason: str, slot_index: int | None) -> UsageIssue:
    for issue in open_usage_issues(job):
        if issue.reason == reason and issue.slot_index == slot_index:
            return issue
    raise_error(409, ERR_PRINT_JOB_USAGE_ANSWERED)


def _share_to_deduct(job: PrintJob, weighed_at: datetime | None) -> tuple[str | None, float]:
    """What a weighing made since the print leaves of its usage to deduct."""
    accounting, share = place_against_balance(
        weighed_at, started_at=_utc(job.started_at), ended_at=_utc(job.finished_at)
    )
    if accounting == "already_in_balance":
        return accounting, 0.0
    # Where the times decide nothing, the person who asks for the charge does.
    return (accounting, share) if accounting == "prorated_after_balance" else (None, 1.0)


class _Place(NamedTuple):
    printer_id: int
    printer_name: str
    slot_index: int


async def _places(db: AsyncSession, spool_ids: list[int]) -> dict[int, _Place]:
    rows = await db.execute(
        select(
            MaterialSlotAssignment.spool_id,
            UserPrinterDevice.id,
            UserPrinterDevice.name,
            MaterialSlot.provider_index,
        )
        .join(MaterialSlot, MaterialSlot.id == MaterialSlotAssignment.material_slot_id)
        .join(MaterialSystem, MaterialSystem.id == MaterialSlot.material_system_id)
        .join(UserPrinterDevice, UserPrinterDevice.id == MaterialSystem.physical_printer_id)
        .where(
            MaterialSlotAssignment.spool_id.in_(spool_ids),
            MaterialSlotAssignment.active.is_(True),
            MaterialSlot.active.is_(True),
            MaterialSystem.active.is_(True),
        )
    )
    return {spool_id: _Place(*place) for spool_id, *place in rows}


async def print_job_charge_options(
    db: AsyncSession, *, user_id: int, job_id: int, reason: str, slot_index: int | None
) -> PrintJobChargeOptionsResponse:
    """The spools the print may have used, the most likely first."""
    job = await load_print_job(db, user_id=user_id, job_id=job_id)
    issue = _open_issue(job, reason, slot_index)
    spools = list(
        await db.scalars(
            select(UserSpool)
            .where(
                await visible_spool_clause(db, user_id),
                UserSpool.state.in_((UserSpoolState.active, UserSpoolState.shelf)),
                # What did not fit on a spool cannot be charged to it either.
                UserSpool.id.notin_(issue.spool_ids),
            )
            .options(selectinload(UserSpool.filament))
        )
    )
    ids = [spool.id for spool in spools]
    places = await _places(db, ids)
    weighed = await latest_spool_balance_observations(db, ids)
    recent: dict[int, datetime] = {}
    if job.physical_printer_id is not None:
        recent = {
            spool_id: _utc(used_at)
            for spool_id, used_at in await db.execute(
                select(PresetUsageEvent.spool_id, func.max(PresetUsageEvent.created_at))
                .where(
                    PresetUsageEvent.device_id == job.physical_printer_id,
                    PresetUsageEvent.spool_id.in_(ids),
                    PresetUsageEvent.created_at >= datetime.now(timezone.utc) - RECENTLY_USED,
                )
                .group_by(PresetUsageEvent.spool_id)
            )
        }

    def in_printer(spool: UserSpool) -> bool:
        place = places.get(spool.id)
        return place is not None and place.printer_id == job.physical_printer_id

    def in_slot(spool: UserSpool) -> bool:
        return in_printer(spool) and places[spool.id].slot_index == issue.slot_index

    def likelihood(spool: UserSpool) -> tuple:
        used_at = _utc(spool.last_used_at or spool.created_at)
        return (
            not in_slot(spool),
            not in_printer(spool),
            -(recent[spool.id].timestamp()) if spool.id in recent else 0,
            -used_at.timestamp(),
            -spool.id,
        )

    spools.sort(key=likelihood)
    reference = await load_material_reference(db)
    responses = await name_spool_owners(db, await build_spool_responses(db, spools), user_id)
    options = []
    for spool, response in zip(spools, responses, strict=True):
        weight = issue.used_weight_g
        if weight is None and issue.used_length_mm is not None:
            weight = weight_from_length(
                issue.used_length_mm, *filament_geometry(spool.filament, reference)
            )
        place = places.get(spool.id)
        options.append(
            PrintJobChargeOption(
                spool=response,
                printer_name=place.printer_name if place is not None else None,
                slot_index=place.slot_index if place is not None else None,
                in_this_printer=in_printer(spool),
                in_this_slot=in_slot(spool),
                weight_g=weight,
                share_to_deduct=_share_to_deduct(job, weighed.get(spool.id))[1],
            )
        )
    likely = sum(1 for spool in spools if in_printer(spool) or spool.id in recent)
    return PrintJobChargeOptionsResponse(items=options, likely=min(likely, MOST_LIKELY))


async def charge_print_job(
    db: AsyncSession, *, user: User, job_id: int, payload: PrintJobChargeCreate
) -> PrintJobChargeResponse:
    """Charge one open issue of a print to a spool, once."""
    # The spool first, as the printer's own reports lock them.
    spool = await lock_reachable_spool(db, user, payload.spool_id)
    await db.scalar(select(PrintJob.id).where(PrintJob.id == job_id).with_for_update())
    job = await load_print_job(db, user_id=user.id, job_id=job_id)

    job_ref = f"{OWNER_PRINT_CHARGE}:{job.id}:{payload.idempotency_key}"
    made = next((usage for usage in job.usage_events if usage.job_ref == job_ref), None)
    if made is not None:
        meta = made.meta or {}
        if (made.spool_id, meta.get("reported_weight_g")) != (spool.id, payload.weight_g):
            raise_error(409, ERR_PRINT_JOB_REPLAY_CONFLICT)
        return PrintJobChargeResponse(
            job=await get_print_job(db, user_id=user.id, job_id=job.id),
            deducted_weight_g=made.delta_weight_g or 0.0,
        )

    issue = _open_issue(job, payload.reason, payload.slot_index)
    weighed_at = (await latest_spool_balance_observations(db, [spool.id])).get(spool.id)
    accounting, share = _share_to_deduct(job, weighed_at)
    deducted, shortage = deduct_from_balance(spool, payload.weight_g * share)
    if deducted <= 0 and shortage > 0:
        raise_error(409, ERR_SPOOL_NOTHING_LEFT)

    # Names the filament and its brand in the job's own history.
    await db.scalar(
        select(UserSpool)
        .where(UserSpool.id == spool.id)
        .options(selectinload(UserSpool.filament).selectinload(Filament.brand))
    )
    line = f"slot:{issue.slot_index}" if issue.slot_index is not None else None
    added = await ensure_provider_job_materials(db, job=job, materials=[(spool, line, None)])
    await db.flush()

    ended = _utc(job.finished_at) or datetime.now(timezone.utc)
    spool.last_used_at = max(ended, _utc(spool.last_used_at) or ended)
    spool.first_used_at = min(ended, _utc(spool.first_used_at) or ended)
    await record_spool_usage(
        db,
        spool=spool,
        event_type=PresetUsageEventType.manual_adjust,
        delta_weight_g=deducted,
        device_id=job.physical_printer_id,
        print_job_id=job.id,
        job_ref=job_ref,
        reported_weight_g=payload.weight_g,
        meta={
            "reason": OWNER_PRINT_CHARGE,
            "answers": {
                "reason": issue.reason,
                "slot_index": issue.slot_index,
                "usage_event_ids": list(issue.usage_event_ids),
            },
            "file_name": job.file_name_snapshot or job.title,
            "slot_index": issue.slot_index,
            "spool_id": spool.id,
            **actor_meta(user, spool),
            **({"print_job_material_id": added[0].id} if added else {}),
            **({"balance_accounting": accounting} if accounting is not None else {}),
            **({"prorated_fraction": round(share, 6)} if 0 < share < 1 else {}),
            **({SPOOL_SHORTAGE: shortage} if shortage > 0 else {}),
        },
    )
    if deducted > 0 and spool.remaining_weight_g <= 0:
        await announce_spool_out_by_estimate(db, spool)
    await db.commit()
    db.expire(job)
    return PrintJobChargeResponse(
        job=await get_print_job(db, user_id=user.id, job_id=job_id),
        deducted_weight_g=deducted,
    )
