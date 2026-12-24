"""Vertical contract checks for the provider-neutral Edge bridge."""

import math
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem, PhysicalPrinterConnector
from app.models.preset_usage_event import PresetUsageEvent
from app.models.print_job import PrintJob
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_observation import (
    MaterialSlotObservation,
    PhysicalPrinterStatusObservation,
)
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState


@pytest.mark.asyncio
async def test_one_bambu_system_keeps_independent_orca_and_edge_connectors(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_response = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Shared Bambu P2S"},
    )
    printer_id = printer_response.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "AMS",
            "kind": "mmu",
            "provider": "bambu",
            "capabilities": ["read", "write", "presence"],
            "slot_count": 4,
        },
    )
    system_id = system_response.json()["material_systems"][0]["id"]

    async def pair(
        transport: str, capabilities: list[str], suffix: str, *, expired: bool = False
    ) -> None:
        pairing = await auth_client.post(
            f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
            params={"transport": transport},
        )
        payload = {
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "bambu",
            "transport": transport,
            "source_instance_id": f"bambu-source-{suffix}-0001",
            "plugin_version": "0.1.0-test",
            "capabilities": capabilities,
        }
        if transport == "edge_agent":
            payload["node_instance_id"] = "bambu-edge-node-0001"
        if expired:
            credential = await db_session.scalar(select(PrinterBridgeCredential))
            credential.pairing_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await db_session.commit()
        response = await auth_client.post("/api/v1/printer-bridge/pair", json=payload)
        assert response.status_code == (401 if expired else 200)

    await pair("orca_plugin_lan", ["read", "presence"], "orca", expired=True)
    await pair("orca_plugin_lan", ["read", "presence"], "orca")
    await pair("edge_agent", ["read"], "edge")

    connectors = (await db_session.scalars(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.material_system_id == system_id,
        )
    )).all()
    assert {(item.provider, item.transport) for item in connectors} == {
        ("bambu", "orca_plugin_lan"),
        ("bambu", "edge_agent"),
    }
    assert all(item.active for item in connectors)
    system = await db_session.get(MaterialSystem, system_id)
    await db_session.refresh(system)
    assert system.capabilities == ["presence", "read"]

    revoked = await auth_client.delete(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}",
        params={"transport": "orca_plugin_lan"},
    )
    assert revoked.status_code == 204
    await db_session.refresh(system)
    # What only OrcaSlicer provided is gone; Edge still reads the printer.
    assert system.capabilities == ["read"]
    edge = next(item for item in connectors if item.transport == "edge_agent")
    await db_session.refresh(edge)
    assert edge.active is True


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_first", ["edge", "native"])
async def test_moonraker_edge_and_native_octoprint_revokes_are_independent(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
    revoke_first: str,
) -> None:
    printer_response = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Shared Moonraker printer"},
    )
    assert printer_response.status_code == 201, printer_response.text
    printer_id = printer_response.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Direct feed",
            "kind": "direct_feed",
            "provider": "moonraker",
            "slot_count": 1,
        },
    )
    assert system_response.status_code == 201, system_response.text
    system = system_response.json()["material_systems"][0]
    system_id = system["id"]

    spool = UserSpool(
        user_id=auth_user.id,
        state=UserSpoolState.shelf,
        source="manual",
        initial_weight_g=1000,
        used_weight_g=0,
    )
    db_session.add(spool)
    await db_session.commit()

    edge_code = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    assert edge_code.status_code == 200, edge_code.text
    source_instance_id = "moonraker-edge-coexistence"
    edge_pair = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": edge_code.json()["pairing_code"],
            "provider": "moonraker",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "node_instance_id": "moonraker-edge-node",
            "plugin_version": "0.1.0-test",
            "capabilities": ["read", "presence"],
        },
    )
    assert edge_pair.status_code == 200, edge_pair.text
    edge_headers = {
        "X-FilamentHub-Bridge-Token": edge_pair.json()["bridge_token"]
    }
    edge_snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=edge_headers,
        json={
            "material_system_id": system_id,
            "provider": "moonraker",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "sequence": 1,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "capabilities": ["read", "presence"],
            "slot_topology_complete": True,
            "slots": [
                {
                    "provider_index": 0,
                    "kind": "external",
                    "present": True,
                }
            ],
        },
    )
    assert edge_snapshot.status_code == 200, edge_snapshot.text

    printer = (await auth_client.get(f"/api/v1/physical-printers/{printer_id}")).json()
    slot = printer["material_systems"][0]["slots"][0]
    assignment = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{slot['id']}",
        json={
            "expected_revision": slot["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": spool.id,
        },
    )
    assert assignment.status_code == 200, assignment.text

    native_code = await auth_client.post(
        f"/api/v1/octoprint-bridge/connections/{printer_id}/{system_id}/pairing-code"
    )
    assert native_code.status_code == 200, native_code.text
    native_pair = await auth_client.post(
        "/api/v1/octoprint-bridge/pair",
        json={
            "pairing_code": native_code.json()["pairing_code"],
            "instance_id": "octoprint-moonraker-coexistence",
            "plugin_version": "0.1.0-test",
            "octoprint_version": "1.11.8",
            "capabilities": ["read", "write"],
        },
    )
    assert native_pair.status_code == 200, native_pair.text
    native_headers = {
        "X-FilamentHub-Bridge-Token": native_pair.json()["bridge_token"]
    }

    combined = (await auth_client.get(f"/api/v1/physical-printers/{printer_id}")).json()
    assert combined["material_systems"][0]["provider"] == "moonraker"
    combined_slot = combined["material_systems"][0]["slots"][0]
    assert combined_slot["assignment"]["spool_id"] == spool.id
    assert {
        (item["provider"], item["transport"])
        for item in combined["connectors"]
        if item["active"]
    } == {
        ("moonraker", "edge_agent"),
        ("octoprint", "bridge_https"),
    }
    authorities = [item for item in combined["connectors"] if item["topology_authority"]]
    assert len(authorities) == 1
    assert (authorities[0]["provider"], authorities[0]["transport"]) == (
        "moonraker",
        "edge_agent",
    )
    native_snapshot = await auth_client.get(
        "/api/v1/octoprint-bridge/snapshot",
        headers=native_headers,
    )
    assert native_snapshot.status_code == 200, native_snapshot.text
    assert native_snapshot.json()["slots"][0]["spool"]["id"] == spool.id

    if revoke_first == "edge":
        first_revoke = await auth_client.delete(
            f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}",
            params={"transport": "edge_agent"},
        )
        assert first_revoke.status_code == 204, first_revoke.text
        assert (
            await auth_client.get(
                "/api/v1/octoprint-bridge/snapshot",
                headers=native_headers,
            )
        ).status_code == 200
    else:
        first_revoke = await auth_client.delete(
            f"/api/v1/octoprint-bridge/connections/{printer_id}/{system_id}"
        )
        assert first_revoke.status_code == 204, first_revoke.text
        assert (
            await auth_client.get(
                "/api/v1/printer-bridge/snapshot",
                headers=edge_headers,
            )
        ).status_code == 200

    surviving = (await auth_client.get(f"/api/v1/physical-printers/{printer_id}")).json()
    assert surviving["material_systems"][0]["provider"] == "moonraker"
    assert surviving["material_systems"][0]["slots"][0]["assignment"]["spool_id"] == spool.id

    if revoke_first == "edge":
        second_revoke = await auth_client.delete(
            f"/api/v1/octoprint-bridge/connections/{printer_id}/{system_id}"
        )
        assert second_revoke.status_code == 204, second_revoke.text
    else:
        second_revoke = await auth_client.delete(
            f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}",
            params={"transport": "edge_agent"},
        )
        assert second_revoke.status_code == 204, second_revoke.text

    assert (
        await auth_client.get(
            "/api/v1/printer-bridge/snapshot",
            headers=edge_headers,
        )
    ).status_code == 401
    assert (
        await auth_client.get(
            "/api/v1/octoprint-bridge/snapshot",
            headers=native_headers,
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_unpaired_connectors_never_contribute_system_capabilities(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    printer_response = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Pending Bambu Edge"},
    )
    printer_id = printer_response.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "AMS",
            "kind": "mmu",
            "provider": "bambu",
            "capabilities": ["read", "presence"],
            "slot_count": 4,
        },
    )
    system_id = system_response.json()["material_systems"][0]["id"]
    orca_code = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "orca_plugin_lan"},
    )
    fresh_pending = await auth_client.get(f"/api/v1/physical-printers/{printer_id}")
    assert fresh_pending.json()["material_systems"][0]["capabilities"] == []
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": orca_code.json()["pairing_code"],
            "provider": "bambu",
            "transport": "orca_plugin_lan",
            "source_instance_id": "bambu-pending-orca-0001",
            "plugin_version": "0.1.0-test",
            "capabilities": ["read", "presence"],
        },
    )
    assert paired.status_code == 200

    pending_edge = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    assert pending_edge.status_code == 200
    pending_status = await auth_client.get(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}",
        params={"transport": "edge_agent"},
    )
    assert pending_status.status_code == 200
    assert pending_status.json()["paired"] is False
    revoked = await auth_client.delete(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}",
        params={"transport": "orca_plugin_lan"},
    )
    assert revoked.status_code == 204

    credentials = (await db_session.scalars(
        select(PrinterBridgeCredential)
        .join(PhysicalPrinterConnector)
        .where(PhysicalPrinterConnector.material_system_id == system_id)
    )).all()
    assert sum(
        credential.token_hash is not None and credential.revoked_at is None
        for credential in credentials
    ) == 0
    system = await db_session.get(MaterialSystem, system_id)
    await db_session.refresh(system)
    assert system.capabilities == []
    printer = await auth_client.get(f"/api/v1/physical-printers/{printer_id}")
    assert printer.json()["material_systems"][0]["capabilities"] == []


@pytest.mark.asyncio
async def test_edge_usage_batches_ack_replay_order_and_atomic_ledger_application(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printer = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Edge usage printer"},
    )
    printer_id = printer.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Edge feed",
            "kind": "mmu",
            "provider": "happy_hare",
            "capabilities": ["read", "presence", "consumption"],
            "slot_count": 1,
        },
    )
    system = system_response.json()["material_systems"][0]
    system_id = system["id"]
    slot = system["slots"][0]
    assigned_spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.shelf,
        source="manual",
    )
    other_spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.shelf,
        source="manual",
    )
    db_session.add_all([assigned_spool, other_spool])
    await db_session.commit()
    await db_session.refresh(assigned_spool)
    await db_session.refresh(other_spool)
    assigned = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{slot['id']}",
        json={
            "expected_revision": slot["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": assigned_spool.id,
        },
    )
    assert assigned.status_code == 200

    source_instance_id = "edge-usage-instance-0001"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
            "capabilities": ["read", "presence"],
        },
    )
    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}
    context = {
        "material_system_id": system_id,
        "provider": "happy_hare",
        "transport": "edge_agent",
        "source_instance_id": source_instance_id,
    }
    observed_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    checkpoint = {
        "event_id": f"{source_instance_id}:1:1",
        "job_id": f"{source_instance_id}:job-1",
        "event_type": "checkpoint",
        "reasons": ["periodic"],
        "file_name": "edge-part.gcode",
        "observed_at": observed_at,
        "items": [
            {
                "slot_index": 0,
                "spool_id": assigned_spool.id,
                "used_length_mm": 1000,
            }
        ],
    }
    first_payload = {**context, "sequence": 1, "events": [checkpoint]}
    unsupported = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=first_payload,
    )
    assert unsupported.status_code == 409
    assert unsupported.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_CAPABILITY_REQUIRED",
        "params": {"capability": "consumption"},
    }
    capability_update = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            **context,
            "observed_at": observed_at,
            "capabilities": ["read", "presence", "consumption"],
        },
    )
    assert capability_update.status_code == 200

    first = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=first_payload,
    )
    assert first.status_code == 200
    assert first.json()["ack_sequence"] == 1
    assert first.json()["deduplicated"] is False
    assert first.json()["events"][0]["deduplicated"] is False
    expected_weight = 1000.0 * math.pi * (1.75 / 2.0) ** 2 / 1000.0 * 1.24
    assert first.json()["events"][0]["consumed_weight_g"] == pytest.approx(expected_weight)

    replay = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=first_payload,
    )
    assert replay.status_code == 200
    assert replay.json()["deduplicated"] is True

    capability_removed = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            **context,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "capabilities": ["read", "presence"],
        },
    )
    assert capability_removed.status_code == 200
    replay_without_capability = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=first_payload,
    )
    assert replay_without_capability.status_code == 409
    assert replay_without_capability.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_CAPABILITY_REQUIRED",
        "params": {"capability": "consumption"},
    }
    capability_restored = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            **context,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "capabilities": ["read", "presence", "consumption"],
        },
    )
    assert capability_restored.status_code == 200

    conflicting_payload = {
        **first_payload,
        "events": [
            {
                **checkpoint,
                "items": [
                    {
                        "slot_index": 0,
                        "spool_id": assigned_spool.id,
                        "used_length_mm": 500,
                    }
                ],
            }
        ],
    }
    conflict = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json=conflicting_payload,
    )
    assert conflict.status_code == 409
    # A helper that lost its books offers an old number with other contents.
    # It is told where the numbering stands, or it could never get past it.
    assert conflict.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_BATCH_CONFLICT",
        "params": {"expected_sequence": 2},
    }

    gap = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={**context, "sequence": 3, "events": [{**checkpoint, "event_id": "gap-event"}]},
    )
    assert gap.status_code == 409
    assert gap.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER",
        "params": {"expected_sequence": 2},
    }

    duplicate_event = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={**context, "sequence": 2, "events": [checkpoint]},
    )
    assert duplicate_event.status_code == 200
    assert duplicate_event.json()["events"][0]["deduplicated"] is True

    terminal = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={
            **context,
            "sequence": 3,
            "events": [
                {
                    "event_id": f"{source_instance_id}:3:1",
                    "job_id": f"{source_instance_id}:job-1",
                    "event_type": "terminal",
                    "reasons": ["terminal"],
                    "outcome": "completed",
                    "file_name": "edge-part.gcode",
                    "observed_at": observed_at,
                    "items": [],
                }
            ],
        },
    )
    assert terminal.status_code == 200

    partially_invalid = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={
            **context,
            "sequence": 4,
            "events": [
                {
                    "event_id": f"{source_instance_id}:4:1",
                    "job_id": f"{source_instance_id}:job-2",
                    "event_type": "checkpoint",
                    "items": [
                        {
                            "slot_index": 0,
                            "spool_id": assigned_spool.id,
                            "used_length_mm": 100,
                        }
                    ],
                },
                {
                    "event_id": f"{source_instance_id}:4:2",
                    "job_id": f"{source_instance_id}:job-3",
                    "event_type": "checkpoint",
                    "items": [
                        {
                            "slot_index": 0,
                            "spool_id": other_spool.id,
                            "used_length_mm": 100,
                        }
                    ],
                },
            ],
        },
    )
    assert partially_invalid.status_code == 409
    assert partially_invalid.json()["detail"]["code"] == "ERR_MATERIAL_ASSIGNMENT_CONFLICT"
    await db_session.refresh(assigned_spool)
    await db_session.refresh(other_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight)
    assert other_spool.used_weight_g == 0

    valid_sequence_four = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={
            **context,
            "sequence": 4,
            "events": [
                {
                    "event_id": f"{source_instance_id}:4:1",
                    "job_id": f"{source_instance_id}:job-2",
                    "event_type": "checkpoint",
                    "items": [
                        {
                            "slot_index": 0,
                            "spool_id": assigned_spool.id,
                            "used_length_mm": 100,
                        }
                    ],
                }
            ],
        },
    )
    assert valid_sequence_four.status_code == 200
    await db_session.refresh(assigned_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.1)

    jobs = list((await db_session.execute(select(PrintJob))).scalars())
    usage_events = list((await db_session.execute(select(PresetUsageEvent))).scalars())
    receipts = list((await db_session.execute(select(PrinterBridgeReceipt))).scalars())
    assert sorted(job.status.value for job in jobs) == ["completed", "printing"]
    assert len(usage_events) == 2
    assert len([row for row in receipts if row.receipt_kind == "usage_batch"]) == 4
    assert len([row for row in receipts if row.receipt_kind == "usage_event"]) == 3

    async def deliver(sequence, *events):
        return await auth_client.post(
            "/api/v1/printer-bridge/usage-batches",
            headers=headers,
            json={**context, "sequence": sequence, "events": list(events)},
        )

    legacy_event = checkpoint
    next_observed = (datetime.fromisoformat(observed_at) + timedelta(seconds=1)).isoformat()
    new_job = {
        **legacy_event,
        "job_id": f"{source_instance_id}:another-job",
        "started_at": next_observed,
        "observed_at": next_observed,
        "items": [{"slot_index": 0, "spool_id": assigned_spool.id, "used_length_mm": 100}],
    }
    sibling = {**new_job, "event_id": "sibling", "job_id": "independent-job"}
    collision = await deliver(5, sibling, new_job)
    assert collision.status_code == 409
    assert collision.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_EVENT_CONFLICT",
        "params": {"event_id": legacy_event["event_id"], "retry_with_new_event_id": True},
    }
    await db_session.refresh(assigned_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.1)

    renamed = {**new_job, "event_id": "edge-recovered-unique-job"}
    accepted = await deliver(5, sibling, renamed)
    assert accepted.status_code == 200
    assert not any(item["deduplicated"] for item in accepted.json()["events"])
    replay = await deliver(5, sibling, renamed)
    assert replay.status_code == 200 and replay.json()["deduplicated"] is True
    await db_session.refresh(assigned_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.3)

    ambiguous = await deliver(6, {**legacy_event, "observed_at": next_observed})
    assert ambiguous.status_code == 409
    assert ambiguous.json()["detail"] == {
        "code": "ERR_PRINTER_BRIDGE_EVENT_CONFLICT",
        "params": {"event_id": legacy_event["event_id"], "retry_with_new_event_id": False},
    }

    recorded = {
        **new_job,
        "event_id": f"{source_instance_id}:6:1",
        "job_id": "ordered-v2-job",
        "contract_version": 2,
        "segment_sequence": 1,
        "observed_at": observed_at,
    }
    assert (await deliver(6, recorded)).status_code == 200
    duplicate = await deliver(7, recorded)
    assert duplicate.status_code == 200 and duplicate.json()["events"][0]["deduplicated"] is True
    timestamp_only = await deliver(8, {**recorded, "observed_at": next_observed})
    assert timestamp_only.status_code == 200
    assert timestamp_only.json()["events"][0]["deduplicated"] is True

    replay_conflict = await deliver(
        9, {**recorded, "event_id": "different-id", "items": [
            {**recorded["items"][0], "used_length_mm": 300},
        ]},
    )
    assert replay_conflict.status_code == 409
    assert replay_conflict.json()["detail"] == {
        "code": "ERR_PRINT_JOB_REPLAY_CONFLICT",
        "params": {"expected_sequence": 2, "event_id": "different-id"},
    }
    await db_session.refresh(assigned_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.4)

    edge = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.source_instance_id == source_instance_id
        )
    )
    edge.usage_authority = False
    await db_session.flush()
    previous_authority = PhysicalPrinterConnector(
        user_id=edge.user_id,
        physical_printer_id=printer_id,
        material_system_id=system_id,
        provider="happy_hare",
        transport="orca_plugin_lan",
        usage_authority=True,
        last_seen_at=datetime.now(timezone.utc),
    )
    db_session.add(previous_authority)
    await db_session.commit()

    ignored_legacy = {
        **new_job,
        "event_id": f"{source_instance_id}:9:1",
        "job_id": "ignored-old",
        "contract_version": 2,
        "segment_sequence": 1,
    }
    ignored_current = {**new_job, "event_id": "edge-ignored-current", "job_id": "ignored-current"}
    ignored_direct = {
        **ignored_legacy, "event_id": f"{source_instance_id}:9:3", "job_id": "direct-successor",
    }
    ignored_terminal = {
        **ignored_legacy,
        "event_id": f"{source_instance_id}:9:4",
        "job_id": "terminal-predecessor",
        "event_type": "terminal",
        "outcome": "completed",
    }
    historical = [ignored_legacy, ignored_direct, ignored_terminal]
    all_ignored = [*historical, ignored_current]
    ignored = await deliver(9, *all_ignored)
    assert ignored.status_code == 200
    assert all(item["consumed_weight_g"] == 0 for item in ignored.json()["events"])
    assert (await deliver(10, ignored_current)).status_code == 200
    monkeypatch.setattr("app.services.printer_usage_service.LEGACY_EDGE_BATCH_PAGE_SIZE", 1)
    receipts = (await db_session.scalars(
        select(PrinterBridgeReceipt).where(
            PrinterBridgeReceipt.connector_id == edge.id,
            PrinterBridgeReceipt.receipt_kind == "usage_event",
            PrinterBridgeReceipt.receipt_id.in_([event["event_id"] for event in all_ignored]),
        )
    )).all()
    assert {receipt.receipt_id for receipt in receipts} == {event["event_id"] for event in all_ignored}
    # Pre-fix servers kept only the batch receipt for ignored events.
    for receipt in receipts:
        if receipt.receipt_id != ignored_current["event_id"]:
            await db_session.delete(receipt)
    previous_authority.active = False
    await db_session.commit()

    unique = {
        **ignored_legacy,
        "event_id": "edge-new-after-takeover",
        "segment_sequence": 2,
        "observed_at": (datetime.fromisoformat(next_observed) + timedelta(seconds=1)).isoformat(),
    }
    after_terminal = await deliver(11, {**unique, "job_id": ignored_terminal["job_id"]})
    assert after_terminal.status_code == 409
    assert after_terminal.json()["detail"]["code"] == "ERR_PRINT_JOB_REPLAY_CONFLICT"

    direct = {**unique, "event_id": "edge-direct-successor", "job_id": ignored_direct["job_id"]}
    direct_ack = await deliver(11, direct)
    assert direct_ack.status_code == 200, direct_ack.text
    assert direct_ack.json()["events"][0]["consumed_weight_g"] == pytest.approx(expected_weight * 0.1)
    await db_session.refresh(assigned_spool)
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.5)

    occupied = await deliver(9, ignored_legacy, ignored_current, unique)
    assert occupied.status_code == 409
    assert occupied.json()["detail"]["params"]["expected_sequence"] == 12
    replay_after_takeover = await deliver(12, ignored_legacy, ignored_current, unique)
    assert replay_after_takeover.status_code == 200
    event_results = replay_after_takeover.json()["events"]
    assert [item["deduplicated"] for item in event_results] == [True, True, False]
    assert [item["consumed_weight_g"] for item in event_results] == pytest.approx([
        0, 0, expected_weight * 0.1,
    ])
    await db_session.refresh(edge)
    await db_session.refresh(assigned_spool)
    assert edge.usage_authority is True
    assert assigned_spool.used_weight_g == pytest.approx(expected_weight * 1.6)


@pytest.mark.asyncio
async def test_edge_sync_keeps_desired_assignment_separate_from_observation(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    from app.models.preset import Preset
    from app.models.preset_gate_state import PresetGateState
    from app.models.spool_tag import SpoolTag
    from app.models.user_printer_device import UserPrinterDevice
    from app.services.spool_compat_resource_service import create_import_ref

    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Workshop Voron"},
    )
    assert created.status_code == 201
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Happy Hare",
            "kind": "mmu",
            "provider": "happy_hare",
            "capabilities": ["read", "presence", "spool_identity"],
            "slot_count": 2,
        },
    )
    assert system_response.status_code == 201
    system = system_response.json()["material_systems"][0]
    system_id = system["id"]
    first_slot = min(system["slots"], key=lambda item: item["provider_index"])

    spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=1000,
        used_weight_g=125,
        state=UserSpoolState.shelf,
        source="manual",
    )
    db_session.add(spool)
    await db_session.commit()
    await db_session.refresh(spool)

    material_ref = await create_import_ref(
        db_session, user_id=auth_user.id, kind="filament",
        payload={"name": "Imported silk", "material": "PLA-SILK", "color_hex": "DDAABB",
                 "settings_extruder_temp": 218, "settings_bed_temp": 58},
        source_namespace="refresh-test", external_id="silk",
    )
    spool.compat_filament_ref_id = material_ref.id
    device = await db_session.get(UserPrinterDevice, printer_id)
    device.api_key = "refresh-inventory-key"
    device.printer_hostname = "workshop-voron"
    db_session.add(SpoolTag(user_id=auth_user.id, spool_id=spool.id, uid="04AABBCC",
                            technology="nfc", source="manual"))
    await db_session.commit()

    assigned = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{first_slot['id']}",
        json={
            "expected_revision": first_slot["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": spool.id,
        },
    )
    assert assigned.status_code == 200

    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    assert pairing.status_code == 200
    source_instance_id = "edge-fixture-instance-0001"
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
            "capabilities": ["read", "presence", "spool_identity", "admin"],
        },
    )
    assert paired.status_code == 200
    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}

    desired = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert desired.status_code == 200
    assert desired.headers["etag"] == f'"{desired.json()["revision"]}"'
    desired_slot = next(item for item in desired.json()["slots"] if item["index"] == 0)
    assert desired_slot["spool"]["id"] == spool.id
    assert desired_slot["spool"]["remaining_weight_g"] == 875
    refresh = desired.json()["happy_hare_refresh"]
    assert refresh["printer_hostname"] == "workshop-voron"
    assert refresh["physical_printer_id"] == printer_id
    assert refresh["material_system_id"] == system_id
    assert refresh["gates"][0] == {
        "index": 0, "spool_id": spool.id, "name": "Imported silk", "material": "PLA-SILK",
        "color": "ddaabb", "vendor": "", "temperature": 218, "initial_weight": 1000,
        "rfids": "04AABBCC",
    }
    assert refresh["gates"][1]["spool_id"] == -1

    unchanged = await auth_client.get(
        "/api/v1/printer-bridge/snapshot",
        headers={**headers, "If-None-Match": desired.headers["etag"]},
    )
    assert unchanged.status_code == 304

    spool.used_weight_g = 130
    await db_session.commit()
    consumed = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert consumed.json()["revision"] != desired.json()["revision"]
    assert consumed.json()["happy_hare_refresh"]["revision"] == refresh["revision"]
    preset = Preset(user_id=auth_user.id, name="Gate temperature", extruder_temp=230, bed_temp=65)
    db_session.add(preset)
    await db_session.flush()
    gate = await db_session.scalar(select(PresetGateState).where(
        PresetGateState.device_id == printer_id, PresetGateState.gate_index == 0,
    ))
    gate.preset_id = preset.id
    await db_session.commit()
    changed_preset = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    assert changed_preset.json()["happy_hare_refresh"]["gates"][0]["temperature"] == 230
    assert changed_preset.json()["happy_hare_refresh"]["revision"] != refresh["revision"]
    material_ref.latest_payload = {**material_ref.latest_payload, "name": "Imported amber",
                                   "color_hex": "#FFAABBCC"}
    spool.initial_weight_g = 1001.4999
    db_session.add(SpoolTag(user_id=auth_user.id, spool_id=spool.id, uid="02AABBCC",
                            technology="nfc", source="manual"))
    await db_session.commit()
    changed_material = await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)
    latest_gate = changed_material.json()["happy_hare_refresh"]["gates"][0]
    assert latest_gate["name"] == "Imported amber"
    assert latest_gate["color"] == "ffaabbcc"
    assert latest_gate["initial_weight"] == 1002  # Native payload rounds to 3 dp first.
    assert latest_gate["rfids"] == "02AABBCC,04AABBCC"

    observed = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            # Moonraker cannot reach the site through its [spoolman] section.
            "printer": {"state": "idle", "spoolman_connected": False},
            "slots": [
                {
                    "provider_index": 0,
                    "present": True,
                    "active_feed": True,
                    "material": "PETG",
                    "color_hex": "3366cc",
                }
            ],
            "slot_topology_complete": True,
        },
    )
    assert observed.status_code == 200
    assert observed.json()["accepted"] is True

    assignment = await db_session.scalar(
        select(MaterialSlotAssignment).where(
            MaterialSlotAssignment.material_slot_id == first_slot["id"]
        )
    )
    assert assignment is not None
    assert assignment.spool_id == spool.id
    observation = await db_session.scalar(
        select(MaterialSlotObservation).where(
            MaterialSlotObservation.material_slot_id == first_slot["id"]
        )
    )
    assert observation is not None
    assert observation.source == "happy_hare_edge"
    assert observation.material == "PETG"
    assert observation.color_hex == "3366CC"
    status = await db_session.scalar(select(PhysicalPrinterStatusObservation))
    assert status is not None and status.spoolman_connected is False

    heartbeat = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "capabilities": ["read", "presence", "spool_identity", "admin"],
        },
    )
    assert heartbeat.status_code == 200

    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None
    assert connector.capabilities == ["presence", "read", "spool_identity"]
    slot = await db_session.get(MaterialSlot, first_slot["id"])
    assert slot is not None and slot.assignment_revision == 1


@pytest.mark.asyncio
async def test_edge_token_rejects_provider_or_transport_confusion(
    auth_client: AsyncClient,
) -> None:
    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Edge auth boundary"},
    )
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Happy Hare",
            "kind": "mmu",
            "provider": "happy_hare",
            "slot_count": 1,
        },
    )
    system_id = system_response.json()["material_systems"][0]["id"]
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    source_instance_id = "edge-fixture-instance-0002"
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
        },
    )
    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}

    confused = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "bambu",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert confused.status_code == 401
    assert confused.json()["detail"]["code"] == "ERR_PRINTER_BRIDGE_UNAUTHORIZED"


@pytest.mark.asyncio
async def test_edge_rotation_preserves_binding_and_owner_can_revoke(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    first_printer = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Edge credential owner"},
    )
    first_printer_id = first_printer.json()["id"]
    first_system_response = await auth_client.post(
        f"/api/v1/physical-printers/{first_printer_id}/material-systems",
        json={
            "name": "First feed",
            "kind": "single",
            "provider": "happy_hare",
            "slot_count": 1,
        },
    )
    first_system_id = first_system_response.json()["material_systems"][0]["id"]
    source_instance_id = "edge-credential-instance-0001"
    first_code = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{first_printer_id}/{first_system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    first_pair = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": first_code.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
        },
    )
    first_headers = {
        "X-FilamentHub-Bridge-Token": first_pair.json()["bridge_token"]
    }

    rotation_code = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{first_printer_id}/{first_system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    rotated = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": rotation_code.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
            "previous_physical_printer_id": first_printer_id,
            "previous_material_system_id": first_system_id,
        },
    )
    assert rotated.status_code == 200
    credential = await db_session.scalar(
        select(PrinterBridgeCredential).join(
            PhysicalPrinterConnector,
            PhysicalPrinterConnector.id == PrinterBridgeCredential.connector_id,
        ).where(
            PhysicalPrinterConnector.physical_printer_id == first_printer_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert credential is not None
    assert credential.credential_generation == 2
    assert credential.rotated_at is not None
    rejected_old_token = await auth_client.get(
        "/api/v1/printer-bridge/snapshot",
        headers=first_headers,
    )
    assert rejected_old_token.status_code == 401

    second_printer = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Wrong rebind target"},
    )
    second_printer_id = second_printer.json()["id"]
    second_system_response = await auth_client.post(
        f"/api/v1/physical-printers/{second_printer_id}/material-systems",
        json={
            "name": "Second feed",
            "kind": "single",
            "provider": "happy_hare",
            "slot_count": 1,
        },
    )
    second_system_id = second_system_response.json()["material_systems"][0]["id"]
    second_code = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{second_printer_id}/{second_system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    accidental_rebind = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": second_code.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
            "previous_physical_printer_id": first_printer_id,
            "previous_material_system_id": first_system_id,
        },
    )
    assert accidental_rebind.status_code == 409
    assert accidental_rebind.json()["detail"]["code"] == "ERR_PRINTER_BRIDGE_PAIRING_INVALID"

    revoked = await auth_client.delete(
        f"/api/v1/printer-bridge/connections/{first_printer_id}/{first_system_id}",
        params={"transport": "edge_agent"},
    )
    assert revoked.status_code == 204
    revoked_again = await auth_client.delete(
        f"/api/v1/printer-bridge/connections/{first_printer_id}/{first_system_id}",
        params={"transport": "edge_agent"},
    )
    assert revoked_again.status_code == 204
    rejected_rotated_token = await auth_client.get(
        "/api/v1/printer-bridge/snapshot",
        headers={"X-FilamentHub-Bridge-Token": rotated.json()["bridge_token"]},
    )
    assert rejected_rotated_token.status_code == 401


@pytest.mark.asyncio
async def test_edge_sequence_orders_snapshots_independently_from_clock_and_liveness(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Edge ordering boundary"},
    )
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Happy Hare",
            "kind": "mmu",
            "provider": "happy_hare",
            "slot_count": 1,
        },
    )
    system_id = system_response.json()["material_systems"][0]["id"]
    source_instance_id = "edge-ordering-instance-0001"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
        },
    )
    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}
    context = {
        "material_system_id": system_id,
        "provider": "happy_hare",
        "transport": "edge_agent",
        "source_instance_id": source_instance_id,
    }

    heartbeat = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            **context,
            "observed_at": "2099-01-01T00:00:00+00:00",
        },
    )
    assert heartbeat.status_code == 200

    first = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            **context,
            "sequence": 2,
            "observed_at": "2020-01-01T00:00:00+00:00",
            "printer": {"state": "printing"},
        },
    )
    assert first.status_code == 200
    assert first.json()["accepted"] is True

    out_of_order = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            **context,
            "sequence": 1,
            "observed_at": "2021-01-01T00:00:00+00:00",
            "printer": {"state": "failed"},
        },
    )
    assert out_of_order.status_code == 200
    assert out_of_order.json()["accepted"] is False
    assert out_of_order.json()["stale"] is True
    # A stale answer names the server's sequence so the helper can move past it.
    assert out_of_order.json()["last_sequence"] == 2

    clock_moved_back = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            **context,
            "sequence": 3,
            "observed_at": "2019-01-01T00:00:00+00:00",
            # A printer waiting for the person at its screen.
            "printer": {"state": "attention"},
        },
    )
    assert clock_moved_back.status_code == 200
    assert clock_moved_back.json()["accepted"] is True

    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.physical_printer_id == printer_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None
    await db_session.refresh(connector)
    assert connector.last_snapshot_sequence == 3
    assert connector.last_snapshot_source_instance_id == source_instance_id
    assert connector.last_observation_at.replace(tzinfo=None) == datetime(2020, 1, 1)
    assert connector.last_seen_at is not None
    assert connector.last_seen_at > connector.last_observation_at
    observation = await db_session.scalar(
        select(PhysicalPrinterStatusObservation).where(
            PhysicalPrinterStatusObservation.connector_id == connector.id
        )
    )
    assert observation is not None
    assert observation.state == "attention"
    assert observation.observed_at.replace(tzinfo=None) == datetime(2019, 1, 1)

    next_source = "edge-ordering-instance-0002"
    replacement_pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    replacement = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": replacement_pairing.json()["pairing_code"],
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": next_source,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
        },
    )
    restarted = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers={"X-FilamentHub-Bridge-Token": replacement.json()["bridge_token"]},
        json={
            **context,
            "source_instance_id": next_source,
            "sequence": 1,
            "observed_at": "2018-01-01T00:00:00+00:00",
            "printer": {"state": "idle"},
        },
    )
    assert restarted.status_code == 200
    assert restarted.json()["accepted"] is True
    await db_session.refresh(connector)
    assert connector.last_snapshot_sequence == 1
    assert connector.last_snapshot_source_instance_id == next_source


@pytest.mark.asyncio
async def test_legacy_edge_snapshot_uses_observation_watermark_not_heartbeat(
    auth_client: AsyncClient,
) -> None:
    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Legacy Edge ordering"},
    )
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={"name": "Legacy feed", "provider": "legacy", "slot_count": 1},
    )
    system_id = system_response.json()["material_systems"][0]["id"]
    source_instance_id = "legacy-edge-instance-0001"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "legacy",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-test-000001",
        },
    )
    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}
    context = {
        "material_system_id": system_id,
        "provider": "legacy",
        "transport": "edge_agent",
        "source_instance_id": source_instance_id,
    }
    heartbeat = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={**context, "observed_at": "2099-01-01T00:00:00+00:00"},
    )
    assert heartbeat.status_code == 200

    first = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            **context,
            "observed_at": "2020-01-01T00:00:00+00:00",
            "printer": {"state": "idle"},
        },
    )
    older = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            **context,
            "observed_at": "2019-01-01T00:00:00+00:00",
            "printer": {"state": "failed"},
        },
    )
    assert first.json()["accepted"] is True
    assert older.json()["stale"] is True


@pytest.mark.asyncio
async def test_flashforge_edge_reports_station_slots_and_estimated_usage(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Creator 5 Pro"},
    )
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Material station",
            "provider": "flashforge",
            "kind": "mmu",
            "slots": [{"provider_index": index, "kind": "slot"} for index in range(4)],
        },
    )
    assert system_response.status_code in {200, 201}, system_response.text
    system_id = system_response.json()["material_systems"][0]["id"]
    first_slot = system_response.json()["material_systems"][0]["slots"][0]
    spool = UserSpool(
        user_id=auth_user.id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.shelf,
        source="manual",
    )
    db_session.add(spool)
    await db_session.commit()
    await db_session.refresh(spool)
    assigned = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{first_slot['id']}",
        json={
            "expected_revision": first_slot["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": spool.id,
        },
    )
    assert assigned.status_code == 200, assigned.text
    source_instance_id = "flashforge-edge-instance-01"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "flashforge",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-flashforge-01",
            # The printer cannot tell one spool from another: that claim is trimmed.
            "capabilities": ["read", "presence", "consumption", "spool_identity"],
        },
    )
    assert paired.status_code == 200, paired.text
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None
    assert connector.provider == "flashforge"
    assert sorted(connector.capabilities) == ["consumption", "presence", "read"]

    headers = {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}
    snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "flashforge",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "capabilities": ["read", "presence", "consumption"],
            "sequence": 1,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "printer": {"state": "printing", "job_name": "bracket.3mf", "progress_percent": 42},
            "slots": [
                {"provider_index": 0, "label": "Slot 1", "kind": "slot", "present": True,
                 "material": "PLA", "color_hex": "4CAAF8"},
                {"provider_index": 1, "label": "Slot 2", "kind": "slot", "present": True,
                 "material": "PETG", "color_hex": "FFFFFF"},
                {"provider_index": 2, "label": "Slot 3", "kind": "slot", "present": False},
                {"provider_index": 3, "label": "Slot 4", "kind": "slot", "present": None},
            ],
            "slot_topology_complete": True,
        },
    )
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["accepted"] is True

    printers = await auth_client.get("/api/v1/physical-printers")
    printer = next(item for item in printers.json() if item["id"] == printer_id)
    system = printer["material_systems"][0]
    assert system["provider"] == "flashforge"
    assert sorted(slot["provider_index"] for slot in system["slots"]) == [0, 1, 2, 3]

    # The printer measures nothing: what Edge sends is the slicer's estimate
    # scaled by progress, and it has to reach the spool marked as such.
    usage = await auth_client.post(
        "/api/v1/printer-bridge/usage-batches",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "flashforge",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "sequence": 1,
            "events": [
                {
                    "contract_version": 2,
                    "event_id": f"{source_instance_id}:job-1:1",
                    "job_id": f"{source_instance_id}:job-1",
                    "segment_sequence": 1,
                    "event_type": "terminal",
                    "reasons": ["terminal"],
                    "outcome": "completed",
                    "file_name": "bracket.3mf",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "items": [
                        {
                            "slot_index": 0,
                            "spool_id": spool.id,
                            "used_length_mm": 6170.0,
                            "evidence": "current_assignment",
                            "consumption_kind": "estimated",
                            "estimate_source": "slicer_progress",
                        }
                    ],
                }
            ],
        },
    )
    assert usage.status_code == 200, usage.text
    expected_weight = 6170.0 * math.pi * (1.75 / 2.0) ** 2 / 1000.0 * 1.24
    assert usage.json()["events"][0]["consumed_weight_g"] == pytest.approx(expected_weight)
    await db_session.refresh(spool)
    assert spool.used_weight_g == pytest.approx(expected_weight)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["sdcp", "elegoo_mqtt", "prusalink", "creality"])
async def test_lan_printers_report_through_edge(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    provider: str,
) -> None:
    created = await auth_client.post(
        "/api/v1/physical-printers",
        json={"name": "Centauri Carbon"},
    )
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "CANVAS",
            "provider": provider,
            "kind": "mmu",
            "slots": [{"provider_index": index, "kind": "slot"} for index in range(4)],
        },
    )
    assert system_response.status_code in {200, 201}, system_response.text
    system_id = system_response.json()["material_systems"][0]["id"]
    source_instance_id = f"{provider}-edge-instance-01"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": provider,
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": f"edge-node-{provider}-01",
            # Edge sends the printer nothing: a wider claim is trimmed.
            "capabilities": ["read", "presence", "consumption", "write"],
        },
    )
    assert paired.status_code == 200, paired.text
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None and connector.provider == provider
    assert sorted(connector.capabilities) == ["consumption", "presence", "read"]

    snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers={"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]},
        json={
            "material_system_id": system_id,
            "provider": provider,
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "capabilities": ["read", "presence"],
            "sequence": 1,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "printer": {"state": "printing", "job_name": "cube.gcode", "progress_percent": 42},
            "slots": [
                {"provider_index": 0, "label": "CANVAS 1 slot 1", "kind": "slot", "present": True,
                 "material": "PLA", "color_hex": "FFFFFF", "active_feed": True},
                {"provider_index": 1, "label": "CANVAS 1 slot 2", "kind": "slot", "present": True,
                 "material": "PETG", "color_hex": "1F6FB2", "active_feed": False},
                {"provider_index": 2, "label": "CANVAS 1 slot 3", "kind": "slot", "present": True,
                 "active_feed": False},
                {"provider_index": 3, "label": "CANVAS 1 slot 4", "kind": "slot", "present": False,
                 "active_feed": False},
            ],
            "slot_topology_complete": True,
        },
    )
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["accepted"] is True
    sources = set(await db_session.scalars(
        select(MaterialSlotObservation.source).where(
            MaterialSlotObservation.connector_id == connector.id
        )
    ))
    assert sources == {f"{provider}_edge"}


@pytest.mark.asyncio
async def test_anycubic_edge_reports_ace_slots_and_usage(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await auth_client.post("/api/v1/physical-printers", json={"name": "Kobra S1"})
    printer_id = created.json()["id"]
    system_response = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "ACE Pro",
            "provider": "anycubic",
            "kind": "mmu",
            "slots": [{"provider_index": index, "kind": "slot"} for index in range(4)],
        },
    )
    assert system_response.status_code in {200, 201}, system_response.text
    system_id = system_response.json()["material_systems"][0]["id"]
    source_instance_id = "anycubic-edge-instance-01"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "anycubic",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "0.1.0-test",
            "node_instance_id": "edge-node-anycubic-01",
            # The printer never names a spool: a wider claim is trimmed.
            "capabilities": ["read", "presence", "consumption", "spool_identity"],
        },
    )
    assert paired.status_code == 200, paired.text
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None and connector.provider == "anycubic"
    assert sorted(connector.capabilities) == ["consumption", "presence", "read"]

    snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers={"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]},
        json={
            "material_system_id": system_id,
            "provider": "anycubic",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "capabilities": ["read", "presence"],
            "sequence": 1,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "printer": {"state": "printing", "job_name": "bracket.gcode", "progress_percent": 37},
            "slots": [
                {"provider_index": 0, "label": "ACE 1 slot 1", "kind": "slot", "present": True,
                 "active_feed": False, "material": "PLA", "color_hex": "FFFFFF",
                 "remaining_percent": 80},
                {"provider_index": 1, "label": "ACE 1 slot 2", "kind": "slot", "present": False,
                 "active_feed": False},
                {"provider_index": 2, "label": "ACE 1 slot 3", "kind": "slot", "present": True,
                 "active_feed": True, "material": "PETG", "color_hex": "1A73E8",
                 "remaining_percent": 55},
                {"provider_index": 3, "label": "ACE 1 slot 4", "kind": "slot", "present": True,
                 "active_feed": False, "material": "PLA", "color_hex": "E63946"},
            ],
            "slot_topology_complete": True,
        },
    )
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["accepted"] is True
    sources = set(await db_session.scalars(
        select(MaterialSlotObservation.source).where(
            MaterialSlotObservation.connector_id == connector.id
        )
    ))
    assert sources == {"anycubic_edge"}
