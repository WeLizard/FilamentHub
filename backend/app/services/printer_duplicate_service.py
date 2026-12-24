"""Which printer cards look like one machine set up twice.

Two OrcaSlicers watching one printer report every run within seconds of each
other, under the same file name, so a run both cards recorded is the evidence.
A print farm does the same thing on purpose: it starts one file on several
machines at once. What tells the two apart is what one machine cannot do:
print two different files at the same time.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ERR_DEVICE_NOT_FOUND, raise_error
from app.models.print_job import PrintJob
from app.models.printer_distinct_pair import PrinterDistinctPair
from app.models.user_printer_device import UserPrinterDevice
from app.services.printer_confirmation_service import confirmed_printer_clause
from app.services.workshop_scope import visible_printer_clause

# Two connections watching one machine report the same print within seconds;
# a print of the same file minutes apart is another print.
SAME_PRINT_WITHIN = timedelta(minutes=5)
DUPLICATE_LOOKBACK = timedelta(days=180)
# One file started on this many cards at once is a batch, not a repeated report.
BATCH_CARDS = 3

Pair = tuple[int, int]


@dataclass(frozen=True)
class _Run:
    printer_id: int
    file_name: str
    started_at: datetime
    # The latest moment the machine is known to have still been printing it.
    busy_until: datetime | None


def aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def _pair(one: int, other: int) -> Pair:
    return (min(one, other), max(one, other))


def _busy_until(
    source: str, started_at: datetime, finished_at: datetime | None, duration_s: float | None
) -> datetime | None:
    """A print whose end came late, after a lost connection, ends by its own duration.

    A print kept by hand has the times of the person's clicks and proves nothing.
    """
    if source == "manual":
        return None
    ends = [aware(finished_at)] if finished_at is not None else []
    if duration_s:
        ends.append(started_at + timedelta(seconds=duration_s))
    return min(ends, default=None)


def _shared_runs(runs: list[_Run]) -> dict[Pair, list[tuple[_Run, _Run]]]:
    """Runs of one file that exactly two cards started together."""
    by_file: dict[str, list[_Run]] = defaultdict(list)
    for run in runs:
        by_file[run.file_name].append(run)
    shared: dict[Pair, list[tuple[_Run, _Run]]] = defaultdict(list)
    for same_file in by_file.values():
        starts = [run.started_at for run in same_file]
        for index, run in enumerate(same_file):
            together = same_file[index + 1 : bisect_right(starts, run.started_at + SAME_PRINT_WITHIN)]
            seen: set[int] = set()
            for other in together:
                if other.printer_id == run.printer_id or other.printer_id in seen:
                    continue
                seen.add(other.printer_id)
                around = same_file[
                    bisect_left(starts, run.started_at - SAME_PRINT_WITHIN) :
                    bisect_right(starts, other.started_at + SAME_PRINT_WITHIN)
                ]
                if len({near.printer_id for near in around}) < BATCH_CARDS:
                    shared[_pair(run.printer_id, other.printer_id)].append((run, other))
    return shared


def _printed_apart(first: list[_Run], second: list[_Run], shared: set[_Run]) -> bool:
    """Whether the two cards were printing different files at one moment.

    A run both cards recorded says nothing here: each card's own end of it may
    be late, and it is one print.
    """
    for one, other in ((first, second), (second, first)):
        starts = [run.started_at for run in other]
        for run in one:
            if run.busy_until is None or run in shared:
                continue
            for index in range(bisect_right(starts, run.started_at + SAME_PRINT_WITHIN), len(other)):
                candidate = other[index]
                if candidate.started_at + SAME_PRINT_WITHIN >= run.busy_until:
                    break
                if candidate.file_name != run.file_name and candidate not in shared:
                    return True
    return False


async def find_duplicate_printers(db: AsyncSession, user_id: int) -> list[dict]:
    """Pairs of cards that look like one machine, the most repeated first.

    Ruled out: two known, different catalog models; a pair that was once busy
    with different files at the same time; a pair the person called different.
    """
    models = dict(
        (
            await db.execute(
                select(UserPrinterDevice.id, UserPrinterDevice.printer_id).where(
                    await visible_printer_clause(db, user_id), confirmed_printer_clause()
                )
            )
        )
        .tuples()
        .all()
    )
    if len(models) < 2:
        return []
    rows = (
        await db.execute(
            select(
                PrintJob.physical_printer_id,
                PrintJob.file_name_snapshot,
                PrintJob.source,
                PrintJob.started_at,
                PrintJob.finished_at,
                PrintJob.actual_duration_s,
            )
            .where(
                PrintJob.physical_printer_id.in_(list(models)),
                PrintJob.file_name_snapshot.is_not(None),
                PrintJob.started_at.is_not(None),
                PrintJob.started_at >= datetime.now(timezone.utc) - DUPLICATE_LOOKBACK,
            )
            .order_by(PrintJob.started_at, PrintJob.id)
        )
    ).all()
    by_printer: dict[int, list[_Run]] = defaultdict(list)
    runs = []
    for printer_id, file_name, source, started_at, finished_at, duration_s in rows:
        started_at = aware(started_at)
        run = _Run(
            printer_id, file_name, started_at, _busy_until(source, started_at, finished_at, duration_s)
        )
        runs.append(run)
        by_printer[printer_id].append(run)

    shared = _shared_runs(runs)
    if not shared:
        return []
    answered = set(
        (
            await db.execute(
                select(
                    PrinterDistinctPair.first_printer_id, PrinterDistinctPair.second_printer_id
                ).where(PrinterDistinctPair.first_printer_id.in_([first for first, _ in shared]))
            )
        )
        .tuples()
        .all()
    )
    found = []
    for (first, second), together in shared.items():
        known = {models[first], models[second]}
        if (first, second) in answered or (None not in known and len(known) > 1):
            continue
        same = {run for pair in together for run in pair}
        if _printed_apart(by_printer[first], by_printer[second], same):
            continue
        found.append({"printer_ids": [first, second], "shared_prints": len(together)})
    return sorted(found, key=lambda item: (-item["shared_prints"], item["printer_ids"]))


async def _remember(db: AsyncSession, pairs: set[Pair]) -> None:
    for first, second in sorted(pairs):
        try:
            async with db.begin_nested():
                db.add(PrinterDistinctPair(first_printer_id=first, second_printer_id=second))
        except IntegrityError:
            # Answered a moment earlier, or a card is already gone.
            pass


async def mark_printers_different(db: AsyncSession, user_id: int, one: int, other: int) -> None:
    """Keep the person's answer, so nobody in the workshop is asked again."""
    visible = await db.scalars(
        select(UserPrinterDevice.id).where(
            await visible_printer_clause(db, user_id), UserPrinterDevice.id.in_([one, other])
        )
    )
    if set(visible.all()) != {one, other}:
        raise_error(404, ERR_DEVICE_NOT_FOUND)
    await _remember(db, {_pair(one, other)})


async def inherit_different_answers(db: AsyncSession, source_id: int, target_id: int) -> None:
    """A merged card's answers hold for the card that keeps its prints."""
    rows = await db.execute(
        select(PrinterDistinctPair.first_printer_id, PrinterDistinctPair.second_printer_id).where(
            or_(
                PrinterDistinctPair.first_printer_id == source_id,
                PrinterDistinctPair.second_printer_id == source_id,
            )
        )
    )
    others = {printer_id for pair in rows.tuples().all() for printer_id in pair}
    await _remember(db, {_pair(target_id, other) for other in others - {source_id, target_id}})
