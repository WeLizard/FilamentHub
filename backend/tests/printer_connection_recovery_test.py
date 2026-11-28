"""One-time printer adapter recovery keeps the existing connector identity."""

import hashlib
from copy import copy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.material_system import PhysicalPrinterConnector
from app.models.octoprint_bridge import OctoPrintBridgeConnection, OctoPrintBridgeEvent
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.printer_connection_recovery import PrinterConnectionRecovery
from app.models.user import User
from app.schemas.printer_bridge import PrinterConnectionRecoveryRequest
from app.services import printer_connection_recovery_service
from app.services.octoprint_bridge_service import (
    OctoPrintBridgeContext,
    revoke_bridge_context,
)
from app.services.printer_bridge_service import PrinterBridgeContext, revoke_printer_bridge


async def _create_printer_and_system(
    auth_client: AsyncClient, *, provider: str = "bambu"
) -> tuple[int, int]:
    printer_response = await auth_client.post(
        "/api/v1/physical-printers", json={"name": "Recovery fixture printer"}
    )
    assert printer_response.status_code == 201, printer_response.text
    printer_id = printer_response.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Recovery fixture system",
            "kind": "direct_feed" if provider == "manual" else "mmu",
            "provider": provider,
            "capabilities": ["read", "write", "presence", "consumption"],
            "slot_count": 2,
        },
    )
    assert system_response.status_code == 201, system_response.text
    return printer_id, system_response.json()["material_systems"][0]["id"]


async def _pair_provider_bridge(
    auth_client: AsyncClient,
    *,
    printer_id: int,
    system_id: int,
    transport: str,
) -> tuple[int, str, str, str | None]:
    source = f"recovery-source-{transport}-001"
    node = "recovery-edge-node-001" if transport == "edge_agent" else None
    code_response = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": transport},
    )
    assert code_response.status_code == 200, code_response.text
    payload = {
        "pairing_code": code_response.json()["pairing_code"],
        "provider": "bambu",
        "transport": transport,
        "source_instance_id": source,
        "plugin_version": "0.2.10-test",
        "capabilities": ["read", "presence", "consumption"],
    }
    if node is not None:
        payload["node_instance_id"] = node
    pair_response = await auth_client.post("/api/v1/printer-bridge/pair", json=payload)
    assert pair_response.status_code == 200, pair_response.text
    return pair_response.json()["physical_printer_id"], pair_response.json()["bridge_token"], source, node


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["orca_plugin_lan", "edge_agent"])
async def test_recovery_rotates_only_exact_provider_bridge_credential(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
    transport: str,
) -> None:
    printer_id, system_id = await _create_printer_and_system(auth_client)
    _, old_token, source, node = await _pair_provider_bridge(
        auth_client,
        printer_id=printer_id,
        system_id=system_id,
        transport=transport,
    )
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.transport == transport,
        )
    )
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(
            PrinterBridgeCredential.connector_id == connector.id
        )
    )
    connector.usage_authority = True
    connector.topology_authority = True
    before = {
        "token_hash": credential.token_hash,
        "generation": credential.credential_generation,
        "source": connector.source_instance_id,
        "node": connector.node_instance_id,
        "capabilities": list(connector.capabilities),
        "usage_authority": connector.usage_authority,
        "topology_authority": connector.topology_authority,
        "active": connector.active,
    }
    await db_session.commit()

    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector.id}/recovery-code"
    )
    assert issued.status_code == 200, issued.text
    recovery_code = issued.json()["recovery_code"]
    assert len(recovery_code) == 68 and recovery_code.startswith("FHR-")
    await db_session.refresh(credential)
    await db_session.refresh(connector)
    assert credential.token_hash == before["token_hash"]
    assert credential.credential_generation == before["generation"]
    assert connector.active == before["active"]
    stale_context = PrinterBridgeContext(copy(credential), copy(connector))

    # A newly issued traditional pairing code does not replace the recovery intent.
    replacement_pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": transport},
    )
    assert replacement_pairing.status_code == 200, replacement_pairing.text
    await db_session.refresh(credential)
    pending_pairing = (credential.pairing_code_hash, credential.pairing_expires_at)
    assert all(pending_pairing)

    other_user = User(
        email="recovery-other@example.com",
        username="recoveryother",
        password_hash="$2b$12$test",
        active=True,
        email_verified=True,
        terms_version_accepted=auth_user.terms_version_accepted,
        personal_data_consent_version=auth_user.personal_data_consent_version,
    )
    db_session.add(other_user)
    await db_session.commit()
    saved_auth = auth_client.headers["Authorization"]
    auth_client.headers["Authorization"] = (
        "Bearer " + create_access_token({"sub": other_user.email})
    )
    forbidden = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector.id}/recovery-code"
    )
    auth_client.headers["Authorization"] = saved_auth
    assert forbidden.status_code == 401

    payload = {
        "recovery_code": "FHR-" + recovery_code[4:].lower(),
        "transport": transport,
        "provider": "bambu",
        "physical_printer_id": printer_id,
        "material_system_id": system_id,
        "source_instance_id": source,
        "plugin_version": "0.3.0-test",
    }
    if node is not None:
        payload["node_instance_id"] = node
    wrong_target = dict(payload, provider="flashforge")
    rejected = await auth_client.post("/api/v1/printer-bridge/recover", json=wrong_target)
    assert rejected.status_code == 401
    await db_session.refresh(credential)
    assert credential.token_hash == before["token_hash"]

    recovered = await auth_client.post("/api/v1/printer-bridge/recover", json=payload)
    assert recovered.status_code == 200, recovered.text
    result = recovered.json()
    await db_session.refresh(credential)
    await db_session.refresh(connector)
    assert credential.token_hash == hashlib.sha256(result["bridge_token"].encode()).hexdigest()
    assert credential.token_hash != before["token_hash"]
    assert credential.credential_generation == before["generation"] + 1
    assert (credential.pairing_code_hash, credential.pairing_expires_at) == pending_pairing
    assert connector.source_instance_id == before["source"] == result["source_instance_id"]
    assert connector.node_instance_id == before["node"] == result["node_instance_id"]
    assert connector.capabilities == before["capabilities"]
    assert connector.usage_authority is True
    assert connector.topology_authority is True
    assert connector.active is True
    assert result["transport"] == transport
    assert result["physical_printer_id"] == printer_id
    assert result["material_system_id"] == system_id
    assert result["printer_discovery_key"]
    assert result["last_snapshot_sequence"] == 0
    assert result["last_usage_batch_sequence"] == 0

    # A bearer request authenticated before the rotation cannot revoke the new token.
    with pytest.raises(HTTPException) as stale_revoke_error:
        await revoke_printer_bridge(db_session, stale_context)
    assert stale_revoke_error.value.status_code == 401
    await db_session.refresh(credential)
    assert credential.token_hash == hashlib.sha256(result["bridge_token"].encode()).hexdigest()

    replay = await auth_client.post("/api/v1/printer-bridge/recover", json=payload)
    assert replay.status_code == 401
    old_token_response = await auth_client.get(
        "/api/v1/printer-bridge/identity-context",
        headers={"X-FilamentHub-Bridge-Token": old_token},
    )
    assert old_token_response.status_code == 401
    new_token_response = await auth_client.get(
        "/api/v1/printer-bridge/identity-context",
        headers={"X-FilamentHub-Bridge-Token": result["bridge_token"]},
    )
    assert new_token_response.status_code == 200
    stale_revoke = await auth_client.delete(
        "/api/v1/printer-bridge/connection",
        headers={"X-FilamentHub-Bridge-Token": old_token},
    )
    assert stale_revoke.status_code == 401
    still_valid = await auth_client.get(
        "/api/v1/printer-bridge/identity-context",
        headers={"X-FilamentHub-Bridge-Token": result["bridge_token"]},
    )
    assert still_valid.status_code == 200


@pytest.mark.asyncio
async def test_edge_recovery_returns_durable_snapshot_and_batch_watermarks(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id = await _create_printer_and_system(auth_client)
    await _pair_provider_bridge(
        auth_client, printer_id=printer_id, system_id=system_id, transport="edge_agent"
    )
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    connector.last_snapshot_source_instance_id = connector.source_instance_id
    connector.last_snapshot_sequence = 9
    db_session.add(
        PrinterBridgeReceipt(
            connector_id=connector.id,
            source_instance_id=connector.source_instance_id,
            receipt_kind="usage_batch",
            receipt_id="14",
            sequence=14,
            payload_hash="a" * 64,
            consumed_weight_g=0,
        )
    )
    await db_session.commit()

    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector.id}/recovery-code"
    )
    payload = {
        "recovery_code": issued.json()["recovery_code"],
        "transport": "edge_agent",
        "provider": "bambu",
        "plugin_version": "0.3.0-test",
    }
    recovered = await auth_client.post("/api/v1/printer-bridge/recover", json=payload)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["last_snapshot_sequence"] == 9
    assert recovered.json()["last_usage_batch_sequence"] == 14


@pytest.mark.asyncio
async def test_octoprint_recovery_preserves_routing_and_event_history(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id = await _create_printer_and_system(
        auth_client, provider="octoprint"
    )
    pairing = await auth_client.post(
        f"/api/v1/octoprint-bridge/connections/{printer_id}/{system_id}/pairing-code"
    )
    assert pairing.status_code == 200, pairing.text
    paired = await auth_client.post(
        "/api/v1/octoprint-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "instance_id": "octoprint-recovery-instance",
            "plugin_version": "0.2.10-test",
            "octoprint_version": "1.11.8",
            "capabilities": ["read", "consumption"],
        },
    )
    assert paired.status_code == 200, paired.text
    old_token = paired.json()["bridge_token"]
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.provider == "octoprint",
        )
    )
    connection = await db_session.scalar(
        select(OctoPrintBridgeConnection).where(
            OctoPrintBridgeConnection.connector_id == connector.id
        )
    )
    connection.desired_routing_mode = "tools"
    connection.desired_tool_slot_map = [{"tool_index": 0, "slot_index": 1}]
    connection.routing_revision = 8
    connection.applied_routing_revision = 7
    db_session.add(
        OctoPrintBridgeEvent(
            connection_id=connection.id,
            event_id="recovery-history-event",
            payload_hash="b" * 64,
            consumed_weight_g=1.25,
        )
    )
    before = {
        "token_hash": connection.token_hash,
        "instance_id": connection.instance_id,
        "routing_mode": connection.desired_routing_mode,
        "tool_map": connection.desired_tool_slot_map,
        "routing_revision": connection.routing_revision,
        "applied_revision": connection.applied_routing_revision,
    }
    stale_context = OctoPrintBridgeContext(copy(connection), copy(connector))
    await db_session.commit()

    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector.id}/recovery-code"
    )
    assert issued.status_code == 200, issued.text
    rejected = await auth_client.post(
        "/api/v1/printer-bridge/recover",
        json={
            "recovery_code": issued.json()["recovery_code"],
            "transport": "bridge_https",
            "provider": "moonraker",
            "plugin_version": "0.3.0-test",
        },
    )
    assert rejected.status_code == 401
    await db_session.refresh(connection)
    assert connection.token_hash == before["token_hash"]

    recovered = await auth_client.post(
        "/api/v1/printer-bridge/recover",
        json={
            "recovery_code": issued.json()["recovery_code"],
            "transport": "bridge_https",
            "plugin_version": "0.3.0-test",
        },
    )
    assert recovered.status_code == 200, recovered.text
    result = recovered.json()
    await db_session.refresh(connection)
    assert connection.token_hash == hashlib.sha256(result["bridge_token"].encode()).hexdigest()
    assert connection.token_hash != before["token_hash"]
    assert connection.instance_id == before["instance_id"] == result["source_instance_id"]
    assert connection.desired_routing_mode == before["routing_mode"]
    assert connection.desired_tool_slot_map == before["tool_map"]
    assert connection.routing_revision == before["routing_revision"]
    assert connection.applied_routing_revision == before["applied_revision"]
    retained_event = await db_session.scalar(
        select(OctoPrintBridgeEvent).where(
            OctoPrintBridgeEvent.connection_id == connection.id,
            OctoPrintBridgeEvent.event_id == "recovery-history-event",
        )
    )
    assert retained_event is not None
    assert result["provider"] == "octoprint"
    assert result["physical_printer_id"] == printer_id
    assert result["material_system_id"] == system_id
    assert result["printer_discovery_key"] is None
    assert result["last_snapshot_sequence"] == 0
    assert result["last_usage_batch_sequence"] == 0
    with pytest.raises(HTTPException) as stale_revoke_error:
        await revoke_bridge_context(db_session, stale_context)
    assert stale_revoke_error.value.status_code == 401
    await db_session.refresh(connection)
    assert connection.token_hash == hashlib.sha256(result["bridge_token"].encode()).hexdigest()
    stale_revoke = await auth_client.delete(
        "/api/v1/octoprint-bridge/connection",
        headers={"X-FilamentHub-Bridge-Token": old_token},
    )
    assert stale_revoke.status_code == 401
    current_revoke = await auth_client.delete(
        "/api/v1/octoprint-bridge/connection",
        headers={"X-FilamentHub-Bridge-Token": result["bridge_token"]},
    )
    assert current_revoke.status_code == 204


@pytest.mark.asyncio
async def test_expired_recovery_code_cannot_rotate_token(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id = await _create_printer_and_system(auth_client)
    await _pair_provider_bridge(
        auth_client, printer_id=printer_id, system_id=system_id, transport="orca_plugin_lan"
    )
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id
        )
    )
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(
            PrinterBridgeCredential.connector_id == connector.id
        )
    )
    connector_id = connector.id
    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector_id}/recovery-code"
    )
    intent = await db_session.scalar(
        select(PrinterConnectionRecovery).where(
            PrinterConnectionRecovery.connector_id == connector_id
        )
    )
    intent.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    original_hash = credential.token_hash
    await db_session.commit()
    rejected = await auth_client.post(
        "/api/v1/printer-bridge/recover",
        json={
            "recovery_code": issued.json()["recovery_code"],
            "transport": "orca_plugin_lan",
            "plugin_version": "0.3.0-test",
        },
    )
    assert rejected.status_code == 401
    await db_session.refresh(credential)
    assert credential.token_hash == original_hash


@pytest.mark.asyncio
async def test_owner_revoke_deactivates_exact_octoprint_connector_only(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id = await _create_printer_and_system(
        auth_client, provider="octoprint"
    )
    pairing = await auth_client.post(
        f"/api/v1/octoprint-bridge/connections/{printer_id}/{system_id}/pairing-code"
    )
    paired = await auth_client.post(
        "/api/v1/octoprint-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "instance_id": "octoprint-owner-revoke-instance",
            "plugin_version": "0.3.0-test",
            "octoprint_version": "1.11.8",
            "capabilities": ["read"],
        },
    )
    assert paired.status_code == 200, paired.text
    octo_connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.provider == "octoprint",
        )
    )
    octo_connection = await db_session.scalar(
        select(OctoPrintBridgeConnection).where(
            OctoPrintBridgeConnection.connector_id == octo_connector.id
        )
    )
    sibling_token = "fhpb_sibling-token"
    sibling = PhysicalPrinterConnector(
        user_id=auth_user.id,
        physical_printer_id=printer_id,
        material_system_id=system_id,
        provider="moonraker",
        transport="edge_agent",
        source_instance_id="owner-revoke-sibling-source",
        node_instance_id="owner-revoke-sibling-node",
        capabilities=["read"],
        active=True,
        usage_authority=True,
    )
    db_session.add(sibling)
    await db_session.flush()
    db_session.add(
        PrinterBridgeCredential(
            connector_id=sibling.id,
            token_hash=hashlib.sha256(sibling_token.encode()).hexdigest(),
            source_instance_id=sibling.source_instance_id,
            credential_generation=1,
        )
    )
    await db_session.commit()

    revoked = await auth_client.delete(
        f"/api/v1/physical-printers/{printer_id}/connectors/{octo_connector.id}"
    )
    assert revoked.status_code == 200, revoked.text
    await db_session.refresh(octo_connector)
    await db_session.refresh(octo_connection)
    await db_session.refresh(sibling)
    sibling_credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(
            PrinterBridgeCredential.connector_id == sibling.id
        )
    )
    assert octo_connector.active is False
    assert octo_connection.token_hash is None
    assert octo_connection.revoked_at is not None
    assert sibling.active is True
    assert sibling.usage_authority is True
    assert sibling_credential.token_hash == hashlib.sha256(sibling_token.encode()).hexdigest()


@pytest.mark.asyncio
async def test_recovery_rejects_connector_retargeted_after_code_issue(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id = await _create_printer_and_system(auth_client)
    await _pair_provider_bridge(
        auth_client, printer_id=printer_id, system_id=system_id, transport="orca_plugin_lan"
    )
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id
        )
    )
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(
            PrinterBridgeCredential.connector_id == connector.id
        )
    )
    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector.id}/recovery-code"
    )
    second_printer_id, second_system_id = await _create_printer_and_system(
        auth_client, provider="manual"
    )
    original_hash = credential.token_hash
    connector.physical_printer_id = second_printer_id
    connector.material_system_id = second_system_id
    await db_session.commit()

    rejected = await auth_client.post(
        "/api/v1/printer-bridge/recover",
        json={
            "recovery_code": issued.json()["recovery_code"],
            "transport": "orca_plugin_lan",
            "plugin_version": "0.3.0-test",
        },
    )
    assert rejected.status_code == 401
    await db_session.refresh(credential)
    assert credential.token_hash == original_hash


@pytest.mark.asyncio
async def test_discovery_lookup_failure_does_not_spend_recovery_code(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printer_id, system_id = await _create_printer_and_system(auth_client)
    await _pair_provider_bridge(
        auth_client, printer_id=printer_id, system_id=system_id, transport="orca_plugin_lan"
    )
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id
        )
    )
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(
            PrinterBridgeCredential.connector_id == connector.id
        )
    )
    connector_id = connector.id
    issued = await auth_client.post(
        f"/api/v1/printer-bridge/connectors/{connector_id}/recovery-code"
    )
    original_hash = credential.token_hash

    async def fail_discovery_lookup(*args, **kwargs):
        raise RuntimeError("discovery lookup failed")

    monkeypatch.setattr(
        printer_connection_recovery_service, "discovery_key", fail_discovery_lookup
    )
    payload = PrinterConnectionRecoveryRequest(
        recovery_code=issued.json()["recovery_code"],
        transport="orca_plugin_lan",
        plugin_version="0.3.0-test",
    )
    with pytest.raises(RuntimeError, match="discovery lookup failed"):
        await printer_connection_recovery_service.recover_printer_connection(
            db_session, payload
        )
    await db_session.rollback()
    await db_session.refresh(credential)
    intent = await db_session.scalar(
        select(PrinterConnectionRecovery).where(
            PrinterConnectionRecovery.connector_id == connector_id
        )
    )
    assert credential.token_hash == original_hash
    assert intent is not None
