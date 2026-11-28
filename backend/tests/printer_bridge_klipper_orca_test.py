"""Filament usage of a Klipper printer reported by the OrcaSlicer plugin."""

import math
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material_system import PhysicalPrinterConnector
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_observation import PhysicalPrinterStatusObservation
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.services import printer_bridge_service as bridges

SOURCE = "orca-desktop-instance-01"
BRIDGE = "/api/v1/printer-bridge/klipper-usage-link"


async def _klipper_printer(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
    *,
    provider: str = "happy_hare",
    bound: bool = True,
) -> tuple[int, int, UserSpool]:
    """A printer card with one slot holding a spool, reached by one OrcaSlicer."""
    created = await auth_client.post("/api/v1/physical-printers", json={"name": "Voron"})
    printer_id = created.json()["id"]
    response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={"name": "Feed", "kind": "mmu", "provider": provider, "slot_count": 1},
    )
    assert response.status_code in {200, 201}, response.text
    system = response.json()["material_systems"][0]
    spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.shelf,
        source="manual",
    )
    db_session.add(spool)
    if bound:
        db_session.add(PrinterConnectionBinding(
            user_id=auth_user.id, physical_printer_id=printer_id,
            source_instance_id=SOURCE, connection_ref="voron-connection",
            normalized_endpoint="fixture-voron-connection", status="bound",
            provider="moonraker",
        ))
    await db_session.commit()
    await db_session.refresh(spool)
    slot = system["slots"][0]
    assigned = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{slot['id']}",
        json={
            "expected_revision": slot["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": spool.id,
        },
    )
    assert assigned.status_code == 200, assigned.text
    return printer_id, system["id"], spool


def _request(printer_id: int, system_id: int, capabilities: list[str]) -> dict:
    return {
        "physical_printer_id": printer_id,
        "material_system_id": system_id,
        "source_instance_id": SOURCE,
        "plugin_version": "0.3.0",
        "capabilities": capabilities,
    }


def _batch(system_id: int, provider: str, sequence: int, spool_id: int, proof: str | None) -> dict:
    item: dict[str, object] = {"slot_index": 0, "spool_id": spool_id, "used_length_mm": 1000}
    if proof is not None:
        item["usage_route_proof"] = proof
    return {
        "material_system_id": system_id,
        "provider": provider,
        "transport": "orca_plugin_lan",
        "source_instance_id": SOURCE,
        "sequence": sequence,
        "events": [{
            "contract_version": 2,
            "event_id": f"moonraker:job-1:{sequence}",
            "job_id": "moonraker:job-1",
            "segment_sequence": sequence,
            "event_type": "checkpoint",
            "reasons": ["periodic"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "started_at": datetime.now(timezone.utc).isoformat(),
            "items": [item],
        }],
    }


@pytest.mark.asyncio
async def test_a_bound_orca_installation_deducts_a_klipper_print_once(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id, spool = await _klipper_printer(auth_client, auth_user, db_session)

    granted = await auth_client.post(
        BRIDGE,
        # The plugin sets no slot through this link; a wider claim is trimmed.
        json=_request(printer_id, system_id, ["read", "consumption", "write"]),
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["provider"] == "happy_hare"
    headers = {"X-FilamentHub-Bridge-Token": granted.json()["bridge_token"]}
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.source_instance_id == SOURCE,
        )
    )
    assert connector is not None and connector.transport == "orca_plugin_lan"
    assert sorted(connector.capabilities) == ["consumption", "read"]

    desired = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert desired.status_code == 200, desired.text
    proof = desired.json()["slots"][0]["usage_route_proof"]
    assert proof

    payload = _batch(system_id, "happy_hare", 1, spool.id, proof)
    first = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches", headers=headers, json=payload
    )
    assert first.status_code == 200, first.text
    expected = 1000.0 * math.pi * (1.75 / 2.0) ** 2 / 1000.0 * 1.24
    assert first.json()["events"][0]["consumed_weight_g"] == pytest.approx(expected)
    # The answer was lost and the plugin sends the same batch again.
    replay = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches", headers=headers, json=payload
    )
    assert replay.status_code == 200 and replay.json()["deduplicated"] is True
    await db_session.refresh(spool)
    assert spool.used_weight_g == pytest.approx(expected)


@pytest.mark.asyncio
async def test_a_klipper_print_state_from_orca_reaches_the_printer_card(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id, spool = await _klipper_printer(
        auth_client, auth_user, db_session, provider="legacy"
    )
    granted = await auth_client.post(BRIDGE, json=_request(printer_id, system_id, ["read"]))
    assert granted.status_code == 200, granted.text
    headers = {"X-FilamentHub-Bridge-Token": granted.json()["bridge_token"]}

    # What the plugin sends from a plain Klipper: the print, no slots.
    reported = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "legacy",
            "transport": "orca_plugin_lan",
            "source_instance_id": SOURCE,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "printer": {
                "state": "printing", "job_name": "benchy.gcode", "progress_percent": 25,
                "current_layer": 30, "total_layers": 120,
                "nozzle_temperature": 215.0, "nozzle_target_temperature": 215.0,
            },
        },
    )
    assert reported.status_code == 200, reported.text
    assert reported.json()["accepted"] is True
    status = await db_session.scalar(select(PhysicalPrinterStatusObservation))
    assert status is not None
    assert (status.source, status.state, status.progress_percent, status.job_name) == (
        "legacy_moonraker", "printing", 25, "benchy.gcode"
    )
    # A report without slots leaves the person's spool where they put it.
    card = await auth_client.get(f"/api/v1/physical-printers/{printer_id}")
    assert card.status_code == 200, card.text
    slot = card.json()["material_systems"][0]["slots"][0]
    assert slot["assignment"]["spool_id"] == spool.id


@pytest.mark.asyncio
async def test_a_usage_link_needs_a_bound_connection_and_a_klipper_feed(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    unbound_id, unbound_system, _spool = await _klipper_printer(
        auth_client, auth_user, db_session, bound=False
    )
    refused = await auth_client.post(BRIDGE, json=_request(unbound_id, unbound_system, ["read"]))
    assert refused.status_code == 404

    bambu_id, bambu_system, _spool = await _klipper_printer(
        auth_client, auth_user, db_session, provider="bambu"
    )
    wrong = await auth_client.post(BRIDGE, json=_request(bambu_id, bambu_system, ["read"]))
    assert wrong.status_code == 409
    assert wrong.json()["detail"]["code"] == "ERR_PRINTER_BRIDGE_WRONG_PROVIDER"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["legacy", "happy_hare"])
async def test_revoked_klipper_requires_owner_reconnect_on_the_same_connector(
    auth_client: AsyncClient, auth_user: User, db_session: AsyncSession, provider: str
) -> None:
    printer_id, system_id, _ = await _klipper_printer(auth_client, auth_user, db_session, provider=provider)
    request = _request(printer_id, system_id, ["read"])
    original = await auth_client.post(BRIDGE, json=request)
    assert original.status_code == 200, original.text
    original_token = original.json()["bridge_token"]
    sibling_source = "second-orca-desktop-02"
    db_session.add(PrinterConnectionBinding(
        user_id=auth_user.id, physical_printer_id=printer_id, source_instance_id=sibling_source,
        connection_ref="second-ref", normalized_endpoint="second-station", status="bound", provider="moonraker",
    ))
    await db_session.commit()
    sibling = await auth_client.post(BRIDGE, json={**request, "source_instance_id": sibling_source})
    assert sibling.status_code == 200, sibling.text

    channel_ids = select(PhysicalPrinterConnector.id).where(
        PhysicalPrinterConnector.material_system_id == system_id,
        PhysicalPrinterConnector.transport == "orca_plugin_lan",
    ).order_by(PhysicalPrinterConnector.id)
    original_ids = (await db_session.scalars(channel_ids)).all()
    assert len(original_ids) == 2
    connector_id = original_ids[0]
    url = f"/api/v1/physical-printers/{printer_id}/connectors/{connector_id}"
    assert (await auth_client.delete(url)).status_code == 200
    for version in ("0.3.0", "0.3.1"):
        denied = await auth_client.post(BRIDGE, json={**request, "plugin_version": version})
        assert denied.status_code == 403, denied.text
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).where(PrinterBridgeCredential.connector_id == connector_id)
    )
    assert credential is not None and credential.revoked_at is not None and credential.token_hash is None
    assert (await db_session.scalars(channel_ids)).all() == original_ids
    status_path = "/api/v1/printer-bridge/snapshot"
    assert (await auth_client.get(status_path, headers={"X-FilamentHub-Bridge-Token": original_token})).status_code == 401
    sibling_headers = {"X-FilamentHub-Bridge-Token": sibling.json()["bridge_token"]}
    assert (await auth_client.get(status_path, headers=sibling_headers)).status_code == 200

    wrong_printer = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id + 1}/connectors/{connector_id}/reconnect"
    )
    assert wrong_printer.status_code == 404
    reopened = await auth_client.post(f"{url}/reconnect")
    assert reopened.status_code == 200, reopened.text
    assert credential.token_hash is None
    restored = await auth_client.post(BRIDGE, json=request)
    assert restored.status_code == 200, restored.text
    fresh_token = restored.json()["bridge_token"]
    assert fresh_token != original_token
    assert (await auth_client.post(f"{url}/reconnect")).status_code == 200
    assert (await auth_client.get(status_path, headers={"X-FilamentHub-Bridge-Token": fresh_token})).status_code == 200
    assert (await db_session.scalars(channel_ids)).all() == original_ids


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["heartbeat", "snapshot", "usage_batch"])
async def test_reports_hold_the_submitted_credential_until_commit(
    auth_client: AsyncClient, auth_user: User, db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    printer_id, system_id, _ = await _klipper_printer(auth_client, auth_user, db_session)
    original = await auth_client.post(BRIDGE, json=_request(printer_id, system_id, ["read"]))
    assert original.status_code == 200
    seen = []

    async def record_account_lock(db, user_id):
        assert db is db_session and user_id == auth_user.id
        seen.append("account")

    def inspect_statement(execution):
        sql = str(execution.statement.compile(dialect=postgresql.dialect()))
        if "FOR SHARE" in sql:
            assert "printer_bridge_credentials.token_hash =" in sql
            assert "printer_bridge_credentials.revoked_at IS NULL" in sql
            seen.append("credential")

    monkeypatch.setattr(bridges, "hold_account_import_lock", record_account_lock)
    event.listen(db_session.sync_session, "do_orm_execute", inspect_statement)
    try:
        await bridges.require_printer_bridge_token(db_session, original.json()["bridge_token"], write=kind)
    finally:
        event.remove(db_session.sync_session, "do_orm_execute", inspect_statement)
    assert seen == (["account", "credential"] if kind == "snapshot" else ["credential"])


@pytest.mark.asyncio
async def test_moonrakers_own_spoolman_report_keeps_the_plugin_from_deducting_again(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id, spool = await _klipper_printer(auth_client, auth_user, db_session)
    device = await db_session.get(UserPrinterDevice, printer_id)
    assert device is not None
    device.api_key = "klipper_native_spoolman_key"
    await db_session.commit()

    granted = await auth_client.post(
        BRIDGE, json=_request(printer_id, system_id, ["read", "consumption"])
    )
    headers = {"X-FilamentHub-Bridge-Token": granted.json()["bridge_token"]}
    # Moonraker has not been heard from: the plugin is the one that deducts.
    held = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    proof = held.json()["slots"][0]["usage_route_proof"]
    assert proof

    reported = await auth_client.put(
        f"/api/v1/spool_compat/klipper_native_spoolman_key/v1/spool/{spool.id}/use",
        json={"use_weight": 25},
    )
    assert reported.status_code == 200, reported.text

    late = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=_batch(system_id, "happy_hare", 1, spool.id, proof),
    )
    # Acknowledged, so the plugin's queue drains, and not deducted.
    assert late.status_code == 200, late.text
    assert late.json()["events"][0]["consumed_weight_g"] == 0
    await db_session.refresh(spool)
    assert spool.used_weight_g == pytest.approx(25)
    # While Moonraker's own link is in touch the plugin is given no proof either.
    after = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert after.json()["slots"][0].get("usage_route_proof") is None
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.source_instance_id == SOURCE,
        )
    )
    await db_session.refresh(connector)
    assert connector.usage_authority is False

    # The link was removed from Moonraker long ago: the plugin deducts again.
    device.native_last_seen_at = datetime.now(timezone.utc) - timedelta(hours=2)
    await db_session.commit()
    resumed = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert resumed.json()["slots"][0]["usage_route_proof"]
