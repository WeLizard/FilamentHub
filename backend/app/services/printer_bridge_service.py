"""Pairing and narrow authorization for local printer bridge adapters."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ERR_MATERIAL_SYSTEM_NOT_FOUND,
    ERR_PRINTER_BRIDGE_BATCH_CONFLICT,
    ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER,
    ERR_PRINTER_BRIDGE_CAPABILITY_REQUIRED,
    ERR_PRINTER_BRIDGE_NOT_CONFIGURED,
    ERR_PRINTER_BRIDGE_PAIRING_INVALID,
    ERR_PRINTER_BRIDGE_UNAUTHORIZED,
    ERR_PRINTER_BRIDGE_WRONG_PROVIDER,
    raise_error,
)
from app.core.printer_capabilities import has_capability, normalize_capabilities
from app.models.material_system import MaterialSystem, PhysicalPrinterConnector
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.user_printer_device import UserPrinterDevice
from app.schemas.printer_bridge import (
    PrinterBridgeHeartbeatRequest,
    PrinterBridgeHeartbeatResponse,
    PrinterBridgePairingCodeResponse,
    PrinterBridgePairRequest,
    PrinterBridgePairResponse,
    PrinterBridgeSetupAttemptRequest,
    PrinterBridgeSetupReport,
    PrinterBridgeStatusResponse,
    PrinterBridgeTransport,
    PrinterBridgeUsageBatchRequest,
    PrinterBridgeUsageBatchResponse,
)
from app.schemas.printer_usage import PrinterUsageEvent, PrinterUsageEventResult
from app.services.material_contract_service import require_physical_printer
from app.services.orca_import_guard import hold_account_import_lock
from app.services.printer_bridge_usage_service import (
    charge_bridge_usage,
    keep_usage_waiting,
)
from app.services.printer_capability_service import refresh_material_system_capabilities
from app.services.printer_confirmation_service import confirm_printer_if_needed
from app.services.printer_identity_service import discovery_key
from app.services.printer_usage_route_service import (
    lock_printer_usage,
    resolve_usage_routes,
    usage_role,
)
from app.services.printer_usage_service import (
    USAGE_RECEIPT_KIND,
    replay_edge_usage_receipt,
    replay_suppressed_edge_usage_event,
    usage_payload_data,
    usage_payload_hash,
)
from app.services.workshop_scope import visible_printer_clause

PAIRING_TTL = timedelta(minutes=10)
BAMBU_PROVIDER = "bambu"
BAMBU_TRANSPORT: PrinterBridgeTransport = "orca_plugin_lan"
EDGE_TRANSPORT: PrinterBridgeTransport = "edge_agent"
SUPPORTED_TRANSPORTS = {BAMBU_TRANSPORT, EDGE_TRANSPORT}
# Providers whose OrcaSlicer plugin path is paired with a code from the printer
# card. A Klipper printer needs no code: the plugin already reaches it through
# a connection bound to the card, and asks for its usage bridge with that.
ORCA_BRIDGE_PROVIDERS = frozenset(
    {BAMBU_PROVIDER, "flashforge", "creality", "prusalink", "sdcp", "elegoo_mqtt", "anycubic"}
)
BATCH_RECEIPT_KIND = "usage_batch"
# One row per pairing code and workstation: the last reason that setup failed.
# Receipts keep it without a migration; audit_events allows only fixed actions.
SETUP_ATTEMPT_KIND = "setup_attempt"
# A smaller difference is the time a report spends on its way.
CLOCK_IS_RIGHT_WITHIN = timedelta(seconds=30)


@dataclass(frozen=True)
class PrinterBridgeContext:
    credential: PrinterBridgeCredential
    connector: PhysicalPrinterConnector


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _payload_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _normalize_pairing_code(value: str) -> str:
    compact = "".join(character for character in value.upper() if character.isalnum())
    return compact[2:] if compact.startswith("FH") else compact


def _new_pairing_code() -> str:
    compact = secrets.token_hex(5).upper()
    return f"FH-{compact[:5]}-{compact[5:]}"


def _new_bridge_token() -> str:
    return f"fhpb_{secrets.token_urlsafe(32)}"


def _issue_bridge_token(
    credential: PrinterBridgeCredential, source_instance_id: str, plugin_version: str
) -> str:
    """Replace whatever the credential held with a fresh token for this installation."""
    token = _new_bridge_token()
    now = _now()
    replacing_active_token = credential.token_hash is not None and credential.revoked_at is None
    credential.token_hash = _digest(token)
    credential.pairing_code_hash = None
    credential.pairing_expires_at = None
    credential.paired_at = now
    credential.revoked_at = None
    credential.source_instance_id = source_instance_id
    credential.plugin_version = plugin_version
    credential.credential_generation = int(credential.credential_generation or 0) + 1
    credential.rotated_at = now if replacing_active_token else credential.rotated_at
    return token


def _safe_capabilities(
    values: list[str],
    *,
    provider: str | None = None,
    transport: str | None = None,
) -> list[str]:
    return normalize_capabilities(values, provider=provider, transport=transport)


async def _require_bridge_system(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    transport: PrinterBridgeTransport,
) -> MaterialSystem:
    await require_physical_printer(db, user_id, physical_printer_id)
    system = await db.scalar(
        select(MaterialSystem).where(
            MaterialSystem.id == material_system_id,
            MaterialSystem.user_id == user_id,
            MaterialSystem.physical_printer_id == physical_printer_id,
        )
    )
    if system is None:
        raise_error(404, ERR_MATERIAL_SYSTEM_NOT_FOUND)
    if transport == BAMBU_TRANSPORT and system.provider not in ORCA_BRIDGE_PROVIDERS:
        raise_error(409, ERR_PRINTER_BRIDGE_WRONG_PROVIDER)
    return system


async def _find_bridge_connector(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    provider: str,
    transport: PrinterBridgeTransport,
) -> PhysicalPrinterConnector | None:
    # A newer retired helper must not shadow a working one in setup or status.
    return await db.scalar(
        select(PhysicalPrinterConnector)
        .where(
            PhysicalPrinterConnector.user_id == user_id,
            PhysicalPrinterConnector.physical_printer_id == physical_printer_id,
            PhysicalPrinterConnector.material_system_id == material_system_id,
            PhysicalPrinterConnector.provider == provider,
            PhysicalPrinterConnector.transport == transport,
        )
        .order_by(PhysicalPrinterConnector.active.desc(), PhysicalPrinterConnector.id.desc())
        .limit(1)
    )


async def _bridge_card_owner(
    db: AsyncSession, user_id: int, physical_printer_id: int, transport: PrinterBridgeTransport,
) -> int:
    """Whose card this connection joins: one's own, or a workshop member's.

    A member may connect their own OrcaSlicer to the workshop's printer as one
    more connection of the owner's card (owner decision 2026-12-10). It works
    as the owner's, like every connection of the card, and pairing it never
    replaces the connections the card already has. FH Edge and the printer's
    own keys stay with the owner.
    """
    owner_id = await db.scalar(
        select(UserPrinterDevice.user_id).where(
            UserPrinterDevice.id == physical_printer_id,
            await visible_printer_clause(db, user_id),
        )
    )
    if owner_id is None or owner_id != user_id and transport != BAMBU_TRANSPORT:
        return user_id
    return int(owner_id)


def _bridge_provider(system: MaterialSystem, transport: PrinterBridgeTransport) -> str:
    # A manually described direct feed can be explicitly connected to Moonraker.
    # The first accepted observation adopts this existing system, not a new one.
    if transport == EDGE_TRANSPORT and system.provider == "manual" and system.kind == "direct_feed":
        return "legacy"
    return system.provider


async def issue_printer_bridge_pairing_code(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    transport: PrinterBridgeTransport = BAMBU_TRANSPORT,
) -> PrinterBridgePairingCodeResponse:
    user_id = await _bridge_card_owner(db, user_id, physical_printer_id, transport)
    await hold_account_import_lock(db, user_id)
    system = await _require_bridge_system(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        transport=transport,
    )
    connector = await _find_bridge_connector(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        provider=_bridge_provider(system, transport),
        transport=transport,
    )
    if connector is None:
        connector = PhysicalPrinterConnector(
            user_id=user_id,
            physical_printer_id=physical_printer_id,
            material_system_id=material_system_id,
            provider=_bridge_provider(system, transport),
            transport=transport,
            capabilities=_safe_capabilities(system.capabilities),
            active=True,
        )
        db.add(connector)
        await db.flush()

    credential = await db.scalar(
        select(PrinterBridgeCredential).where(PrinterBridgeCredential.connector_id == connector.id)
    )
    if credential is None:
        credential = PrinterBridgeCredential(connector_id=connector.id)
        db.add(credential)

    code = _new_pairing_code()
    expires_at = _now() + PAIRING_TTL
    credential.pairing_code_hash = _digest(_normalize_pairing_code(code))
    credential.pairing_expires_at = expires_at
    # Issuing a replacement code must not disconnect an already running bridge.
    await refresh_material_system_capabilities(db, material_system_id)
    await db.commit()
    return PrinterBridgePairingCodeResponse(pairing_code=code, expires_at=expires_at)


async def get_printer_bridge_status(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    transport: PrinterBridgeTransport = BAMBU_TRANSPORT,
) -> PrinterBridgeStatusResponse:
    user_id = await _bridge_card_owner(db, user_id, physical_printer_id, transport)
    system = await _require_bridge_system(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        transport=transport,
    )
    connector = await _find_bridge_connector(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        provider=_bridge_provider(system, transport),
        transport=transport,
    )
    if connector is None:
        return PrinterBridgeStatusResponse(
            configured=False,
            paired=False,
            pairing_expires_at=None,
            last_seen_at=None,
            last_observation_at=None,
            last_snapshot_sequence=None,
            last_snapshot_source_instance_id=None,
            source_instance_id=None,
            provider=_bridge_provider(system, transport),
            transport=transport,
            capabilities=[],
        )
    credential = await db.scalar(
        select(PrinterBridgeCredential).where(PrinterBridgeCredential.connector_id == connector.id)
    )
    paired = (
        credential is not None
        and credential.token_hash is not None
        and credential.revoked_at is None
    )
    return PrinterBridgeStatusResponse(
        configured=credential is not None,
        paired=paired,
        last_setup_report=None if paired else await _last_setup_report(db, connector.id),
        pairing_expires_at=credential.pairing_expires_at if credential else None,
        last_seen_at=connector.last_seen_at,
        last_observation_at=connector.last_observation_at,
        last_snapshot_sequence=connector.last_snapshot_sequence,
        last_snapshot_source_instance_id=connector.last_snapshot_source_instance_id,
        source_instance_id=connector.source_instance_id,
        node_instance_id=connector.node_instance_id,
        provider=connector.provider,
        transport=transport,
        capabilities=list(connector.capabilities),
    )


async def _last_setup_report(db: AsyncSession, connector_id: int) -> PrinterBridgeSetupReport | None:
    receipt = await db.scalar(
        select(PrinterBridgeReceipt)
        .where(
            PrinterBridgeReceipt.connector_id == connector_id,
            PrinterBridgeReceipt.receipt_kind == SETUP_ATTEMPT_KIND,
        )
        .order_by(PrinterBridgeReceipt.created_at.desc(), PrinterBridgeReceipt.id.desc())
        .limit(1)
    )
    report = receipt.response_payload if receipt is not None else None
    if receipt is None or not isinstance(report, dict):
        return None
    return PrinterBridgeSetupReport(
        stage=str(report.get("stage") or "unknown"),
        code=str(report.get("code") or "unknown"),
        reported_at=receipt.created_at,
    )


async def record_printer_bridge_setup_attempt(
    db: AsyncSession, payload: PrinterBridgeSetupAttemptRequest
) -> None:
    """Keep the last reason a setup with this pairing code did not pair.

    An expired code is still accepted here: running out of time is one of the
    reasons worth knowing. Unknown codes are dropped without an answer, so the
    call cannot be used to probe which codes exist.
    """
    code_digest = _digest(_normalize_pairing_code(payload.pairing_code))
    credential = await db.scalar(
        select(PrinterBridgeCredential).where(PrinterBridgeCredential.pairing_code_hash == code_digest)
    )
    if credential is None:
        return
    connector = await db.get(PhysicalPrinterConnector, credential.connector_id)
    if (
        connector is None
        or connector.provider != payload.provider
        or connector.transport != payload.transport
    ):
        return
    receipt = await db.scalar(
        select(PrinterBridgeReceipt)
        .where(
            PrinterBridgeReceipt.connector_id == connector.id,
            PrinterBridgeReceipt.source_instance_id == payload.source_instance_id,
            PrinterBridgeReceipt.receipt_kind == SETUP_ATTEMPT_KIND,
            PrinterBridgeReceipt.receipt_id == code_digest,
        )
        .with_for_update()
    )
    previous = receipt.response_payload if receipt is not None else None
    if (
        payload.stage == "dialog"
        and isinstance(previous, dict)
        and previous.get("stage") != "dialog"
    ):
        # Closing the window after a failed check: the failure is the reason.
        return
    report = {
        "stage": payload.stage,
        "code": payload.code,
        "plugin_version": payload.plugin_version,
        "platform": payload.platform,
    }
    if receipt is None:
        receipt = PrinterBridgeReceipt(
            connector_id=connector.id,
            source_instance_id=payload.source_instance_id,
            receipt_kind=SETUP_ATTEMPT_KIND,
            receipt_id=code_digest,
        )
        db.add(receipt)
    receipt.payload_hash = _payload_digest(report)
    receipt.response_payload = report
    receipt.created_at = _now()
    await db.commit()


async def _connector_for_source(
    db: AsyncSession,
    credential: PrinterBridgeCredential,
    connector: PhysicalPrinterConnector,
    payload: PrinterBridgePairRequest,
) -> tuple[PrinterBridgeCredential, PhysicalPrinterConnector]:
    """Give each workstation or Edge its own connector, so pairing one never evicts another."""
    source_matches = PhysicalPrinterConnector.source_instance_id == payload.source_instance_id
    identity = source_matches
    if payload.node_instance_id is not None:
        identity = or_(source_matches, PhysicalPrinterConnector.node_instance_id == payload.node_instance_id)
    if connector.source_instance_id == payload.source_instance_id:
        return credential, connector
    sibling = await db.scalar(
        select(PhysicalPrinterConnector)
        .where(
            PhysicalPrinterConnector.physical_printer_id == connector.physical_printer_id,
            PhysicalPrinterConnector.provider == connector.provider,
            PhysicalPrinterConnector.transport == connector.transport,
            identity,
        )
        .order_by(source_matches.desc().nulls_last(), PhysicalPrinterConnector.id.desc())
        .limit(1)
    )
    if sibling is not None and sibling.material_system_id != connector.material_system_id:
        raise_error(409, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    if sibling is connector or (sibling is None and connector.source_instance_id is None):
        return credential, connector
    if sibling is None:
        sibling = PhysicalPrinterConnector(
            user_id=connector.user_id,
            physical_printer_id=connector.physical_printer_id,
            material_system_id=connector.material_system_id,
            provider=connector.provider,
            transport=connector.transport,
            source_instance_id=payload.source_instance_id,
            capabilities=list(connector.capabilities),
            active=True,
        )
        db.add(sibling)
        await db.flush()
    sibling_credential = await db.scalar(
        select(PrinterBridgeCredential)
        .where(PrinterBridgeCredential.connector_id == sibling.id)
        .with_for_update()
    )
    if sibling_credential is None:
        sibling_credential = PrinterBridgeCredential(connector_id=sibling.id)
        db.add(sibling_credential)
    elif sibling_credential.revoked_at is not None and credential.pairing_expires_at is not None:
        issued_at = _as_utc(credential.pairing_expires_at) - PAIRING_TTL
        if _as_utc(sibling_credential.revoked_at) >= issued_at:
            raise_error(401, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    # The code was spent on this pairing; the other workstation keeps its token.
    credential.pairing_code_hash = None
    credential.pairing_expires_at = None
    if connector.source_instance_id is None and credential.token_hash is None:
        # This setup placeholder never became a connection of its own.
        connector.active = False
    return sibling_credential, sibling


async def pair_printer_bridge(
    db: AsyncSession, payload: PrinterBridgePairRequest
) -> PrinterBridgePairResponse:
    normalized_code = _normalize_pairing_code(payload.pairing_code)
    code_hash = _digest(normalized_code)
    owner_id = await db.scalar(
        select(PhysicalPrinterConnector.user_id)
        .join(PrinterBridgeCredential, PrinterBridgeCredential.connector_id == PhysicalPrinterConnector.id)
        .where(PrinterBridgeCredential.pairing_code_hash == code_hash)
    )
    if owner_id is None:
        raise_error(401, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    # One pairing may need the code on one workstation and the credential on
    # another. Resolve both under the same lock used when issuing a new code.
    await hold_account_import_lock(db, owner_id)
    credential = await db.scalar(
        select(PrinterBridgeCredential)
        .where(PrinterBridgeCredential.pairing_code_hash == code_hash)
        .with_for_update()
    )
    if (
        credential is None
        or credential.pairing_expires_at is None
        or _as_utc(credential.pairing_expires_at) < _now()
    ):
        raise_error(401, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    connector = await db.get(PhysicalPrinterConnector, credential.connector_id)
    if (
        connector is None
        or connector.provider != payload.provider
        or connector.transport != payload.transport
        or connector.material_system_id is None
    ):
        raise_error(401, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    credential, connector = await _connector_for_source(db, credential, connector, payload)
    if payload.previous_physical_printer_id is not None and (
        connector.physical_printer_id != payload.previous_physical_printer_id
        or connector.material_system_id != payload.previous_material_system_id
    ):
        # A local Edge with durable retry data may rotate credentials for the
        # same binding, but it must explicitly reset before moving elsewhere.
        raise_error(409, ERR_PRINTER_BRIDGE_PAIRING_INVALID)
    token = _issue_bridge_token(credential, payload.source_instance_id, payload.plugin_version)
    connector.source_instance_id = payload.source_instance_id
    connector.node_instance_id = payload.node_instance_id
    connector.capabilities = _safe_capabilities(
        payload.capabilities,
        provider=connector.provider,
        transport=connector.transport,
    )
    if "read" not in connector.capabilities:
        connector.topology_authority = False
    connector.active = True
    await refresh_material_system_capabilities(db, connector.material_system_id)
    await db.commit()
    return PrinterBridgePairResponse(
        bridge_token=token,
        physical_printer_id=connector.physical_printer_id,
        material_system_id=connector.material_system_id,
        printer_discovery_key=await discovery_key(db, connector.user_id),
    )


async def issue_moonraker_usage_bridge(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    source_instance_id: str,
    plugin_version: str,
    capabilities: list[str],
) -> tuple[str, PhysicalPrinterConnector]:
    """Give one OrcaSlicer installation the credential to report a Klipper printer's usage.

    The installation must already hold a connection bound to this printer card.
    Each installation gets its own connector, so two of them watching one
    printer are told apart and only one of them is deducted.
    """
    # The installation's own connection names the card; a workshop member's
    # card gets the connector as the owner's, like every connection of it.
    requester_id = user_id
    user_id = await _bridge_card_owner(db, requester_id, physical_printer_id, BAMBU_TRANSPORT)
    # Discovery and concurrent first-time grants must agree on one bound source.
    for account_id in sorted({requester_id, user_id}):
        await hold_account_import_lock(db, account_id)
    await require_physical_printer(db, user_id, physical_printer_id)
    bound = await db.scalar(
        select(PrinterConnectionBinding.id)
        .where(
            PrinterConnectionBinding.user_id == requester_id,
            PrinterConnectionBinding.physical_printer_id == physical_printer_id,
            PrinterConnectionBinding.source_instance_id == source_instance_id,
            PrinterConnectionBinding.status == "bound",
            PrinterConnectionBinding.connection_ref.is_not(None),
            # A Bambu or Flashforge connection is not a way to Klipper.
            or_(
                PrinterConnectionBinding.provider.is_(None),
                PrinterConnectionBinding.provider.not_in(ORCA_BRIDGE_PROVIDERS),
            ),
        )
        .limit(1)
    )
    if bound is None:
        raise_error(404, ERR_MATERIAL_SYSTEM_NOT_FOUND)
    system = await db.scalar(
        select(MaterialSystem).where(
            MaterialSystem.id == material_system_id,
            MaterialSystem.user_id == user_id,
            MaterialSystem.physical_printer_id == physical_printer_id,
            MaterialSystem.active.is_(True),
        )
    )
    if system is None:
        raise_error(404, ERR_MATERIAL_SYSTEM_NOT_FOUND)
    if system.provider == "happy_hare":
        provider = "happy_hare"
    elif system.provider == "legacy" or (
        system.provider == "manual" and system.kind == "direct_feed"
    ):
        provider = "legacy"
    else:
        raise_error(409, ERR_PRINTER_BRIDGE_WRONG_PROVIDER)

    connector_id = await db.scalar(
        select(PhysicalPrinterConnector.id)
        .where(
            PhysicalPrinterConnector.user_id == user_id,
            PhysicalPrinterConnector.physical_printer_id == physical_printer_id,
            PhysicalPrinterConnector.provider == provider,
            PhysicalPrinterConnector.transport == BAMBU_TRANSPORT,
            PhysicalPrinterConnector.source_instance_id == source_instance_id,
        )
    )
    credential = None
    if connector_id is None:
        connector = PhysicalPrinterConnector(
            user_id=user_id,
            physical_printer_id=physical_printer_id,
            provider=provider,
            transport=BAMBU_TRANSPORT,
            source_instance_id=source_instance_id,
        )
        db.add(connector)
    else:
        # Revoke, recovery and explicit reconnect all lock in this order.
        credential = await db.scalar(
            select(PrinterBridgeCredential)
            .where(PrinterBridgeCredential.connector_id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        connector = await db.scalar(
            select(PhysicalPrinterConnector)
            .where(PhysicalPrinterConnector.id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            connector is None or not connector.active
            or (credential is not None and credential.revoked_at is not None)
        ):
            # Both old and current plugins request this grant automatically.
            raise_error(403, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    connector.material_system_id = system.id
    connector.capabilities = _safe_capabilities(
        capabilities, provider=provider, transport=BAMBU_TRANSPORT
    )
    connector.active = True
    await db.flush()

    if credential is None:
        credential = PrinterBridgeCredential(connector_id=connector.id)
        db.add(credential)
    token = _issue_bridge_token(credential, source_instance_id, plugin_version)
    await refresh_material_system_capabilities(db, system.id)
    await db.commit()
    return token, connector


async def reconnect_klipper_connector_for_user(
    db: AsyncSession, *, user_id: int, physical_printer_id: int, connector_id: int
) -> None:
    """Allow the selected Orca installation to request its Klipper token again."""
    target = (
        PhysicalPrinterConnector.id == connector_id,
        PhysicalPrinterConnector.user_id == user_id,
        PhysicalPrinterConnector.physical_printer_id == physical_printer_id,
        PhysicalPrinterConnector.transport == BAMBU_TRANSPORT,
        PhysicalPrinterConnector.provider.in_(("legacy", "happy_hare")),
        PhysicalPrinterConnector.source_instance_id.is_not(None),
    )
    credential = await db.scalar(
        select(PrinterBridgeCredential)
        .join(PhysicalPrinterConnector, PrinterBridgeCredential.connector_id == PhysicalPrinterConnector.id)
        .where(*target)
        .with_for_update(of=PrinterBridgeCredential)
        .execution_options(populate_existing=True)
    )
    if credential is None:
        raise_error(404, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    connector = await db.scalar(
        select(PhysicalPrinterConnector).where(*target)
        .with_for_update().execution_options(populate_existing=True)
    )
    if connector is None or (not connector.active and credential.revoked_at is None):
        raise_error(404, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    credential.revoked_at = None
    connector.active = True
    await db.commit()


async def require_printer_bridge_token(
    db: AsyncSession, token: str | None, *, write: Literal["snapshot", "heartbeat", "usage_batch"] | None = None,
) -> PrinterBridgeContext:
    if token is None or not token.startswith("fhpb_"):
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    token_hash = _digest(token)
    query = select(PrinterBridgeCredential).where(
        PrinterBridgeCredential.token_hash == token_hash,
        PrinterBridgeCredential.revoked_at.is_(None),
    )
    if write == "snapshot":
        owner_id = await db.scalar(
            select(PhysicalPrinterConnector.user_id)
            .join(PrinterBridgeCredential, PrinterBridgeCredential.connector_id == PhysicalPrinterConnector.id)
            .where(PrinterBridgeCredential.token_hash == token_hash)
        )
        if owner_id is None:
            raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
        # Snapshot ingestion and pairing both need this lock before credentials.
        await hold_account_import_lock(db, owner_id)
    if write is not None:
        # Multiple reports may read the credential. Rotation or revoke must
        # wait for all accepted reports to commit before replacing it.
        query = query.with_for_update(read=True).execution_options(populate_existing=True)
    credential = await db.scalar(query)
    if credential is None:
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    connector = await db.get(PhysicalPrinterConnector, credential.connector_id, populate_existing=write is not None)
    if (
        connector is None
        or not connector.active
        or connector.transport not in SUPPORTED_TRANSPORTS
        or connector.material_system_id is None
    ):
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    return PrinterBridgeContext(credential=credential, connector=connector)


async def _next_batch_sequence(
    db: AsyncSession, connector_id: int, source_instance_id: str
) -> int:
    last_sequence = await db.scalar(
        select(func.max(PrinterBridgeReceipt.sequence)).where(
            PrinterBridgeReceipt.connector_id == connector_id,
            PrinterBridgeReceipt.source_instance_id == source_instance_id,
            PrinterBridgeReceipt.receipt_kind == BATCH_RECEIPT_KIND,
        )
    )
    return int(last_sequence or 0) + 1


async def _legacy_edge_suppressed_events(
    db: AsyncSession, connector_id: int, payload: PrinterBridgeUsageBatchRequest
) -> dict[str, dict]:
    """Look up suppressed legacy events only when they are sent under new batch numbers."""
    if payload.transport != EDGE_TRANSPORT:
        return {}
    prefix = f"{payload.source_instance_id}:"
    old_sequences = set()
    for event in payload.events:
        if not event.event_id.startswith(prefix):
            continue
        number, separator, position = event.event_id[len(prefix):].partition(":")
        if separator and number.isascii() and number.isdecimal() and position.isdecimal():
            origin = int(number)
            if 0 < origin < payload.sequence:
                old_sequences.add(origin)
    if not old_sequences:
        return {}

    receipts = await db.scalars(
        select(PrinterBridgeReceipt.response_payload).where(
            PrinterBridgeReceipt.connector_id == connector_id,
            PrinterBridgeReceipt.source_instance_id == payload.source_instance_id,
            PrinterBridgeReceipt.receipt_kind == BATCH_RECEIPT_KIND,
            PrinterBridgeReceipt.sequence.in_(old_sequences),
        )
    )
    return {
        event["event_id"]: event
        for receipt in receipts
        for event in (receipt or {}).get("not_applied_events", [])
    }


def _new_suppressed_usage_receipt(
    connector_id: int, source_instance_id: str, event: PrinterUsageEvent
) -> PrinterBridgeReceipt:
    return PrinterBridgeReceipt(
        connector_id=connector_id,
        source_instance_id=source_instance_id,
        receipt_kind=USAGE_RECEIPT_KIND,
        receipt_id=event.event_id,
        payload_hash=usage_payload_hash(event),
        consumed_weight_g=0.0,
        response_payload={"not_applied_event": usage_payload_data(event)},
    )


def _clock_offset(sent_at: datetime | None, received_at: datetime) -> timedelta:
    """What to add to a helper's times; the way here takes seconds, not a wrong clock."""
    if sent_at is None:
        return timedelta()
    offset = received_at - (
        sent_at if sent_at.tzinfo is not None else sent_at.replace(tzinfo=timezone.utc)
    )
    return offset if abs(offset) > CLOCK_IS_RIGHT_WITHIN else timedelta()


async def record_printer_bridge_usage_batch(
    db: AsyncSession,
    context: PrinterBridgeContext,
    payload: PrinterBridgeUsageBatchRequest,
) -> PrinterBridgeUsageBatchResponse:
    """Atomically apply one ordered Edge batch and return its durable ACK."""
    received_at = _now()
    await lock_printer_usage(db, context.connector.physical_printer_id)
    connector = await db.scalar(
        select(PhysicalPrinterConnector)
        .where(PhysicalPrinterConnector.id == context.connector.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        connector is None
        or not connector.active
        or connector.source_instance_id != payload.source_instance_id
    ):
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    validate_snapshot_context(
        PrinterBridgeContext(context.credential, connector),
        material_system_id=payload.material_system_id,
        source_instance_id=payload.source_instance_id,
        provider=payload.provider,
        transport=payload.transport,
    )
    require_printer_bridge_capability(connector, "consumption")

    receipt_id = str(payload.sequence)
    payload_data = payload.model_dump(mode="json", exclude={"sent_at"})
    payload_data["events"] = [usage_payload_data(event) for event in payload.events]
    payload_hash = _payload_digest(payload_data)
    existing = await db.scalar(
        select(PrinterBridgeReceipt).where(
            PrinterBridgeReceipt.connector_id == connector.id,
            PrinterBridgeReceipt.source_instance_id == payload.source_instance_id,
            PrinterBridgeReceipt.receipt_kind == BATCH_RECEIPT_KIND,
            PrinterBridgeReceipt.receipt_id == receipt_id,
        )
    )
    if existing is not None:
        if existing.payload_hash != payload_hash or existing.response_payload is None:
            # A helper whose books were lost or started again numbers its
            # batches from an old point. Tell it where this connection stands,
            # or it would offer the same number for ever.
            raise_error(
                409,
                ERR_PRINTER_BRIDGE_BATCH_CONFLICT,
                {
                    "expected_sequence": await _next_batch_sequence(
                        db, connector.id, payload.source_instance_id
                    )
                },
            )
        response = PrinterBridgeUsageBatchResponse.model_validate(existing.response_payload)
        connector.last_seen_at = _now()
        await db.commit()
        return response.model_copy(update={"deduplicated": True})

    expected_sequence = await _next_batch_sequence(
        db, connector.id, payload.source_instance_id
    )
    if payload.sequence != expected_sequence:
        raise_error(
            409,
            ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER,
            {"expected_sequence": expected_sequence},
        )

    event_results: list[PrinterUsageEventResult] = []
    # A second helper watching the same printer is acknowledged, so its queue
    # drains, but its reports are not deducted: the authority already counts them.
    # One that says where in the print each amount was used has them kept, for
    # the parts the authority turns out not to have reported.
    connector.usage_positioned = payload.sent_at is not None
    # Charging reads the printer with its connectors anew.
    await db.flush()
    role = await usage_role(db, connector)
    applies = role == "counts"
    kept_event_ids: set[str] = set()
    refusing: str | None = None
    clock_offset = _clock_offset(payload.sent_at, received_at)
    try:
        suppressed = await _legacy_edge_suppressed_events(db, connector.id, payload)
        usage_receipts = {}
        replay_event_ids = [
            event.event_id for event in payload.events if not applies or event.event_id in suppressed
        ]
        if replay_event_ids and payload.transport == EDGE_TRANSPORT:
            usage_receipts = {
                receipt.receipt_id: receipt
                for receipt in await db.scalars(
                    select(PrinterBridgeReceipt).where(
                        PrinterBridgeReceipt.connector_id == connector.id,
                        PrinterBridgeReceipt.source_instance_id == payload.source_instance_id,
                        PrinterBridgeReceipt.receipt_kind == USAGE_RECEIPT_KIND,
                        PrinterBridgeReceipt.receipt_id.in_(replay_event_ids),
                    )
                )
            }
        for event in payload.events:
            refusing = event.event_id
            # A helper updated in the middle of a print also sends what it had
            # written down before, and that says nothing about the place.
            positioned = payload.sent_at is not None and all(
                item.usage_started_at is not None for item in event.items
            )
            if not applies:
                # Still refuse forged or foreign proofs; only the deduction is skipped.
                await resolve_usage_routes(
                    db,
                    connector=connector,
                    source_instance_id=payload.source_instance_id,
                    items=event.items,
                )
            prior = usage_receipts.get(event.event_id)
            if event.event_id in suppressed:
                historical = suppressed[event.event_id]
                result = replay_suppressed_edge_usage_event(event, historical)
                if prior is None and event.contract_version == 2:
                    receipt = _new_suppressed_usage_receipt(
                        connector.id,
                        payload.source_instance_id,
                        PrinterUsageEvent.model_validate(historical),
                    )
                    db.add(receipt)
                    # A later event in the same batch can depend on this segment.
                    await db.flush([receipt])
            elif applies:
                result = await charge_bridge_usage(
                    db,
                    connector=connector,
                    source_instance_id=payload.source_instance_id,
                    payload=event,
                    positioned=positioned,
                    clock_offset=clock_offset,
                )
            elif role == "waits" and positioned:
                kept_event_ids.add(event.event_id)
                event_results.append(
                    PrinterUsageEventResult(
                        event_id=event.event_id,
                        deduplicated=not await keep_usage_waiting(
                            db,
                            connector=connector,
                            source_instance_id=payload.source_instance_id,
                            payload=event,
                            clock_offset=clock_offset,
                        ),
                        consumed_weight_g=0.0,
                    )
                )
                continue
            else:
                if prior is not None:
                    await replay_edge_usage_receipt(
                        db,
                        connector=connector,
                        source_instance_id=payload.source_instance_id,
                        payload=event,
                        receipt=prior,
                    )
                elif payload.transport == EDGE_TRANSPORT:
                    db.add(
                        _new_suppressed_usage_receipt(connector.id, payload.source_instance_id, event)
                    )
                event_results.append(
                    PrinterUsageEventResult(
                        event_id=event.event_id,
                        deduplicated=prior is not None,
                        consumed_weight_g=0.0,
                    )
                )
                continue
            event_results.append(
                PrinterUsageEventResult(
                    event_id=result.event_id,
                    deduplicated=result.deduplicated,
                    consumed_weight_g=result.consumed_weight_g,
                )
            )
    except Exception as exc:
        # A batch ACK is all-or-nothing. In particular, a valid first event
        # must not leak a spool mutation when a later event is rejected.
        await db.rollback()
        if refusing is not None and isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
            # Named, so the helper can set this one aside and send the rest.
            exc.detail["params"] = {**(exc.detail.get("params") or {}), "event_id": refusing}
        raise

    response = PrinterBridgeUsageBatchResponse(
        accepted=True,
        deduplicated=False,
        ack_sequence=payload.sequence,
        events=event_results,
    )
    not_applied_events = [] if applies else [
        data
        for event, data in zip(payload.events, payload_data["events"], strict=True)
        if event.event_id not in kept_event_ids
    ]
    db.add(
        PrinterBridgeReceipt(
            connector_id=connector.id,
            source_instance_id=payload.source_instance_id,
            receipt_kind=BATCH_RECEIPT_KIND,
            receipt_id=receipt_id,
            sequence=payload.sequence,
            payload_hash=payload_hash,
            consumed_weight_g=sum(item.consumed_weight_g for item in event_results),
            response_payload={
                **response.model_dump(mode="json"),
                # Kept so an unapplied report can still be audited or replayed.
                **({"not_applied_events": not_applied_events} if not_applied_events else {}),
            },
        )
    )
    connector.last_seen_at = _now()
    await db.commit()
    return response


async def revoke_printer_bridge(
    db: AsyncSession,
    context: PrinterBridgeContext,
) -> None:
    # The token may have rotated after authentication but before this request
    # acquired its write locks. Never let that stale request revoke the new token.
    expected_token_hash = context.credential.token_hash
    credential = await db.scalar(
        select(PrinterBridgeCredential)
        .where(PrinterBridgeCredential.id == context.credential.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if credential is None or credential.token_hash != expected_token_hash:
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    connector = await db.scalar(
        select(PhysicalPrinterConnector)
        .where(PhysicalPrinterConnector.id == credential.connector_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if connector is None or connector.transport not in SUPPORTED_TRANSPORTS:
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    _mark_bridge_revoked(credential, connector)
    if connector.material_system_id is not None:
        await refresh_material_system_capabilities(db, connector.material_system_id)
    await db.commit()


def _mark_bridge_revoked(
    credential: PrinterBridgeCredential,
    connector: PhysicalPrinterConnector,
) -> None:
    credential.token_hash = None
    credential.pairing_code_hash = None
    credential.pairing_expires_at = None
    credential.revoked_at = _now()
    connector.active = False


async def revoke_printer_bridge_for_user(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    material_system_id: int,
    transport: PrinterBridgeTransport,
) -> None:
    """Idempotently revoke one owned bridge without requiring its device token."""
    system = await _require_bridge_system(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        transport=transport,
    )
    connector = await _find_bridge_connector(
        db,
        user_id=user_id,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        provider=_bridge_provider(system, transport),
        transport=transport,
    )
    if connector is None:
        return
    credential = await db.scalar(
        select(PrinterBridgeCredential)
        .where(PrinterBridgeCredential.connector_id == connector.id)
        .with_for_update()
    )
    if credential is not None:
        _mark_bridge_revoked(credential, connector)
    else:
        connector.active = False
    await refresh_material_system_capabilities(db, material_system_id)
    await db.commit()


def reported_material_system_ids(connector: PhysicalPrinterConnector) -> set[int | None]:
    """Feed system ids this connector may name in its reports.

    After its card was merged into another one, a helper paired earlier still
    names the feed system it was paired to; it is the same connection.
    """
    ids = {connector.material_system_id}
    if connector.material_system_id is not None and connector.merged_material_system_id is not None:
        ids.add(connector.merged_material_system_id)
    return ids


def validate_snapshot_context(
    context: PrinterBridgeContext,
    *,
    material_system_id: int,
    source_instance_id: str,
    provider: str,
    transport: PrinterBridgeTransport,
) -> None:
    connector = context.connector
    if (
        material_system_id not in reported_material_system_ids(connector)
        or connector.provider != provider
        or connector.transport != transport
        or connector.source_instance_id != source_instance_id
        or context.credential.source_instance_id != source_instance_id
    ):
        raise_error(401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)


def require_printer_bridge_capability(
    connector: PhysicalPrinterConnector,
    capability: str,
) -> None:
    """Enforce the connector's persisted capability grant at the API boundary."""
    if not has_capability(
        connector.capabilities or [],
        capability,
        provider=connector.provider,
        transport=connector.transport,
    ):
        raise_error(
            409,
            ERR_PRINTER_BRIDGE_CAPABILITY_REQUIRED,
            {"capability": capability},
        )


def require_configured_system_id(context: PrinterBridgeContext) -> int:
    material_system_id = context.connector.material_system_id
    if material_system_id is None:
        raise_error(409, ERR_PRINTER_BRIDGE_NOT_CONFIGURED)
    return material_system_id


async def record_printer_bridge_heartbeat(
    db: AsyncSession,
    context: PrinterBridgeContext,
    payload: PrinterBridgeHeartbeatRequest,
) -> PrinterBridgeHeartbeatResponse:
    """Record connector liveness without inventing a printer observation."""
    validate_snapshot_context(
        context,
        material_system_id=payload.material_system_id,
        source_instance_id=payload.source_instance_id,
        provider=payload.provider,
        transport=payload.transport,
    )
    received_at = _now()
    printer = await require_physical_printer(
        db,
        context.connector.user_id,
        context.connector.physical_printer_id,
    )
    # Liveness means that this server has just received an authenticated
    # request. A workstation clock may be wrong by hours or years, so the
    # client-supplied observed_at must not make a live adapter look stale.
    context.connector.last_seen_at = received_at
    context.connector.provider_reachable = payload.provider_reachable
    context.connector.contact_interval_s = payload.contact_interval_s
    if payload.capabilities is not None:
        context.connector.capabilities = _safe_capabilities(
            payload.capabilities,
            provider=context.connector.provider,
            transport=context.connector.transport,
        )
        if "read" not in context.connector.capabilities:
            context.connector.topology_authority = False
        await refresh_material_system_capabilities(db, context.connector.material_system_id)
    printer.last_seen_at = received_at
    printer.reports_feed = True
    confirm_printer_if_needed(printer, received_at)
    await db.commit()
    return PrinterBridgeHeartbeatResponse(
        accepted=True,
        last_seen_at=received_at,
    )


async def revoke_connector_for_user(
    db: AsyncSession,
    *,
    user_id: int,
    physical_printer_id: int,
    connector_id: int,
) -> None:
    """Cut one owned connector off, whatever kind of helper it is.

    Other helpers on the same printer keep their links. A native Spoolman
    connector is a mirror of the device key, so it is not revoked here.
    """
    from app.models.octoprint_bridge import OctoPrintBridgeConnection

    # Read the adapter type first, then lock its credential before the shared
    # connector. Pairing and recovery use this order as well.
    connector = await db.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.id == connector_id,
            PhysicalPrinterConnector.user_id == user_id,
            PhysicalPrinterConnector.physical_printer_id == physical_printer_id,
        )
    )
    if connector is None or connector.transport in {"spoolman_compat", "legacy_adapter"}:
        # The native link is the device key; it is cut by replacing that key.
        raise_error(404, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
    if connector.provider == "octoprint" and connector.transport == "bridge_https":
        connection = await db.scalar(
            select(OctoPrintBridgeConnection)
            .where(OctoPrintBridgeConnection.connector_id == connector.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        connector = await db.scalar(
            select(PhysicalPrinterConnector)
            .where(PhysicalPrinterConnector.id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if connector is None:
            raise_error(404, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
        if connection is not None:
            connection.token_hash = None
            connection.pairing_code_hash = None
            connection.pairing_expires_at = None
            connection.revoked_at = _now()
    else:
        credential = await db.scalar(
            select(PrinterBridgeCredential)
            .where(PrinterBridgeCredential.connector_id == connector.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        connector = await db.scalar(
            select(PhysicalPrinterConnector)
            .where(PhysicalPrinterConnector.id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if connector is None:
            raise_error(404, ERR_PRINTER_BRIDGE_UNAUTHORIZED)
        if credential is not None:
            _mark_bridge_revoked(credential, connector)
    connector.active = False
    connector.usage_authority = False
    if connector.material_system_id is not None:
        await refresh_material_system_capabilities(db, connector.material_system_id)
    await db.commit()
