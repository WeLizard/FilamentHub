"""A helper released before the server is deployed must still be heard.

The plugin, Edge and the OctoPrint bridge ship on their own schedule. When one
of them starts sending a field or a value this server does not know yet, the
server used to refuse the whole report (422), and the printer vanished from
the site until the next deploy. Now the unknown part is dropped and named in
the log, and everything known is still checked.
"""

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material_system import PhysicalPrinterConnector
from app.models.printer_bridge_observation import (
    MaterialSlotObservation,
    PhysicalPrinterStatusObservation,
)
from app.schemas.material_contract import PrinterBridgeSlotSnapshot
from app.schemas.printer_usage import PrinterUsageEvent


async def _paired_edge(auth_client: AsyncClient) -> tuple[int, str, str]:
    created = await auth_client.post("/api/v1/physical-printers", json={"name": "Newer helper"})
    printer_id = created.json()["id"]
    system = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "CANVAS",
            "provider": "sdcp",
            "kind": "mmu",
            "slots": [{"provider_index": index, "kind": "slot"} for index in range(2)],
        },
    )
    assert system.status_code in {200, 201}, system.text
    system_id = system.json()["material_systems"][0]["id"]
    source_instance_id = "sdcp-newer-helper-instance"
    pairing = await auth_client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code",
        params={"transport": "edge_agent"},
    )
    paired = await auth_client.post(
        "/api/v1/printer-bridge/pair",
        json={
            "pairing_code": pairing.json()["pairing_code"],
            "provider": "sdcp",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "plugin_version": "9.0.0-test",
            "node_instance_id": "edge-node-newer-helper",
            "capabilities": ["read", "presence"],
            "future_pairing_hint": "sent by a helper newer than this server",
        },
    )
    assert paired.status_code == 200, paired.text
    return system_id, source_instance_id, paired.json()["bridge_token"]


@pytest.mark.asyncio
async def test_snapshot_and_heartbeat_from_a_newer_helper_are_accepted(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    system_id, source_instance_id, token = await _paired_edge(auth_client)
    headers = {"X-FilamentHub-Bridge-Token": token}

    snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "sdcp",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "capabilities": ["read", "presence", "camera_stream"],
            "sequence": 1,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "future_snapshot_field": {"anything": 1},
            "printer": {
                "state": "levelling_bed",
                "job_name": "cube.gcode",
                "future_printer_field": 7,
            },
            "slots": [
                {"provider_index": 0, "kind": "slot", "present": True, "material": "PLA",
                 "color_hex": "1F6FB2", "future_slot_field": "matte"},
                {"provider_index": 1, "kind": "slot", "present": False},
            ],
            "slot_topology_complete": True,
        },
    )
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["accepted"] is True

    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(
            PhysicalPrinterConnector.material_system_id == system_id,
            PhysicalPrinterConnector.transport == "edge_agent",
        )
    )
    assert connector is not None
    status = await db_session.scalar(
        select(PhysicalPrinterStatusObservation).where(
            PhysicalPrinterStatusObservation.connector_id == connector.id
        )
    )
    # A state this server does not know is shown as unknown, not as a refusal.
    assert status is not None and status.state == "unknown"
    assert status.job_name == "cube.gcode"
    materials = set(await db_session.scalars(
        select(MaterialSlotObservation.material).where(
            MaterialSlotObservation.connector_id == connector.id
        )
    ))
    assert "PLA" in materials

    heartbeat = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat",
        headers=headers,
        json={
            "material_system_id": system_id,
            "provider": "sdcp",
            "transport": "edge_agent",
            "source_instance_id": source_instance_id,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "provider_reachable": False,
            "future_unreachable_reason": "timeout",
        },
    )
    assert heartbeat.status_code == 200, heartbeat.text


def test_known_fields_are_still_checked() -> None:
    # Tolerance covers what the server does not know, not bad values it does.
    with pytest.raises(ValidationError):
        PrinterBridgeSlotSnapshot(provider_index=0, color_hex="not-a-colour")
    with pytest.raises(ValidationError):
        PrinterBridgeSlotSnapshot(provider_index=5000)


def test_usage_event_from_a_newer_helper_keeps_its_amounts() -> None:
    event = PrinterUsageEvent.model_validate({
        "event_id": "job-1:1",
        "job_id": "job-1",
        "event_type": "terminal",
        "outcome": "completed",
        "reasons": ["terminal", "nozzle_swap"],
        "future_event_field": True,
        "items": [{
            "slot_index": 0,
            "spool_id": 3,
            "used_length_mm": 1200.5,
            "consumption_kind": "estimated",
            "estimate_source": "printer_total_split",
            "future_item_field": "x",
        }],
        "skipped": [{"reason": "printer_said_nothing", "future_skip_field": 1}],
    })
    assert event.reasons == ["terminal"]
    assert event.items[0].used_length_mm == 1200.5
    assert event.items[0].estimate_source == "printer_total_split"
    assert event.skipped[0].reason == "printer_said_nothing"
    # A terminal event still needs its outcome: known rules stay.
    with pytest.raises(ValidationError):
        PrinterUsageEvent.model_validate({
            "event_id": "job-2:1", "job_id": "job-2", "event_type": "terminal",
        })
