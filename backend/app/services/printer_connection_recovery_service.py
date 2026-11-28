"""Owner-issued, single-use recovery for existing printer adapter credentials."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ERR_PRINTER_BRIDGE_UNAUTHORIZED, raise_error
from app.models.material_system import PhysicalPrinterConnector
from app.models.octoprint_bridge import OctoPrintBridgeConnection
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.printer_connection_recovery import PrinterConnectionRecovery
from app.schemas.printer_bridge import (
    PrinterConnectionRecoveryCodeResponse,
    PrinterConnectionRecoveryRequest,
    PrinterConnectionRecoveryResponse,
)
from app.services.printer_identity_service import discovery_key

RECOVERY_TTL = timedelta(minutes=10)
_INVALID = (401, ERR_PRINTER_BRIDGE_UNAUTHORIZED)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _invalid() -> None:
    raise_error(*_INVALID)


async def _locked_context(
    db: AsyncSession,
    *,
    connector_id: int,
    adapter_kind: str | None = None,
) -> tuple[PhysicalPrinterConnector, PrinterBridgeCredential | OctoPrintBridgeConnection] | None:
    """Lock adapter credential before connector, matching pair and revoke paths."""
    if adapter_kind == "printer_bridge" or adapter_kind is None:
        credential = await db.scalar(
            select(PrinterBridgeCredential)
            .where(PrinterBridgeCredential.connector_id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if credential is not None:
            connector = await db.scalar(
                select(PhysicalPrinterConnector)
                .where(PhysicalPrinterConnector.id == connector_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            return (connector, credential) if connector is not None else None
    if adapter_kind == "octoprint" or adapter_kind is None:
        connection = await db.scalar(
            select(OctoPrintBridgeConnection)
            .where(OctoPrintBridgeConnection.connector_id == connector_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if connection is not None:
            connector = await db.scalar(
                select(PhysicalPrinterConnector)
                .where(PhysicalPrinterConnector.id == connector_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            return (connector, connection) if connector is not None else None
    return None


def _supported(connector: PhysicalPrinterConnector, adapter_kind: str) -> bool:
    if adapter_kind == "printer_bridge":
        return (
            connector.transport in {"orca_plugin_lan", "edge_agent"}
            and connector.provider != "octoprint"
        )
    return connector.provider == "octoprint" and connector.transport == "bridge_https"


async def issue_printer_connection_recovery_code(
    db: AsyncSession, *, user_id: int, connector_id: int
) -> PrinterConnectionRecoveryCodeResponse:
    """Issue a bounded intent without activating or changing the connector."""
    # Initial lookup identifies the adapter row. It is rechecked after locks.
    connector_owner = await db.scalar(
        select(PhysicalPrinterConnector.user_id).where(
            PhysicalPrinterConnector.id == connector_id,
            PhysicalPrinterConnector.user_id == user_id,
        )
    )
    if connector_owner is None:
        _invalid()

    context = await _locked_context(db, connector_id=connector_id)
    if context is None:
        _invalid()
    connector, credential = context
    adapter_kind = "printer_bridge" if isinstance(credential, PrinterBridgeCredential) else "octoprint"
    if (
        connector.user_id != user_id
        or not connector.active
        or not _supported(connector, adapter_kind)
        or connector.material_system_id is None
    ):
        _invalid()

    if adapter_kind == "printer_bridge":
        assert isinstance(credential, PrinterBridgeCredential)
        source_instance_id = credential.source_instance_id
        valid_credential = (
            credential.token_hash is not None
            and credential.revoked_at is None
            and source_instance_id is not None
            and connector.source_instance_id == source_instance_id
            and (connector.transport != "edge_agent" or connector.node_instance_id is not None)
        )
        node_instance_id = connector.node_instance_id
        credential_hash = credential.token_hash
        generation = credential.credential_generation
    else:
        assert isinstance(credential, OctoPrintBridgeConnection)
        source_instance_id = credential.instance_id
        valid_credential = (
            credential.token_hash is not None
            and credential.revoked_at is None
            and source_instance_id is not None
        )
        node_instance_id = None
        credential_hash = credential.token_hash
        generation = None
    if not valid_credential:
        _invalid()

    code = f"FHR-{secrets.token_hex(32).upper()}"
    expires_at = _now() + RECOVERY_TTL
    intent = await db.scalar(
        select(PrinterConnectionRecovery)
        .where(PrinterConnectionRecovery.connector_id == connector.id)
        .with_for_update()
    )
    values = {
        "user_id": user_id,
        "physical_printer_id": connector.physical_printer_id,
        "material_system_id": connector.material_system_id,
        "adapter_kind": adapter_kind,
        "credential_hash": credential_hash,
        "credential_generation": generation,
        "source_instance_id": source_instance_id,
        "node_instance_id": node_instance_id,
        "code_hash": _digest(code),
        "expires_at": expires_at,
    }
    if intent is None:
        intent = PrinterConnectionRecovery(connector_id=connector.id, **values)
        db.add(intent)
    else:
        for field, value in values.items():
            setattr(intent, field, value)
        intent.created_at = _now()
    await db.commit()
    return PrinterConnectionRecoveryCodeResponse(recovery_code=code, expires_at=expires_at)


async def recover_printer_connection(
    db: AsyncSession, payload: PrinterConnectionRecoveryRequest
) -> PrinterConnectionRecoveryResponse:
    """Rotate only the credential bound to an unexpired matching intent."""
    normalized_code = payload.recovery_code.strip().upper()
    code_hash = _digest(normalized_code)
    candidate = await db.scalar(
        select(PrinterConnectionRecovery).where(
            PrinterConnectionRecovery.code_hash == code_hash
        )
    )
    if candidate is None:
        _invalid()

    # The adapter row is locked before the intent, the same order used by issue.
    context = await _locked_context(
        db, connector_id=candidate.connector_id, adapter_kind=candidate.adapter_kind
    )
    if context is None:
        _invalid()
    connector, credential = context
    intent = await db.scalar(
        select(PrinterConnectionRecovery)
        .where(PrinterConnectionRecovery.id == candidate.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if intent is None or intent.code_hash != code_hash:
        _invalid()

    now = _now()
    snapshot_sequence = 0
    usage_batch_sequence = 0
    if _as_utc(intent.expires_at) <= now:
        await db.delete(intent)
        await db.commit()
        _invalid()

    if (
        connector.user_id != intent.user_id
        or connector.material_system_id is None
        or not connector.active
        or not _supported(connector, intent.adapter_kind)
        or connector.physical_printer_id != intent.physical_printer_id
        or connector.material_system_id != intent.material_system_id
        or payload.transport != connector.transport
        or (payload.provider is not None and payload.provider != connector.provider)
        or (
            payload.physical_printer_id is not None
            and (
                payload.physical_printer_id != connector.physical_printer_id
                or payload.material_system_id != connector.material_system_id
            )
        )
        or (
            payload.source_instance_id is not None
            and payload.source_instance_id != intent.source_instance_id
        )
        or (
            payload.node_instance_id is not None
            and payload.node_instance_id != intent.node_instance_id
        )
    ):
        _invalid()

    discovery = None
    if intent.adapter_kind == "printer_bridge":
        if not isinstance(credential, PrinterBridgeCredential):
            _invalid()
        if (
            credential.token_hash != intent.credential_hash
            or credential.revoked_at is not None
            or credential.credential_generation != intent.credential_generation
            or credential.source_instance_id != intent.source_instance_id
            or connector.source_instance_id != intent.source_instance_id
            or connector.node_instance_id != intent.node_instance_id
        ):
            _invalid()
        discovery = await discovery_key(db, connector.user_id)
        token = f"fhpb_{secrets.token_urlsafe(32)}"
        credential.token_hash = _digest(token)
        credential.credential_generation = int(credential.credential_generation or 0) + 1
        credential.rotated_at = now
        credential.paired_at = now
        credential.plugin_version = payload.plugin_version
        provider = connector.provider
        source_instance_id = intent.source_instance_id
        node_instance_id = intent.node_instance_id
        if connector.last_snapshot_source_instance_id == source_instance_id:
            snapshot_sequence = int(connector.last_snapshot_sequence or 0)
        usage_batch_sequence = int(
            await db.scalar(
                select(func.max(PrinterBridgeReceipt.sequence)).where(
                    PrinterBridgeReceipt.connector_id == connector.id,
                    PrinterBridgeReceipt.source_instance_id == source_instance_id,
                    PrinterBridgeReceipt.receipt_kind == "usage_batch",
                )
            )
            or 0
        )
    else:
        if not isinstance(credential, OctoPrintBridgeConnection):
            _invalid()
        if (
            credential.token_hash != intent.credential_hash
            or credential.revoked_at is not None
            or credential.instance_id != intent.source_instance_id
        ):
            _invalid()
        token = f"fhb_{secrets.token_urlsafe(32)}"
        credential.token_hash = _digest(token)
        credential.plugin_version = payload.plugin_version
        provider = connector.provider
        source_instance_id = intent.source_instance_id
        node_instance_id = None

    physical_printer_id = connector.physical_printer_id
    material_system_id = connector.material_system_id
    await db.delete(intent)
    await db.commit()
    return PrinterConnectionRecoveryResponse(
        bridge_token=token,
        physical_printer_id=physical_printer_id,
        material_system_id=material_system_id,
        provider=provider,
        transport=payload.transport,
        source_instance_id=source_instance_id,
        node_instance_id=node_instance_id,
        printer_discovery_key=discovery,
        last_snapshot_sequence=snapshot_sequence,
        last_usage_batch_sequence=usage_batch_sequence,
    )
