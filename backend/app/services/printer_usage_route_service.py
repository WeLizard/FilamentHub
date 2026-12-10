"""Server-issued historical routes, scoped to an authenticated printer bridge."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ERR_MATERIAL_ASSIGNMENT_CONFLICT, raise_error
from app.models.material_system import MaterialSlot, MaterialSystem, PhysicalPrinterConnector
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.user_printer_device import UserPrinterDevice
from app.schemas.printer_bridge import PrinterBridgeDesiredSlotSnapshot
from app.schemas.printer_usage import PrinterUsageItem

USAGE_ROUTE_KIND = "usage_route"
_PROOF_FORMAT = re.compile(r"([0-9a-f]{64})\.([A-Za-z0-9_-]{43})\Z")


def identity_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _scope(connector: PhysicalPrinterConnector, source_instance_id: str) -> dict:
    return {
        "version": 1,
        "user_id": connector.user_id,
        "connector_id": connector.id,
        "connector_created_at": identity_timestamp(connector.created_at),
        "source_instance_id": source_instance_id,
        "provider": connector.provider,
        "transport": connector.transport,
        "physical_printer_id": connector.physical_printer_id,
        "material_system_id": connector.material_system_id,
    }


async def issue_usage_route_proofs(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    system: MaterialSystem,
    slots: list[MaterialSlot],
    snapshots: list[PrinterBridgeDesiredSlotSnapshot],
) -> None:
    """Issue at most one receipt per route while the caller holds the connector.

    Read the desired graph in one SQL statement before calling. The receipt
    remains valid after an assignment changes, but never authenticates a caller.
    """
    routes: dict[str, tuple[dict, PrinterBridgeDesiredSlotSnapshot]] = {}
    slots_by_id = {slot.id: slot for slot in slots}
    for snapshot in snapshots:
        slot = slots_by_id[snapshot.material_slot_id]
        assignment = slot.assignment
        if (
            not slot.active
            or slot.user_id != connector.user_id
            or assignment is None
            or not assignment.active
            or assignment.user_id != connector.user_id
            or assignment.spool is None
            or assignment.spool.user_id != connector.user_id
            or snapshot.spool is None
        ):
            continue
        route = {
            **_scope(connector, source_instance_id),
            "material_slot_id": slot.id,
            "material_slot_created_at": identity_timestamp(slot.created_at),
            "material_system_created_at": identity_timestamp(system.created_at),
            "slot_index": slot.provider_index,
            "assignment_revision": slot.assignment_revision,
            "spool_id": assignment.spool.id,
            "spool_created_at": identity_timestamp(assignment.spool.created_at),
            "preset_id": assignment.preset_id,
            "preset_created_at": (
                identity_timestamp(assignment.preset.created_at)
                if assignment.preset is not None
                else None
            ),
            "filament_id": assignment.spool.filament_id,
            "density_g_cm3": snapshot.spool.density_g_cm3,
            "diameter_mm": snapshot.spool.diameter_mm,
        }
        receipt_id = hashlib.sha256(
            json.dumps(route, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        # Legacy observation projections can refresh source_ts without changing
        # the desired revision. Capture provenance once without rotating proof.
        route.update(
            assignment_source=assignment.source,
            assignment_source_ts=identity_timestamp(assignment.source_ts),
        )
        routes[receipt_id] = (route, snapshot)
    if not routes:
        return
    existing = {
        receipt.receipt_id: receipt
        for receipt in await db.scalars(
            select(PrinterBridgeReceipt).where(
                PrinterBridgeReceipt.connector_id == connector.id,
                PrinterBridgeReceipt.source_instance_id == source_instance_id,
                PrinterBridgeReceipt.receipt_kind == USAGE_ROUTE_KIND,
                PrinterBridgeReceipt.receipt_id.in_(routes),
            )
        )
    }
    for receipt_id, (route, snapshot) in routes.items():
        receipt = existing.get(receipt_id)
        if receipt is None:
            secret = secrets.token_urlsafe(32)
            receipt = PrinterBridgeReceipt(
                connector_id=connector.id,
                source_instance_id=source_instance_id,
                receipt_kind=USAGE_ROUTE_KIND,
                receipt_id=receipt_id,
                payload_hash=hashlib.sha256(secret.encode("ascii")).hexdigest(),
                response_payload={"route": route, "proof_secret": secret},
            )
            db.add(receipt)
        snapshot.usage_route_proof = f"{receipt_id}.{receipt.response_payload['proof_secret']}"
    await db.flush()


async def resolve_usage_routes(
    db: AsyncSession,
    *,
    connector: PhysicalPrinterConnector,
    source_instance_id: str,
    items: list[PrinterUsageItem],
) -> dict[int, dict]:
    """Verify supplied proofs without falling back to current assignment."""
    proofs: dict[int, tuple[str, str]] = {}
    for item in items:
        if item.usage_route_proof is None:
            continue
        match = _PROOF_FORMAT.fullmatch(item.usage_route_proof)
        if match is None:
            raise_error(409, ERR_MATERIAL_ASSIGNMENT_CONFLICT)
        proofs[item.slot_index] = match.groups()
    if not proofs:
        return {}
    receipts = {
        receipt.receipt_id: receipt
        for receipt in await db.scalars(
            select(PrinterBridgeReceipt).where(
                PrinterBridgeReceipt.connector_id == connector.id,
                PrinterBridgeReceipt.source_instance_id == source_instance_id,
                PrinterBridgeReceipt.receipt_kind == USAGE_ROUTE_KIND,
                PrinterBridgeReceipt.receipt_id.in_([proof[0] for proof in proofs.values()]),
            )
        )
    }
    scope = _scope(connector, source_instance_id)
    system_created_at = await db.scalar(
        select(MaterialSystem.created_at).where(
            MaterialSystem.id == connector.material_system_id,
            MaterialSystem.user_id == connector.user_id,
            MaterialSystem.physical_printer_id == connector.physical_printer_id,
        )
    )
    scope["material_system_created_at"] = (
        identity_timestamp(system_created_at) if system_created_at is not None else None
    )
    routes = {}
    for item in items:
        if item.slot_index not in proofs:
            continue
        receipt_id, secret = proofs[item.slot_index]
        receipt = receipts.get(receipt_id)
        route = (receipt.response_payload or {}).get("route", {}) if receipt else {}
        if (
            receipt is not None
            and connector.merged_material_system_id is not None
            and route.get("material_system_id") == connector.merged_material_system_id
        ):
            # Issued for a slot of the card this connection was merged away
            # from. That slot is gone; the caller charges nothing through it.
            continue
        if (
            receipt is None
            or not hmac.compare_digest(
                receipt.payload_hash, hashlib.sha256(secret.encode("ascii")).hexdigest()
            )
            or any(route.get(key) != value for key, value in scope.items())
            or route.get("slot_index") != item.slot_index
            or route.get("spool_id") != item.spool_id
        ):
            raise_error(409, ERR_MATERIAL_ASSIGNMENT_CONFLICT)
        routes[item.slot_index] = route
    return routes


USAGE_AUTHORITY_STALE_AFTER = timedelta(minutes=6)
# Helpers that count Klipper's own extruder figure. Moonraker's Spoolman link
# reports the same figure when it points at FilamentHub, so only one of the two
# may deduct a print.
KLIPPER_HELPER_PROVIDERS = frozenset({"happy_hare", "legacy", "moonraker"})
# While Moonraker's own link keeps in touch it is the one that deducts. It
# renews its contact every few minutes for as long as it is configured, so a
# helper takes over this long after the link was removed, not between prints.
NATIVE_LINK_DEDUCTS_FOR = timedelta(hours=1)


async def _moonraker_link_deducts(db: AsyncSession, connector: PhysicalPrinterConnector) -> bool:
    """Whether Moonraker's own Spoolman link is the one deducting for this printer."""
    if connector.provider not in KLIPPER_HELPER_PROVIDERS or connector.transport not in {
        "orca_plugin_lan",
        "edge_agent",
    }:
        return False
    seen = await db.scalar(
        select(UserPrinterDevice.native_last_seen_at).where(
            UserPrinterDevice.id == connector.physical_printer_id
        )
    )
    if seen is None:
        return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - seen < NATIVE_LINK_DEDUCTS_FOR


async def hold_usage_authority(db: AsyncSession, connector: PhysicalPrinterConnector) -> bool:
    """Whether this connector is the one whose usage reports are deducted.

    The first connector that can report consumption claims its system. Another
    takes over only when the holder is inactive or has been silent for a while,
    so two helpers watching one printer never deduct the same print twice.
    A Klipper helper never holds it while Moonraker's own Spoolman link is in
    touch with FilamentHub: that link deducts the same print itself.
    """
    if await _moonraker_link_deducts(db, connector):
        if connector.usage_authority:
            connector.usage_authority = False
            await db.flush()
        return False
    if connector.usage_authority:
        return True
    if connector.material_system_id is None:
        return False
    holder = await db.scalar(
        select(PhysicalPrinterConnector)
        .where(
            PhysicalPrinterConnector.material_system_id == connector.material_system_id,
            PhysicalPrinterConnector.usage_authority.is_(True),
            PhysicalPrinterConnector.id != connector.id,
        )
        .with_for_update()
    )
    if holder is not None:
        seen = holder.last_seen_at
        if seen is not None and seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        if (
            holder.active
            and seen is not None
            and datetime.now(timezone.utc) - seen < USAGE_AUTHORITY_STALE_AFTER
        ):
            return False
        holder.usage_authority = False
        await db.flush()
    connector.usage_authority = True
    await db.flush()
    return True

