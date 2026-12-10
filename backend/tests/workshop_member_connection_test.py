"""A workshop member connects their own OrcaSlicer to the workshop's printer.

Regression this guards: only a card's owner could get a pairing code, so a
member who reinstalled OrcaSlicer could never report the shared printer again
and set it up as a second card instead. The member's connection joins the
owner's card without replacing the owner's own, and FH Edge stays the owner's.
"""

from sqlalchemy import select

from app.models.material_system import PhysicalPrinterConnector
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.user import User
from tests.conftest import accepted_legal
from tests.workshop_shared_identity_test import PATH, _headers, _workshop

BRIDGE = "/api/v1/printer-bridge"


async def _card(client, owner, provider: str) -> tuple[int, int]:
    headers = _headers(owner)
    printer_id = (await client.post(PATH, json={"name": "Shared"}, headers=headers)).json()["id"]
    system = await client.post(
        f"{PATH}/{printer_id}/material-systems",
        json={"name": "Feed", "provider": provider, "slot_count": 1}, headers=headers,
    )
    assert system.status_code in (200, 201), system.text
    return printer_id, system.json()["material_systems"][0]["id"]


async def _pair(client, code: str, source: str):
    return await client.post(f"{BRIDGE}/pair", json={
        "pairing_code": code, "provider": "bambu", "transport": "orca_plugin_lan",
        "source_instance_id": source, "plugin_version": "0.3.4", "capabilities": ["read", "presence"],
    })


async def test_a_member_adds_their_orca_to_the_workshops_bambu(client, db_session):
    owner, member = await _workshop(db_session)
    owner_id = owner.id
    printer_id, system_id = await _card(client, owner, "bambu")
    path = f"{BRIDGE}/connections/{printer_id}/{system_id}"

    owners = await client.post(path + "/pairing-code", headers=_headers(owner))
    assert (await _pair(client, owners.json()["pairing_code"], "owner-orca-installation-0001")).status_code == 200

    code = await client.post(path + "/pairing-code", headers=_headers(member))
    assert code.status_code == 200, code.text
    assert (await client.get(path, headers=_headers(member))).json()["paired"] is True
    paired = await _pair(client, code.json()["pairing_code"], "member-orca-installation-0001")
    assert paired.status_code == 200, paired.text
    assert paired.json()["physical_printer_id"] == printer_id

    connectors = (await db_session.scalars(
        select(PhysicalPrinterConnector).where(PhysicalPrinterConnector.physical_printer_id == printer_id)
    )).all()
    # Both OrcaSlicers report the card; both connections are the owner's.
    assert sorted((c.source_instance_id, c.user_id, c.active) for c in connectors) == [
        ("member-orca-installation-0001", owner_id, True),
        ("owner-orca-installation-0001", owner_id, True),
    ]

    # FH Edge and printers outside the workshop stay out of reach.
    edge = await client.post(path + "/pairing-code", params={"transport": "edge_agent"}, headers=_headers(member))
    assert edge.status_code == 404
    stranger = User(
        email="stranger@example.com", username="stranger", password_hash="$2b$12$test", active=True,
        email_verified=True, **accepted_legal(),
    )
    db_session.add(stranger)
    await db_session.commit()
    assert (await client.post(path + "/pairing-code", headers=_headers(stranger))).status_code == 404


async def test_a_members_orca_reports_the_workshops_klipper(client, db_session):
    owner, member = await _workshop(db_session)
    owner_id, member_id = owner.id, member.id
    printer_id, system_id = await _card(client, owner, "happy_hare")
    source = "member-orca-installation-0001"
    # The member's sync attached their OrcaSlicer's Klipper profile to the card.
    db_session.add(PrinterConnectionBinding(
        user_id=member_id, physical_printer_id=printer_id, normalized_endpoint="member-voron",
        source_instance_id=source, connection_ref="voron", provider="moonraker", status="bound",
    ))
    await db_session.commit()

    linked = await client.post(f"{BRIDGE}/klipper-usage-link", json={
        "physical_printer_id": printer_id, "material_system_id": system_id,
        "source_instance_id": source, "plugin_version": "0.3.4", "capabilities": ["consumption"],
    }, headers=_headers(member))
    assert linked.status_code == 200, linked.text
    connector = await db_session.scalar(
        select(PhysicalPrinterConnector).where(PhysicalPrinterConnector.source_instance_id == source)
    )
    assert (connector.physical_printer_id, connector.user_id) == (printer_id, owner_id)
