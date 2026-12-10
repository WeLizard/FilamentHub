"""One printer set up by two workshop members becomes one card, without losing either OrcaSlicer.

Regression this guards: both members' OrcaSlicers watch one Bambu printer, each
through its own card, so every print is recorded twice and, once a spool sits
in the second card's AMS, charged twice. Merging must keep the history once,
leave the second OrcaSlicer working against the kept card, and never let it
deduct alongside the first.
"""

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem, PhysicalPrinterConnector
from app.models.print_job import PrintJob, PrintJobStatus
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.printer_identity import PrinterIdentity
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.models.workshop import WORKSHOP_ROLE_ADMIN, WORKSHOP_ROLE_MEMBER, Workshop, WorkshopMember
from tests.conftest import accepted_legal

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
MEMBER_ORCA = "member-orca-installation-0001"


def _headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


async def _user(db: AsyncSession, name: str) -> User:
    user = User(
        email=f"{name}@example.com", username=name, password_hash="$2b$12$test", active=True,
        email_verified=True, **accepted_legal(),
    )
    db.add(user)
    await db.flush()
    return user


def _job(user: User, printer: UserPrinterDevice, ref: str, file_name: str, started_at: datetime):
    return PrintJob(
        user_id=user.id, physical_printer_id=printer.id, title=file_name,
        status=PrintJobStatus.completed, source="printer_bridge", source_ref=ref,
        source_payload_hash="a" * 64, file_name_snapshot=file_name, started_at=started_at,
    )


async def _bambu_card(db: AsyncSession, user: User, name: str, source_instance: str):
    printer = UserPrinterDevice(user_id=user.id, name=name, reports_feed=True, confirmed_at=NOW)
    db.add(printer)
    await db.flush()
    system = MaterialSystem(
        user_id=user.id, physical_printer_id=printer.id, name="AMS", provider="bambu", kind="mmu"
    )
    db.add(system)
    await db.flush()
    slots = [
        MaterialSlot(user_id=user.id, material_system_id=system.id, provider_index=index)
        for index in range(4)
    ]
    connector = PhysicalPrinterConnector(
        user_id=user.id, physical_printer_id=printer.id, material_system_id=system.id,
        provider="bambu", transport="orca_plugin_lan", active=True,
        source_instance_id=source_instance, usage_authority=True, topology_authority=True,
    )
    db.add_all([*slots, connector])
    await db.flush()
    return printer, system, slots, connector


async def _household(db: AsyncSession, *, owner_role: str = WORKSHOP_ROLE_ADMIN):
    owner = await _user(db, "workshop-owner")
    member = await _user(db, "workshop-member")
    workshop = Workshop(created_by_user_id=owner.id)
    db.add(workshop)
    await db.flush()
    db.add_all([
        WorkshopMember(workshop_id=workshop.id, user_id=owner.id, role=owner_role),
        WorkshopMember(workshop_id=workshop.id, user_id=member.id, role=WORKSHOP_ROLE_MEMBER),
    ])
    kept, kept_system, kept_slots, kept_connector = await _bambu_card(
        db, owner, "Bambu Lab P2S", "owner-orca-installation-0001"
    )
    extra, extra_system, _slots, extra_connector = await _bambu_card(
        db, member, "Bambu P2S", MEMBER_ORCA
    )
    db.add_all([
        PrinterIdentity(user_id=owner.id, physical_printer_id=kept.id, kind="bambu_serial", token="o" * 64),
        PrinterIdentity(user_id=member.id, physical_printer_id=extra.id, kind="bambu_serial", token="m" * 64),
        PrinterConnectionBinding(
            user_id=member.id, physical_printer_id=extra.id, normalized_endpoint="member-p2s",
            source_instance_id=MEMBER_ORCA, connection_ref="p2s-ref", provider="bambu", status="bound",
        ),
        # The same run, reported by both OrcaSlicers 40 seconds apart.
        _job(owner, kept, "owner:1", "benchy.3mf", NOW + timedelta(seconds=40)),
        _job(member, extra, "member:1", "benchy.3mf", NOW),
        # A run only the member's OrcaSlicer saw.
        _job(member, extra, "member:2", "vase.3mf", NOW + timedelta(hours=3)),
    ])
    await db.commit()
    return owner, member, kept, kept_system, kept_slots, kept_connector, extra, extra_system, extra_connector


@pytest.mark.asyncio
async def test_a_members_card_of_the_same_printer_merges_and_their_orca_keeps_working(
    client: AsyncClient, db_session: AsyncSession,
):
    (owner, member, kept, kept_system, _slots, kept_connector,
     extra, extra_system, extra_connector) = await _household(db_session)
    kept_id, extra_id, extra_system_id = kept.id, extra.id, extra_system.id

    duplicates = await client.get("/api/v1/physical-printers/duplicates", headers=_headers(owner))
    assert duplicates.json() == [{"printer_ids": [kept_id, extra_id], "shared_prints": 1}]

    path = f"/api/v1/physical-printers/{extra_id}"
    preview = (
        await client.get(path + "/merge-preview", params={"target_id": kept_id}, headers=_headers(owner))
    ).json()
    assert preview["allowed"], preview
    assert preview["repeated_prints"] == 1
    merged = await client.post(
        path + "/merge", json={"target_id": kept_id, "revision": preview["revision"]},
        headers=_headers(owner),
    )
    assert merged.status_code == 204, merged.text

    assert await db_session.get(UserPrinterDevice, extra_id) is None
    assert await db_session.get(MaterialSystem, extra_system_id) is None
    files = sorted(
        (await db_session.scalars(
            select(PrintJob.file_name_snapshot).where(PrintJob.physical_printer_id == kept_id)
        )).all()
    )
    assert files == ["benchy.3mf", "vase.3mf"]

    # The member's OrcaSlicer is now a helper on the kept card's AMS: it is
    # heard, but the owner's connection keeps deducting.
    await db_session.refresh(extra_connector)
    await db_session.refresh(kept_connector)
    assert (extra_connector.physical_printer_id, extra_connector.material_system_id) == (kept_id, kept_system.id)
    assert extra_connector.user_id == owner.id
    assert not extra_connector.usage_authority and not extra_connector.topology_authority
    assert kept_connector.usage_authority

    # The member's next sync names the kept card, so no duplicate comes back,
    # and a snapshot signed with the member's key is accepted for the kept card.
    identities = set(
        (await db_session.execute(
            select(PrinterIdentity.user_id, PrinterIdentity.token)
            .where(PrinterIdentity.physical_printer_id == kept_id)
        )).all()
    )
    assert identities == {(owner.id, "o" * 64), (member.id, "m" * 64), (owner.id, "m" * 64)}

    context = await client.get(
        "/api/v1/orcaslicer/preset-slot-sync/plugin-context",
        params={"source_instance_id": MEMBER_ORCA}, headers=_headers(member),
    )
    assert context.status_code == 200, context.text
    printers = context.json()["printers"]
    assert [p["id"] for p in printers] == [kept_id]
    assert printers[0]["connection_refs"] == ["p2s-ref"]
    assert [s["id"] for s in printers[0]["material_systems"]] == [kept_system.id]

    bindings = await client.get("/api/v1/orcaslicer/printer-connections/bindings", headers=_headers(member))
    assert bindings.status_code == 200, bindings.text
    assert [(b["physical_printer_id"], b["physical_printer_name"]) for b in bindings.json()] == [
        (kept_id, "Bambu Lab P2S")
    ]
    assert (await client.get("/api/v1/physical-printers/duplicates", headers=_headers(owner))).json() == []


@pytest.mark.asyncio
async def test_only_the_cards_owner_or_a_workshop_admin_merges_it_away(
    client: AsyncClient, db_session: AsyncSession,
):
    owner, member, kept, *_rest, extra, _system, _connector = (
        await _household(db_session, owner_role=WORKSHOP_ROLE_MEMBER)
    )
    kept_id, extra_id = kept.id, extra.id

    # A plain member may not remove another member's card by merging it.
    refused = await client.get(
        f"/api/v1/physical-printers/{extra_id}/merge-preview", params={"target_id": kept_id},
        headers=_headers(owner),
    )
    assert refused.status_code == 200 and refused.json()["reason"] == "owner_decides"
    forced = await client.post(
        f"/api/v1/physical-printers/{extra_id}/merge",
        json={"target_id": kept_id, "revision": refused.json()["revision"]},
        headers=_headers(owner),
    )
    assert forced.status_code == 409
    # The card's own owner may fold it into the shared one.
    allowed = await client.get(
        f"/api/v1/physical-printers/{extra_id}/merge-preview", params={"target_id": kept_id},
        headers=_headers(member),
    )
    assert allowed.status_code == 200 and allowed.json()["allowed"]
    assert await db_session.scalar(select(func.count()).select_from(UserPrinterDevice)) == 2


@pytest.mark.asyncio
async def test_a_card_with_a_loaded_slot_is_not_merged(client: AsyncClient, db_session: AsyncSession):
    """A spool in the second AMS is a decision for the person, not for the merge."""
    owner, member, kept, *_rest, extra, extra_system, _connector = await _household(db_session)
    spool = UserSpool(user_id=member.id, initial_weight_g=1000, used_weight_g=0, state=UserSpoolState.active)
    db_session.add(spool)
    await db_session.flush()
    slot = await db_session.scalar(
        select(MaterialSlot).where(MaterialSlot.material_system_id == extra_system.id).limit(1)
    )
    db_session.add(MaterialSlotAssignment(
        user_id=member.id, material_slot_id=slot.id, spool_id=spool.id, source="web",
        source_ts=NOW, active=True,
    ))
    await db_session.commit()

    preview = (
        await client.get(
            f"/api/v1/physical-printers/{extra.id}/merge-preview", params={"target_id": kept.id},
            headers=_headers(owner),
        )
    ).json()

    assert preview["allowed"] is False and preview["reason"] == "source_loaded"


async def _orca_card(client: AsyncClient, name: str, source: str) -> tuple[int, int, dict[str, str]]:
    printer_id = (await client.post("/api/v1/physical-printers", json={"name": name})).json()["id"]
    system = await client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={"name": "AMS", "provider": "bambu", "slot_count": 1},
    )
    system_id = system.json()["material_systems"][0]["id"]
    code = await client.post(f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code")
    paired = await client.post("/api/v1/printer-bridge/pair", json={
        "pairing_code": code.json()["pairing_code"], "provider": "bambu", "transport": "orca_plugin_lan",
        "source_instance_id": source, "plugin_version": "0.3.4", "capabilities": ["read", "presence", "consumption"],
    })
    assert paired.status_code == 200, paired.text
    return printer_id, system_id, {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}


@pytest.mark.asyncio
async def test_an_orca_paired_to_the_merged_away_card_keeps_reporting(
    auth_client: AsyncClient, db_session: AsyncSession,
):
    """Released plugins name the feed system they were paired to.

    Refusing that id after a merge would make the helper drop its key, and the
    person would have to pair the printer again.
    """
    kept_id, kept_system, _ = await _orca_card(auth_client, "Bambu Lab P2S", "owner-orca-installation-0001")
    extra_id, old_system, headers = await _orca_card(auth_client, "Bambu P2S", MEMBER_ORCA)
    context = {
        "material_system_id": old_system, "provider": "bambu", "transport": "orca_plugin_lan",
        "source_instance_id": MEMBER_ORCA,
    }

    # Before the merge the helper was handed a route for a spool in its AMS.
    spool_id = (await auth_client.post("/api/v1/spools", json={"initial_weight_g": 1000})).json()["id"]
    slot_path = f"/api/v1/physical-printers/{extra_id}/material-slots"
    slot = (await auth_client.get(f"/api/v1/physical-printers/{extra_id}")).json()["material_systems"][0]["slots"][0]
    assigned = await auth_client.patch(f"{slot_path}/{slot['id']}", json={
        "expected_revision": slot["assignment_revision"], "expected_spool_id": None, "spool_id": spool_id,
    })
    assert assigned.status_code == 200, assigned.text
    proof = (await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)).json()["slots"][0][
        "usage_route_proof"
    ]
    slot = (await auth_client.get(f"/api/v1/physical-printers/{extra_id}")).json()["material_systems"][0]["slots"][0]
    emptied = await auth_client.patch(f"{slot_path}/{slot['id']}", json={
        "expected_revision": slot["assignment_revision"], "expected_spool_id": spool_id, "spool_id": None,
    })
    assert emptied.status_code == 200, emptied.text

    preview = (await auth_client.get(
        f"/api/v1/physical-printers/{extra_id}/merge-preview", params={"target_id": kept_id}
    )).json()
    assert preview["allowed"], preview
    merged = await auth_client.post(
        f"/api/v1/physical-printers/{extra_id}/merge",
        json={"target_id": kept_id, "revision": preview["revision"]},
    )
    assert merged.status_code == 204, merged.text

    now = datetime.now(timezone.utc).isoformat()
    beat = await auth_client.post(
        "/api/v1/printer-bridge/heartbeat", headers=headers, json={**context, "observed_at": now}
    )
    assert beat.status_code == 200, beat.text
    snapshot = await auth_client.post("/api/v1/printer-bridge/snapshot", headers=headers, json={
        **context, "observed_at": now, "printer": {"state": "idle"},
    })
    assert snapshot.status_code == 200, snapshot.text
    # The answer tells the helper where it reports now; the plugin adopts it.
    desired = (await auth_client.get("/api/v1/printer-bridge/snapshot", headers=headers)).json()
    assert (desired["physical_printer_id"], desired["material_system_id"]) == (kept_id, kept_system)

    # A run reported with the old route is heard, but its slot is gone, so
    # nothing is charged to the spool through it.
    usage = await auth_client.post("/api/v1/printer-bridge/usage-batches", headers=headers, json={
        **context, "sequence": 1, "events": [{
            "contract_version": 2, "event_id": "old-route-1", "job_id": "job-1", "event_type": "terminal",
            "segment_sequence": 1, "outcome": "completed", "items": [{
                "slot_index": 0, "spool_id": spool_id, "used_weight_g": 10, "usage_route_proof": proof,
                "evidence": "route_proof", "consumption_kind": "estimated", "estimate_source": "slicer_gcode",
            }],
        }],
    })
    assert usage.status_code == 200, usage.text
    spool = await db_session.get(UserSpool, spool_id)
    await db_session.refresh(spool)
    assert spool.used_weight_g == 0
    jobs = (await db_session.scalars(select(PrintJob).where(PrintJob.physical_printer_id == kept_id))).all()
    assert [job.source_ref.split(":")[1] for job in jobs] == ["job-1"]
