"""Usage reported over a printer bridge: charged at once, or kept until needed.

One helper of a printer is deducted: FH Edge, or the OrcaSlicer plugin where
there is no Edge (``usage_role``). Another one that follows the same printer
has its reports kept. They are charged when the first one has gone silent or
has left the print behind, and only for the filament it did not report.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, PhysicalPrinterConnector
from app.models.printer_bridge_observation import PhysicalPrinterStatusObservation
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.printer_usage_waiting import PrinterUsageWaiting
from app.schemas.printer_usage import PrinterUsageEvent
from app.services.printer_usage_route_service import (
    USAGE_AUTHORITY_STALE_AFTER,
    lock_printer_usage,
    moonraker_link_deducts,
)
from app.services.printer_usage_service import (
    USAGE_RECEIPT_KIND,
    PrinterUsageResult,
    process_printer_usage_event,
    usage_payload_data,
)

logger = logging.getLogger(__name__)

PRINT_JOB_SOURCE = "printer_bridge"
WAITING_USAGE_SWEEP_SECONDS = 60.0
# Prints settled in one round; the rest are taken in the next one.
WAITING_PRINTS_PER_SWEEP = 200
# A print that could not be charged is left alone this long, or it would be
# tried every round and take the place of the others.
WAITING_USAGE_RETRY_AFTER = timedelta(hours=1)
_PRINTING_STATES = ("preparing", "printing", "paused", "attention")


def bridge_print_job_ref(connector_id: int, job_id: str) -> str:
    source_ref = f"{connector_id}:{job_id}"
    if len(source_ref) <= 200:
        return source_ref
    return f"{connector_id}:sha256:{hashlib.sha256(job_id.encode('utf-8')).hexdigest()}"


async def charge_bridge_usage(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    positioned: bool,
    clock_offset: timedelta = timedelta(),
    spools_in_slot: frozenset[int] = frozenset(),
) -> PrinterUsageResult:
    return await process_printer_usage_event(
        db,
        connector=connector,
        source_instance_id=source_instance_id,
        payload=payload,
        print_job_source=PRINT_JOB_SOURCE,
        print_job_source_ref=bridge_print_job_ref(connector.id, payload.job_id),
        adapter=f"{connector.provider}_{connector.transport}",
        positioned=positioned,
        clock_offset=clock_offset,
        spools_in_slot=spools_in_slot,
    )


async def _spools_in_their_slots(
    db: AsyncSession, connector: PhysicalPrinterConnector, payload: PrinterUsageEvent
) -> list[int]:
    """The spools ``payload`` names without a proof that sit where it says."""
    named = {
        (item.slot_index, item.spool_id)
        for item in payload.items
        if item.usage_route_proof is None
    }
    if not named:
        return []
    loaded = await db.execute(
        select(MaterialSlot.provider_index, MaterialSlotAssignment.spool_id)
        .join(MaterialSlotAssignment, MaterialSlotAssignment.material_slot_id == MaterialSlot.id)
        .where(
            MaterialSlot.material_system_id == connector.material_system_id,
            MaterialSlotAssignment.active.is_(True),
            MaterialSlotAssignment.spool_id.in_({spool_id for _, spool_id in named}),
        )
    )
    return sorted({spool_id for index, spool_id in loaded.all() if (index, spool_id) in named})


async def keep_usage_waiting(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    clock_offset: timedelta,
) -> bool:
    """Keep a report of a helper that is not deducted; False if it is known."""
    for model, name in (
        (PrinterUsageWaiting, PrinterUsageWaiting.event_id),
        (PrinterBridgeReceipt, PrinterBridgeReceipt.receipt_id),
    ):
        known = select(model.id).where(
            model.connector_id == connector.id,
            model.source_instance_id == source_instance_id,
            name == payload.event_id,
        )
        if model is PrinterBridgeReceipt:
            known = known.where(PrinterBridgeReceipt.receipt_kind == USAGE_RECEIPT_KIND)
        if await db.scalar(known) is not None:
            return False
    db.add(
        PrinterUsageWaiting(
            connector_id=connector.id,
            source_instance_id=source_instance_id,
            event_id=payload.event_id,
            job_id=payload.job_id,
            file_name=payload.file_name,
            payload=usage_payload_data(payload),
            clock_offset_s=clock_offset.total_seconds(),
            spools_in_slot=await _spools_in_their_slots(db, connector, payload),
            received_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()
    return True


async def due_waiting_prints(
    db: AsyncSession, *, now: datetime, limit: int = WAITING_PRINTS_PER_SWEEP
) -> list[tuple[int, str]]:
    """The prints whose kept reports are to be charged: ``(connector_id, job_id)``.

    While the deducted helper is in touch and says the printer is still on this
    print, its report may yet come. After that it is given as long as it may be
    silent before it loses the right.
    """
    silent_since = now - USAGE_AUTHORITY_STALE_AFTER
    prints = (
        select(
            PrinterUsageWaiting.connector_id,
            PrinterUsageWaiting.job_id,
            func.max(PrinterUsageWaiting.file_name).label("file_name"),
            func.max(PrinterUsageWaiting.received_at).label("received_at"),
            func.max(PrinterUsageWaiting.retry_at).label("retry_at"),
        )
        .group_by(PrinterUsageWaiting.connector_id, PrinterUsageWaiting.job_id)
        .subquery()
    )
    waiting = aliased(PhysicalPrinterConnector)
    holder = aliased(PhysicalPrinterConnector)
    status = PhysicalPrinterStatusObservation
    rows = await db.execute(
        select(prints.c.connector_id, prints.c.job_id)
        .join(waiting, waiting.id == prints.c.connector_id)
        .outerjoin(
            holder,
            and_(
                holder.material_system_id == waiting.material_system_id,
                holder.usage_authority.is_(True),
                holder.active.is_(True),
                holder.id != waiting.id,
            ),
        )
        .outerjoin(
            status,
            and_(
                status.connector_id == holder.id,
                status.state.in_(_PRINTING_STATES),
                status.received_at >= silent_since,
                or_(
                    status.job_name.is_(None),
                    prints.c.file_name.is_(None),
                    status.job_name == prints.c.file_name,
                ),
            ),
        )
        .where(
            or_(prints.c.retry_at.is_(None), prints.c.retry_at <= now),
            or_(
                holder.id.is_(None),
                holder.last_seen_at.is_(None),
                holder.last_seen_at < silent_since,
                and_(status.id.is_(None), prints.c.received_at < silent_since),
            ),
        )
        .order_by(prints.c.received_at)
        .limit(limit)
    )
    return [(connector_id, job_id) for connector_id, job_id in rows.all()]


async def charge_waiting_print(db: AsyncSession, connector_id: int, job_id: str) -> float:
    """Charge what one helper reported of a print and nobody else did. Commits."""
    printer_id = await db.scalar(
        select(PhysicalPrinterConnector.physical_printer_id).where(
            PhysicalPrinterConnector.id == connector_id
        )
    )
    if printer_id is None:
        return 0.0
    await lock_printer_usage(db, printer_id)
    connector = await db.scalar(
        select(PhysicalPrinterConnector)
        .where(PhysicalPrinterConnector.id == connector_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if connector is None:
        return 0.0
    events = (
        await db.scalars(
            select(PrinterUsageWaiting)
            .where(
                PrinterUsageWaiting.connector_id == connector_id,
                PrinterUsageWaiting.job_id == job_id,
            )
            .order_by(PrinterUsageWaiting.id)
            .with_for_update()
        )
    ).all()
    # Moonraker's own Spoolman link may have taken the printer over since; it
    # deducts the same filament without saying where in the print it was used.
    charged_elsewhere = await moonraker_link_deducts(db, connector)
    total = 0.0
    for event in events:
        if not charged_elsewhere:
            try:
                async with db.begin_nested():
                    result = await charge_bridge_usage(
                        db,
                        connector=connector,
                        source_instance_id=event.source_instance_id,
                        payload=PrinterUsageEvent.model_validate(event.payload),
                        positioned=True,
                        clock_offset=timedelta(seconds=event.clock_offset_s),
                        spools_in_slot=frozenset(event.spools_in_slot or ()),
                    )
                total += result.consumed_weight_g
            except HTTPException as exc:
                # The slot or the spool it was printed from is gone.
                logger.warning(
                    "A kept usage report could not be charged",
                    extra={"connector_id": connector_id, "refusal": exc.detail},
                )
        await db.delete(event)
    await db.commit()
    return total


async def sweep_waiting_usage(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """One round over the kept reports; the number of prints whose turn had come."""
    now = datetime.now(timezone.utc)
    async with session_factory() as db:
        due = await due_waiting_prints(db, now=now)
    for connector_id, job_id in due:
        try:
            async with session_factory() as db:
                await charge_waiting_print(db, connector_id, job_id)
        except Exception:
            # One print must not hold up the others.
            logger.warning(
                "Failed to charge the kept usage reports of a print",
                extra={"connector_id": connector_id},
                exc_info=True,
            )
            async with session_factory() as db:
                await db.execute(
                    update(PrinterUsageWaiting)
                    .where(
                        PrinterUsageWaiting.connector_id == connector_id,
                        PrinterUsageWaiting.job_id == job_id,
                    )
                    .values(retry_at=now + WAITING_USAGE_RETRY_AFTER)
                )
                await db.commit()
    return len(due)


async def run_waiting_usage_sweeper(
    session_factory: async_sessionmaker[AsyncSession],
    interval_seconds: float = WAITING_USAGE_SWEEP_SECONDS,
) -> None:
    """Charge kept reports whose turn has come, one print at a time."""
    while True:
        try:
            await sweep_waiting_usage(session_factory)
        except Exception:
            logger.warning("Failed to look through the kept usage reports", exc_info=True)
        await asyncio.sleep(interval_seconds)
