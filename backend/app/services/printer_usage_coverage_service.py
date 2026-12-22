"""One print followed by two helpers: what of a report nobody has charged yet.

FH Edge and the OrcaSlicer plugin can follow the same printer. Both report the
same filament, and either may miss a part of a print. A report therefore says
where in the print each amount was used and when, and here it is compared with
what was already charged on that printer. Only the rest is charged.

Two reports are about the same filament when they name the same stretch of the
print at the same time. The time matters: the same file printed again passes
the same places. Reports that measure the place differently, or not at all, are
compared by time alone, as if the filament had run evenly.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material_system import PhysicalPrinterConnector
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.print_job import PrintJob
from app.schemas.printer_usage import PrinterUsageEvent, PrinterUsageItem

# The clocks of two helpers never agree to the second, even after each was
# compared with the server's.
CLOCK_TOLERANCE = timedelta(minutes=2)
# A print is still the same one when its next helper came this much later.
JOB_CONTINUES_WITHIN = timedelta(days=1)
# A smaller share of a stretch is rounding, not filament.
_LEAST_SHARE = 1e-6


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _meta_time(meta: dict, name: str) -> datetime | None:
    value = meta.get(name)
    return _utc(datetime.fromisoformat(value)) if isinstance(value, str) else None


def shift_usage_times(payload: PrinterUsageEvent, offset: timedelta) -> PrinterUsageEvent:
    """The event with its times on the server's clock."""

    def shifted(value: datetime | None) -> datetime | None:
        return None if value is None else _utc(value) + offset

    return payload.model_copy(
        update={
            "started_at": shifted(payload.started_at),
            "observed_at": shifted(payload.observed_at),
            "items": [
                item.model_copy(
                    update={
                        "usage_started_at": shifted(item.usage_started_at),
                        "usage_ended_at": shifted(item.usage_ended_at),
                    }
                )
                for item in payload.items
            ],
        }
    )


def _item_times(
    item: PrinterUsageItem, payload: PrinterUsageEvent
) -> tuple[datetime | None, datetime | None]:
    started = item.usage_started_at or payload.started_at
    ended = item.usage_ended_at or payload.observed_at
    if started is None or ended is None:
        return None, None
    return min(_utc(started), _utc(ended)), _utc(ended)


class _Stretch(NamedTuple):
    begin: float
    end: float
    started: datetime
    ended: datetime

    def time_of(self, position: float) -> datetime:
        """When the print was there, as if the filament had run evenly."""
        share = (position - self.begin) / (self.end - self.begin) if self.end > self.begin else 0
        return self.started + (self.ended - self.started) * min(max(share, 0.0), 1.0)


def _same_time(one: _Stretch, other: _Stretch, tolerance: timedelta) -> bool:
    """Whether two stretches that name the same places are one run of the print.

    Runs that follow each other closely, such as the same file printed twice,
    also touch in time once the clocks are allowed to differ. There the places
    both name were passed at the end of one and at the start of the other.
    """
    together = min(one.ended, other.ended) - max(one.started, other.started)
    shorter = min(one.ended - one.started, other.ended - other.started)
    if together >= (min(shorter / 2, tolerance) if tolerance else shorter / 2):
        return True
    if together < -tolerance or not tolerance:
        return False
    place = (max(one.begin, other.begin) + min(one.end, other.end)) / 2
    return abs(one.time_of(place) - other.time_of(place)) <= 2 * tolerance


def _charged_part(
    item: PrinterUsageItem,
    started: datetime,
    ended: datetime,
    source_instance_id: str,
    meta: dict,
) -> tuple[float, float] | None:
    """The part of ``item`` one earlier charge covers, as shares of the item."""
    row_started = _meta_time(meta, "usage_started_at")
    row_ended = _meta_time(meta, "usage_ended_at") or _meta_time(meta, "observed_at")
    if row_started is None or row_ended is None:
        return None
    own = meta.get("source_instance_id") == source_instance_id
    same_slot = meta.get("slot_index") == item.slot_index
    axis = item.position_axis
    if axis is not None and meta.get("position_axis") == axis:
        if not same_slot and not axis.startswith("print_"):
            return None
        stretch = _Stretch(item.position_from, item.position_to, started, ended)
        row = _Stretch(
            float(meta["position_from"]), float(meta["position_to"]), row_started, row_ended
        )
        if not _same_time(stretch, row, timedelta() if own else CLOCK_TOLERANCE):
            return None
        length = stretch.end - stretch.begin
        return (row.begin - stretch.begin) / length, (row.end - stretch.begin) / length
    if own or not same_slot or ended <= started:
        # A helper's own reports follow one another.
        return None
    length = ended - started
    return (row_started - started) / length, (row_ended - started) / length


def _share_left(parts: Iterable[tuple[float, float]]) -> float:
    left, reached = 1.0, 0.0
    for begin, end in sorted(parts):
        begin, end = max(begin, reached), min(end, 1.0)
        if end > begin:
            left -= end - begin
            reached = end
    return left


async def uncharged_items(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
) -> list[PrinterUsageItem]:
    """The items of ``payload``, each cut down to what no report has charged yet.

    A cut item keeps the ends of its stretch: with it, all of the stretch is
    accounted for. The caller holds :func:`lock_printer_usage`.
    """
    times = [_item_times(item, payload) for item in payload.items]
    known = [started for started, _ in times if started is not None]
    if not known:
        return payload.items
    charged = [
        meta
        for meta in await db.scalars(
            select(PresetUsageEvent.meta).where(
                PresetUsageEvent.device_id == connector.physical_printer_id,
                PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
                # A charge is written down after the filament has run.
                PresetUsageEvent.created_at >= min(known) - CLOCK_TOLERANCE,
            )
        )
        if isinstance(meta, dict)
    ]
    result = []
    for item, (started, ended) in zip(payload.items, times, strict=True):
        if started is None or ended is None:
            result.append(item)
            continue
        parts = (
            _charged_part(item, started, ended, source_instance_id, meta) for meta in charged
        )
        left = _share_left(part for part in parts if part is not None)
        if left >= 1.0 - _LEAST_SHARE:
            result.append(item)
        elif left > _LEAST_SHARE:
            result.append(
                item.model_copy(
                    update={
                        field: getattr(item, field) * left
                        for field in ("used_length_mm", "used_weight_g")
                        if getattr(item, field) is not None
                    }
                )
            )
    return result


async def find_shared_print_job(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    payload: PrinterUsageEvent,
    source: str,
    source_ref: str,
) -> PrintJob | None:
    """The entry of the print history this report belongs to, whoever made it.

    A print is one entry however many helpers followed it. Another helper's
    entry is this print when it is about the same file at the same time, or
    when this report goes on from where that one stopped. Of several runs of
    one file it is the one that shares the most time with the report.
    """
    printer_jobs = select(PrintJob).where(
        PrintJob.user_id == connector.user_id, PrintJob.source == source
    )
    own = await db.scalar(
        printer_jobs.where(PrintJob.source_ref == source_ref).with_for_update()
    )
    if own is not None or not payload.file_name or payload.started_at is None:
        return own
    started = _utc(payload.started_at)
    observed = _utc(payload.observed_at) if payload.observed_at is not None else started
    candidates = await db.scalars(
        printer_jobs.where(
            PrintJob.physical_printer_id == connector.physical_printer_id,
            PrintJob.file_name_snapshot == payload.file_name,
            PrintJob.started_at <= observed + CLOCK_TOLERANCE,
        )
        .order_by(PrintJob.started_at.desc(), PrintJob.id.desc())
        .limit(5)
        .with_for_update()
    )
    shared, longest = None, None
    for job in candidates.all():
        if job.source_ref.startswith(f"{connector.id}:"):
            # This helper tells its own prints apart.
            continue
        began = _utc(job.started_at)
        begun_together = abs(began - started) <= CLOCK_TOLERANCE
        if job.finished_at is not None:
            ended = _utc(job.finished_at)
            together = min(ended, observed) - max(began, started)
            # Runs that follow each other closely touch, as the clocks differ.
            shorter = min(ended - began, observed - started)
            if ended <= started or (
                together < min(shorter / 2, CLOCK_TOLERANCE) and not begun_together
            ):
                continue
        else:
            if began >= observed and not begun_together:
                continue
            ended = await _goes_on(db, job, payload, source_instance_id, started)
            if ended is None:
                continue
            together = min(ended, observed) - max(began, started)
        if longest is None or together > longest:
            shared, longest = job, together
    return shared


async def _goes_on(
    db: AsyncSession,
    job: PrintJob,
    payload: PrinterUsageEvent,
    source_instance_id: str,
    started: datetime,
) -> datetime | None:
    """When a print whose end nobody reported was last heard of, if ``payload`` is about it."""
    charged = [
        meta
        for meta in await db.scalars(
            select(PresetUsageEvent.meta).where(PresetUsageEvent.print_job_id == job.id)
        )
        if isinstance(meta, dict)
    ]
    own = {
        meta.get("job_id")
        for meta in charged
        if meta.get("source_instance_id") == source_instance_id
    }
    last = max(
        (at for meta in charged if (at := _meta_time(meta, "observed_at")) is not None),
        default=_utc(job.started_at),
    )
    if own:
        return last if payload.job_id in own else None
    if started - last > JOB_CONTINUES_WITHIN:
        return None
    if last >= started:
        return last
    first = payload.items[0] if payload.items else None
    reached = max(
        (
            float(meta["position_to"])
            for meta in charged
            if first is not None
            and first.position_axis is not None
            and meta.get("position_axis") == first.position_axis
            and (
                first.position_axis.startswith("print_")
                or meta.get("slot_index") == first.slot_index
            )
        ),
        default=None,
    )
    if reached is None or first.position_from < reached - _LEAST_SHARE:
        return None
    return last
