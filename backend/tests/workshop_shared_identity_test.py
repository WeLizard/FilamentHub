"""A machine one workshop member already has never gets a second card from another member.

Regression this guards: each member's OrcaSlicer signs the printer's serial with
its own account key, so the second member's setup or sync did not recognise
the first member's card and made a duplicate. Every print was then recorded
twice and could be charged twice. A token signed with the workshop's key is the
same for every member and names the card the workshop already has.
"""

from datetime import datetime, timezone

from sqlalchemy import delete, func, select

from app.core.security import create_access_token
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.workshop import WORKSHOP_ROLE_ADMIN, WORKSHOP_ROLE_MEMBER, Workshop, WorkshopMember
from app.schemas.printer_connection_observation import PrinterConnectionObservationIn
from app.services.physical_printer_discovery_service import reconcile_user_printers
from app.services.printer_connection_observation_service import record_observations
from tests.conftest import accepted_legal

PATH = "/api/v1/physical-printers"
CONTEXT = "/api/v1/orcaslicer/printer-connections/setup-context"
SHARED = {"kind": "moonraker_instance", "token": "5" * 64}


def _headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


def _connection(source: str, personal: str) -> dict:
    return {
        "source_instance_id": source, "connection_ref": "voron", "origin": "local_manual",
        "provider": "moonraker", "endpoint_token": personal * 64,
        "device_identity": {"kind": "moonraker_instance", "token": personal * 64},
        "shared_identity": SHARED,
    }


async def _workshop(db):
    users = []
    for name in ("shared-owner", "shared-member"):
        user = User(
            email=f"{name}@example.com", username=name, password_hash="$2b$12$test", active=True,
            email_verified=True, **accepted_legal(),
        )
        db.add(user)
        users.append(user)
    await db.flush()
    owner, member = users
    workshop = Workshop(created_by_user_id=owner.id)
    db.add(workshop)
    await db.flush()
    db.add_all([
        WorkshopMember(workshop_id=workshop.id, user_id=owner.id, role=WORKSHOP_ROLE_ADMIN),
        WorkshopMember(workshop_id=workshop.id, user_id=member.id, role=WORKSHOP_ROLE_MEMBER),
    ])
    await db.commit()
    return owner, member


async def _owner_card(client, owner) -> int:
    created = await client.post(
        PATH, json={"name": "Voron 2.4", "connection": _connection("owner-orca-installation", "a")},
        headers=_headers(owner),
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def test_a_member_setting_up_the_workshops_printer_is_told_it_is_there(client, db_session):
    owner, member = await _workshop(db_session)
    owner_context = (await client.get(
        CONTEXT, params={"source_instance_id": "owner-orca-installation"}, headers=_headers(owner),
    )).json()
    card = await _owner_card(client, owner)

    context = (await client.get(
        CONTEXT, params={"source_instance_id": "member-orca-installation"}, headers=_headers(member),
    )).json()
    # One key for the workshop, unlike the personal ones.
    assert context["shared_discovery_key"] == owner_context["shared_discovery_key"]
    assert len(context["shared_discovery_key"]) == 64
    assert context["discovery_key"] != owner_context["discovery_key"]
    assert context["workshop_identities"] == [{"physical_printer_id": card, **SHARED}]

    refused = await client.post(
        PATH, json={"name": "Voron", "connection": _connection("member-orca-installation", "b")},
        headers=_headers(member),
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {
        "code": "ERR_PRINTER_IN_WORKSHOP", "params": {"name": "Voron 2.4", "owner": "shared-owner"},
    }
    assert await db_session.scalar(select(func.count()).select_from(UserPrinterDevice)) == 1

    # Leaving the workshop takes its machines out of reach: the member's own
    # setup is hers again.
    await db_session.execute(delete(WorkshopMember).where(WorkshopMember.user_id == owner.id))
    await db_session.commit()
    context = (await client.get(
        CONTEXT, params={"source_instance_id": "member-orca-installation"}, headers=_headers(member),
    )).json()
    assert context["workshop_identities"] == []
    created = await client.post(
        PATH, json={"name": "Voron", "connection": _connection("member-orca-installation", "b")},
        headers=_headers(member),
    )
    assert created.status_code == 201, created.text


async def test_a_members_orca_with_the_workshops_printer_watches_its_card(client, db_session):
    owner, member = await _workshop(db_session)
    card = await _owner_card(client, owner)
    member_id = member.id

    await record_observations(db_session, member_id, "member-orca-installation", [
        PrinterConnectionObservationIn.model_validate({
            "connection_ref": "voron-profile", "endpoint_token": "c" * 64, "host_type": "moonraker",
            "preset_name": "Voron", "has_connection": True,
            "device_identity": {"kind": "moonraker_instance", "token": "c" * 64},
            "shared_identity": SHARED,
        }),
    ], commit=False)
    assert await reconcile_user_printers(
        db_session, member_id, source_instance_id="member-orca-installation",
    ) == 0

    assert await db_session.scalar(select(func.count()).select_from(UserPrinterDevice)) == 1
    binding = await db_session.scalar(
        select(PrinterConnectionBinding).where(PrinterConnectionBinding.user_id == member_id)
    )
    assert (binding.physical_printer_id, binding.status) == (card, "bound")


async def test_the_owners_bambu_connection_teaches_the_workshop_its_printer(client, db_session):
    """A Bambu card gets no setup evidence; its OrcaSlicer connection reports the serial."""
    owner, member = await _workshop(db_session)
    headers = _headers(owner)
    printer_id = (await client.post(PATH, json={"name": "Bambu Lab P2S"}, headers=headers)).json()["id"]
    system = await client.post(
        f"{PATH}/{printer_id}/material-systems",
        json={"name": "AMS", "provider": "bambu", "slot_count": 1}, headers=headers,
    )
    system_id = system.json()["material_systems"][0]["id"]
    code = await client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code", headers=headers,
    )
    source = "owner-orca-installation-0001"
    paired = await client.post("/api/v1/printer-bridge/pair", json={
        "pairing_code": code.json()["pairing_code"], "provider": "bambu", "transport": "orca_plugin_lan",
        "source_instance_id": source, "plugin_version": "0.3.4", "capabilities": ["read", "presence"],
    })
    assert paired.status_code == 200, paired.text
    serial = {"kind": "bambu_serial", "token": "7" * 64}
    snapshot = await client.post(
        "/api/v1/printer-bridge/snapshot",
        headers={"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]},
        json={
            "material_system_id": system_id, "provider": "bambu", "transport": "orca_plugin_lan",
            "source_instance_id": source, "observed_at": datetime.now(timezone.utc).isoformat(),
            "printer": {"state": "idle"}, "device_identity": {"kind": "bambu_serial", "token": "6" * 64},
            "shared_identity": serial,
        },
    )
    assert snapshot.status_code == 200, snapshot.text

    context = (await client.get(
        CONTEXT, params={"source_instance_id": "member-orca-installation"}, headers=_headers(member),
    )).json()
    assert context["workshop_identities"] == [{"physical_printer_id": printer_id, **serial}]
