"""One place that writes down a spool's consumption history."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_USAGE_EVENT_ALREADY_REVERTED,
    ERR_USAGE_EVENT_NOT_FOUND,
    ERR_USAGE_EVENT_NOT_REVERTIBLE,
    ERR_USAGE_EVENT_REVERT_LATER_FIRST,
    raise_error,
)
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.print_job import PrintJobMaterial
from app.models.user_spool import UserSpool, UserSpoolState
from app.schemas.spool import SpoolUsageEventResponse
from app.services.stock_alert_service import refresh_stock_alerts
from app.services.workshop_scope import workshop_peer_ids

_OCTOPRINT_IDEMPOTENCY_PREFIX = "octoprint:"
_RETRY_REPLAY_WINDOW = timedelta(seconds=15)
_MOONRAKER_REPEAT_WINDOW = timedelta(seconds=30)
# Moonraker's default Spoolman sync_rate is 5 s; a failed delta is re-added to
# its pending total and goes out again with the next cycle's delta.
_MOONRAKER_SYNC_INTERVAL = timedelta(seconds=5)
_SPOOLMAN_CHECKPOINT_WINDOW = timedelta(minutes=5)
_SPOOLMAN_CHECKPOINT_AGGREGATION = "spoolman_delta_window"
# Grams a print used beyond what its spool still held by calculation.
SPOOL_SHORTAGE = "spool_shortage_g"
# The reason of a record made by a person who said which spool a print used
# when the printer could not.
OWNER_PRINT_CHARGE = "print_charge"


async def latest_spool_balance_observations(
    db: AsyncSession, spool_ids: Iterable[int]
) -> dict[int, datetime]:
    """Read the authoritative balance boundaries from the existing audit ledger."""
    events = await db.scalars(
        select(PresetUsageEvent)
        .where(
            PresetUsageEvent.spool_id.in_(set(spool_ids)),
            or_(
                PresetUsageEvent.event_type == PresetUsageEventType.reconcile_adjust,
                and_(
                    PresetUsageEvent.event_type == PresetUsageEventType.manual_adjust,
                    PresetUsageEvent.meta["balance_observed_at"].as_string().is_not(None),
                ),
            ),
        )
    )
    boundaries: dict[int, datetime] = {}
    for event in events:
        observed = (event.meta or {}).get("balance_observed_at")
        value = datetime.fromisoformat(observed) if isinstance(observed, str) else event.created_at
        value = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        # PostgreSQL created_at defaults to transaction start, which can precede a
        # measurement committed by another writer while this transaction waited.
        boundaries[event.spool_id] = max(value, boundaries.get(event.spool_id, value))
    return boundaries


async def latest_spool_balance_observation(db: AsyncSession, spool_id: int) -> datetime | None:
    return (await latest_spool_balance_observations(db, [spool_id])).get(spool_id)


def place_against_balance(
    balance_observed_at: datetime | None,
    *,
    started_at: datetime | None,
    ended_at: datetime | None,
    start_known: bool = True,
) -> tuple[str | None, float]:
    """How usage relates to the last weighing of its spool, and the share still to deduct.

    ``ended_at`` is None when the source did not say when the filament ran;
    ``start_known`` is False when ``started_at`` is a guess.
    """
    if balance_observed_at is None:
        return None, 1.0
    if ended_at is None:
        # Without a source time nothing proves the report is newer than
        # the weighing: charging it could subtract the same grams twice.
        return "needs_reconciliation", 1.0
    if ended_at <= balance_observed_at:
        return "already_in_balance", 1.0
    if started_at is None:
        return "needs_reconciliation", 1.0
    if started_at >= balance_observed_at:
        return None, 1.0
    if not start_known:
        # A guessed start would skew the fraction either way.
        return "needs_reconciliation", 1.0
    # The weighing fell inside the segment: only the part printed after it is
    # missing from the balance, assuming steady flow.
    return (
        "prorated_after_balance",
        (ended_at - balance_observed_at) / (ended_at - started_at),
    )


def deduct_from_balance(spool: UserSpool, weight_g: float) -> tuple[float, float]:
    """Take grams off a locked spool; says how many it gave and how many it lacked.

    The spool held more than its balance says when it lacks some: a spool is
    never charged below zero, so its print keeps what did not fit.
    """
    deducted = min(weight_g, max(0.0, spool.initial_weight_g - spool.used_weight_g))
    spool.used_weight_g += deducted
    return deducted, weight_g - deducted


def confirmed_event_weight(event: PresetUsageEvent) -> float:
    """A prior balance measurement can cover consumption without erasing the job fact."""
    meta = event.meta or {}
    if meta.get("reverted"):
        # Its reversal row carries -delta against the same job: the pair nets
        # to zero only if the original counts what was actually applied.
        return event.delta_weight_g or 0.0
    if meta.get("consumption_kind") == "estimated":
        return 0.0
    if meta.get("balance_accounting") in {
        "already_in_balance",
        "prorated_after_balance",
        "reconciled_by_measurement",
    }:
        return float(meta.get("reported_weight_g") or 0.0)
    return event.delta_weight_g or 0.0


def estimated_event_weight(event: PresetUsageEvent) -> float:
    meta = event.meta or {}
    if meta.get("consumption_kind") != "estimated" or meta.get("reverted"):
        return 0.0
    return float(meta.get("reported_weight_g") or 0.0)


def octoprint_job_ref(idempotency_key: str) -> str:
    """Namespace a transport key before storing it in the shared job reference."""
    return f"{_OCTOPRINT_IDEMPOTENCY_PREFIX}{idempotency_key}"


def _reported_weight(event: PresetUsageEvent) -> float | None:
    value = (event.meta or {}).get("reported_weight_g")
    if isinstance(value, (int, float)):
        return float(value)
    return event.delta_weight_g


async def find_printer_report_replay(
    db: AsyncSession,
    *,
    spool_id: int,
    device_id: int | None,
    provider: str | None,
    reported_weight_g: float,
    idempotency_key: str | None = None,
) -> tuple[PresetUsageEvent | None, bool, str | None]:
    """Find a committed report replay.

    An explicit key is durable and exact. The time-bounded fallback exists for
    the official OctoPrint Spoolman plugin, which retries PUT after response
    loss but currently sends no request identifier.
    """
    if idempotency_key is not None:
        job_ref = octoprint_job_ref(idempotency_key)
        existing = await db.scalar(
            select(PresetUsageEvent).where(
                PresetUsageEvent.spool_id == spool_id,
                PresetUsageEvent.device_id == device_id,
                PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
                PresetUsageEvent.job_ref == job_ref,
            )
        )
        if existing is not None:
            existing_weight = _reported_weight(existing)
            conflict = existing_weight is None or abs(existing_weight - reported_weight_g) > 1e-9
            return existing, conflict, "idempotency_key"
        return None, False, None

    if device_id is None or provider != "octoprint" or reported_weight_g <= 0:
        return None, False, None

    since = datetime.now(timezone.utc) - _RETRY_REPLAY_WINDOW
    recent = (
        await db.execute(
            select(PresetUsageEvent)
            .where(
                PresetUsageEvent.spool_id == spool_id,
                PresetUsageEvent.device_id == device_id,
                PresetUsageEvent.event_type == PresetUsageEventType.printer_report,
                PresetUsageEvent.created_at >= since,
            )
            .order_by(PresetUsageEvent.created_at.desc(), PresetUsageEvent.id.desc())
            .limit(4)
        )
    ).scalars()
    for event in recent:
        previous_weight = _reported_weight(event)
        if previous_weight is not None and abs(previous_weight - reported_weight_g) <= 1e-9:
            return event, False, "octoprint_retry_window"

    return None, False, None


def mark_printer_report_replay(event: PresetUsageEvent, *, reason: str) -> None:
    """Record suppressed transport retries without creating fake consumption."""
    notes = dict(event.meta or {})
    notes["suppressed_replay_count"] = int(notes.get("suppressed_replay_count", 0)) + 1
    notes["last_suppressed_replay_at"] = datetime.now(timezone.utc).isoformat()
    notes["replay_protection"] = reason
    event.meta = notes


async def find_spoolman_usage_checkpoint(
    db: AsyncSession,
    *,
    spool_id: int,
    device_id: int,
    preset_id: int | None,
) -> PresetUsageEvent | None:
    """Find the current bounded checkpoint for unkeyed Spoolman deltas.

    Moonraker already accumulates extrusion locally, but its transport
    interval is short. One bounded five-minute checkpoint keeps the
    exact applied total without turning every transport packet into a separate
    history row.  Only rows created for this aggregation contract are reused.
    """
    since = datetime.now(timezone.utc) - _SPOOLMAN_CHECKPOINT_WINDOW
    preset_condition = (
        PresetUsageEvent.preset_id.is_(None)
        if preset_id is None
        else PresetUsageEvent.preset_id == preset_id
    )
    checkpoint = await db.scalar(
        select(PresetUsageEvent)
        .where(
            PresetUsageEvent.spool_id == spool_id,
            PresetUsageEvent.device_id == device_id,
            PresetUsageEvent.event_type
            == PresetUsageEventType.printer_report,
            PresetUsageEvent.job_ref.is_(None),
            PresetUsageEvent.meta["aggregation"].as_string()
            == _SPOOLMAN_CHECKPOINT_AGGREGATION,
            preset_condition,
            PresetUsageEvent.created_at >= since,
        )
        .order_by(
            PresetUsageEvent.created_at.desc(),
            PresetUsageEvent.id.desc(),
        )
        .limit(1)
        .with_for_update()
    )
    if checkpoint is not None and not (checkpoint.meta or {}).get("reverted"):
        return checkpoint
    return None


def spoolman_usage_checkpoint_meta(
    *, reported_at: datetime, reported_weight_g: float
) -> dict:
    """Initial provenance for one bounded group of Moonraker deltas."""
    return {
        "aggregation": _SPOOLMAN_CHECKPOINT_AGGREGATION,
        "report_count": 1,
        "checkpoint_last_reported_at": reported_at.isoformat(),
        "checkpoint_last_reported_weight_g": reported_weight_g,
    }


def append_spoolman_usage_checkpoint(
    event: PresetUsageEvent,
    *,
    spool: UserSpool,
    applied_weight_g: float,
    reported_weight_g: float,
    used_length_mm: float | None,
    reported_at: datetime,
) -> None:
    """Merge one accepted transport delta into its current history checkpoint."""
    notes = dict(event.meta or {})
    # Moonraker keeps a delta whose request failed and sends it again, summed
    # with newer usage, on a later cycle; the request carries no id. A repeat is
    # flagged, never dropped: exact dedupe is impossible, and a false positive
    # only lowers the calculator confidence.
    last_weight = notes.get("checkpoint_last_reported_weight_g")
    last_at_raw = notes.get("checkpoint_last_reported_at")
    if isinstance(last_weight, (int, float)) and isinstance(last_at_raw, str):
        last_at = datetime.fromisoformat(last_at_raw)
        if last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=timezone.utc)
        gap = reported_at - last_at
        identical_resend = (
            abs(float(last_weight) - reported_weight_g) <= 1e-9
            and timedelta(0) <= gap <= _MOONRAKER_REPEAT_WINDOW
        )
        accumulated_retry = (
            gap > 2 * _MOONRAKER_SYNC_INTERVAL
            and reported_weight_g >= float(last_weight)
        )
        if identical_resend or accumulated_retry:
            notes["possible_repeat"] = True
            notes["possible_repeat_count"] = int(notes.get("possible_repeat_count", 0)) + 1
    notes["checkpoint_last_reported_weight_g"] = reported_weight_g
    previous_reported = _reported_weight(event) or 0.0
    notes["reported_weight_g"] = previous_reported + reported_weight_g
    if used_length_mm is not None:
        notes["used_length_mm"] = float(notes.get("used_length_mm") or 0.0) + used_length_mm
    notes["report_count"] = int(notes.get("report_count", 1)) + 1
    notes["checkpoint_last_reported_at"] = reported_at.isoformat()
    event.delta_weight_g = float(event.delta_weight_g or 0.0) + applied_weight_g
    event.remaining_weight_g = max(
        spool.initial_weight_g - spool.used_weight_g,
        0.0,
    )
    event.meta = notes


async def resolve_assigned_preset_id(
    db: AsyncSession,
    *,
    user_id: int,
    spool_id: int,
    physical_printer_id: int,
    material_system_id: int | None = None,
    slot_index: int | None = None,
) -> int | None:
    """Return only one exact current preset assignment for a printer report."""
    conditions = [
        MaterialSlotAssignment.user_id == user_id,
        MaterialSlotAssignment.spool_id == spool_id,
        MaterialSlotAssignment.preset_id.is_not(None),
        MaterialSlotAssignment.active.is_(True),
        MaterialSlot.user_id == user_id,
        MaterialSlot.active.is_(True),
        MaterialSystem.user_id == user_id,
        MaterialSystem.physical_printer_id == physical_printer_id,
        MaterialSystem.active.is_(True),
    ]
    if material_system_id is not None:
        conditions.append(MaterialSystem.id == material_system_id)
    if slot_index is not None:
        conditions.append(MaterialSlot.provider_index == slot_index)

    preset_ids = list(
        await db.scalars(
            select(MaterialSlotAssignment.preset_id)
            .join(
                MaterialSlot,
                MaterialSlot.id == MaterialSlotAssignment.material_slot_id,
            )
            .join(
                MaterialSystem,
                MaterialSystem.id == MaterialSlot.material_system_id,
            )
            .where(*conditions)
            .order_by(MaterialSlotAssignment.id)
            .limit(2)
        )
    )
    return int(preset_ids[0]) if len(preset_ids) == 1 else None


async def record_spool_usage(
    db: AsyncSession,
    *,
    spool: UserSpool,
    event_type: PresetUsageEventType,
    delta_weight_g: float | None,
    device_id: int | None = None,
    preset_id: int | None = None,
    print_job_id: int | None = None,
    job_ref: str | None = None,
    meta: dict | None = None,
    reported_weight_g: float | None = None,
) -> PresetUsageEvent:
    """Note one fact about a spool's consumption next to the running total.

    The total on the spool stays the number everything reads; this only says who
    changed it, when and by how much, so a mistake can be traced and undone.

    A printer can be wrong in either direction, so what it claimed is kept next
    to what actually fit on the spool. Transport replays are resolved before
    this function creates an event.
    """
    notes = dict(meta or {})
    balance_observed_at = notes.get("balance_observed_at")
    if (
        event_type in {PresetUsageEventType.manual_adjust, PresetUsageEventType.reconcile_adjust}
        and isinstance(balance_observed_at, str)
    ):
        pending = await db.scalars(
            select(PresetUsageEvent).where(
                PresetUsageEvent.spool_id == spool.id,
                or_(
                    PresetUsageEvent.meta["balance_accounting"].as_string()
                    == "needs_reconciliation",
                    PresetUsageEvent.meta[SPOOL_SHORTAGE].as_string().is_not(None),
                ),
            ).with_for_update().execution_options(populate_existing=True)
        )
        for previous in pending:
            settled = dict(previous.meta or {})
            settled.pop(SPOOL_SHORTAGE, None)
            if settled.get("balance_accounting") == "needs_reconciliation":
                settled["balance_accounting"] = "reconciled_by_measurement"
            settled["reconciled_balance_observed_at"] = balance_observed_at
            previous.meta = settled
    if reported_weight_g is not None:
        notes["reported_weight_g"] = reported_weight_g
    if "price_per_g" not in notes and spool.price is not None and spool.initial_weight_g > 0:
        # The cost of these grams outlives the spool and later price edits.
        notes["price_per_g"] = float(
            Decimal(str(spool.price)) / Decimal(str(spool.initial_weight_g))
        )
        currency = (spool.extra or {}).get("currency")
        if isinstance(currency, str) and currency:
            notes["currency"] = currency

    event = PresetUsageEvent(
        user_id=spool.user_id,
        device_id=device_id,
        preset_id=preset_id,
        print_job_id=print_job_id,
        spool_id=spool.id,
        event_type=event_type,
        delta_weight_g=delta_weight_g,
        remaining_weight_g=max(spool.initial_weight_g - spool.used_weight_g, 0.0),
        job_ref=job_ref,
        meta=notes or None,
    )
    db.add(event)
    if preset_id is not None and event_type == PresetUsageEventType.printer_report:
        from app.models.preset import Preset

        preset_author_id = await db.scalar(
            select(Preset.user_id).where(Preset.id == preset_id)
        )
        if preset_author_id is not None and preset_author_id != spool.user_id:
            from app.services.preset_funnel_metrics import record_preset_funnel_event

            record_preset_funnel_event(db, "confirmed_after_print")
    # An opening balance describes a spool as it arrives; it is not a drop.
    await refresh_stock_alerts(db, spool, announce=notes.get("reason") != "opening_balance")
    return event


async def list_spool_usage(
    db: AsyncSession, *, user_id: int, spool_id: int
) -> list[SpoolUsageEventResponse]:
    """A spool's consumption history, newest first."""
    spool = await db.get(UserSpool, spool_id)
    if spool is None or spool.user_id not in await workshop_peer_ids(db, user_id):
        raise_error(404, ERR_ACCESS_DENIED)

    rows = (
        (
            await db.execute(
                select(PresetUsageEvent)
                .where(
                    PresetUsageEvent.spool_id == spool_id,
                    PresetUsageEvent.user_id == spool.user_id,
                )
                .options(selectinload(PresetUsageEvent.device))
                .order_by(PresetUsageEvent.created_at.desc(), PresetUsageEvent.id.desc())
            )
        )
        .scalars()
        .all()
    )
    actor_ids = {
        actor_id
        for row in rows
        if isinstance(actor_id := (row.meta or {}).get("actor_user_id"), int)
    }
    actor_names: dict[int, str] = {}
    if actor_ids:
        from app.models.user import User

        names = await db.execute(select(User.id, User.username).where(User.id.in_(actor_ids)))
        actor_names = {int(user_id): name for user_id, name in names.all()}

    return [
        SpoolUsageEventResponse(
            id=row.id,
            event_type=row.event_type.value,
            delta_weight_g=row.delta_weight_g,
            remaining_weight_g=row.remaining_weight_g,
            device_name=row.device.name if row.device is not None else None,
            job_ref=row.job_ref,
            created_at=row.created_at,
            meta=row.meta,
            actor_name=actor_names.get((row.meta or {}).get("actor_user_id")),
        )
        for row in rows
    ]


async def _forget_owner_print_charge(db: AsyncSession, event: PresetUsageEvent) -> None:
    """The print did not use this spool after all: its history drops it too."""
    others = await db.scalars(
        select(PresetUsageEvent.meta).where(
            PresetUsageEvent.print_job_id == event.print_job_id,
            PresetUsageEvent.id > event.id,
        )
    )
    if any(
        event.id in ((meta or {}).get("answers") or {}).get("usage_event_ids", ())
        and not meta.get("reverted")
        for meta in others
    ):
        # Another spool was charged with what this one lacked. Undone alone,
        # this record would offer those grams for a second time.
        raise_error(409, ERR_USAGE_EVENT_REVERT_LATER_FIRST)
    material_id = (event.meta or {}).get("print_job_material_id")
    if isinstance(material_id, int):
        await db.execute(delete(PrintJobMaterial).where(PrintJobMaterial.id == material_id))


async def revert_spool_usage(
    db: AsyncSession, *, user_id: int, spool_id: int, event_id: int
) -> SpoolUsageEventResponse:
    """Give back what one record took, and say so in the history.

    The record stays: history is added to, never rewritten. A measurement is not
    reverted — it states what was actually on the spool, and pretending otherwise
    would fake the reading rather than correct a mistake.
    """
    spool = await db.scalar(
        select(UserSpool).where(UserSpool.id == spool_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if spool is None or spool.user_id not in await workshop_peer_ids(db, user_id):
        raise_error(404, ERR_ACCESS_DENIED)

    event = await db.scalar(
        select(PresetUsageEvent).where(PresetUsageEvent.id == event_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if event is None or event.spool_id != spool_id or event.user_id != spool.user_id:
        raise_error(404, ERR_USAGE_EVENT_NOT_FOUND)
    if event.event_type == PresetUsageEventType.reconcile_adjust:
        raise_error(409, ERR_USAGE_EVENT_NOT_REVERTIBLE)
    if (
        event.event_type == PresetUsageEventType.print_estimate
        and event.remaining_weight_g is None
    ):
        raise_error(409, ERR_USAGE_EVENT_NOT_REVERTIBLE)

    notes = dict(event.meta or {})
    if notes.get("reverted"):
        raise_error(409, ERR_USAGE_EVENT_ALREADY_REVERTED)
    if notes.get("reason") == OWNER_PRINT_CHARGE:
        await _forget_owner_print_charge(db, event)

    delta = event.delta_weight_g or 0.0
    restored = spool.used_weight_g - delta
    if restored < 0 or restored > spool.initial_weight_g:
        raise_error(409, ERR_USAGE_EVENT_NOT_REVERTIBLE)

    spool.used_weight_g = restored
    if spool.state == UserSpoolState.empty and spool.remaining_weight_g > 0:
        # Back on the shelf rather than into a slot: where it goes is the person's
        # call, and the slot was cleared when the spool ran out.
        spool.state = UserSpoolState.shelf

    notes["reverted"] = True
    event.meta = notes

    reversal = await record_spool_usage(
        db,
        spool=spool,
        event_type=PresetUsageEventType.manual_adjust,
        delta_weight_g=-delta,
        device_id=event.device_id,
        print_job_id=event.print_job_id,
        meta={
            "reverts_event_id": event.id,
            **({"actor_user_id": user_id} if user_id != spool.user_id else {}),
            **{key: notes[key] for key in ("price_per_g", "currency") if key in notes},
            # Only a spool-level correction was a weighing; a printer report that
            # carries the key (prorated) must not turn its reversal into one.
            **({"balance_observed_at": datetime.now(timezone.utc).isoformat()}
               if notes.get("balance_observed_at")
               and event.event_type == PresetUsageEventType.manual_adjust
               else {}),
        },
    )
    await db.commit()
    await db.refresh(reversal)
    return SpoolUsageEventResponse(
        id=reversal.id,
        event_type=reversal.event_type.value,
        delta_weight_g=reversal.delta_weight_g,
        remaining_weight_g=reversal.remaining_weight_g,
        device_name=None,
        job_ref=None,
        created_at=reversal.created_at,
        meta=reversal.meta,
    )
