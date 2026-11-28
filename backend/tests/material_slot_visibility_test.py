"""The external slot checkbox shows or hides a slot; it never deletes the row."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.printer_bridge_observation import MaterialSlotObservation
from app.models.spool_tag import SpoolTag
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState

SOURCE = "fixture-plugin-instance-0101"


async def _bambu_printer(client: AsyncClient) -> tuple[int, int, dict]:
    printer_id = (await client.post("/api/v1/physical-printers", json={"name": "P2S"})).json()["id"]
    system_id = (
        await client.post(
            f"/api/v1/physical-printers/{printer_id}/material-systems",
            json={"name": "AMS", "kind": "mmu", "provider": "bambu",
                  "capabilities": ["read", "presence", "tag_read"]},
        )
    ).json()["material_systems"][0]["id"]
    pairing = await client.post(
        f"/api/v1/printer-bridge/connections/{printer_id}/{system_id}/pairing-code"
    )
    paired = await client.post(
        "/api/v1/printer-bridge/pair",
        json={"pairing_code": pairing.json()["pairing_code"], "provider": "bambu",
              "transport": "orca_plugin_lan", "source_instance_id": SOURCE,
              "plugin_version": "0.1.0-test", "capabilities": ["read", "presence", "tag_read"]},
    )
    return printer_id, system_id, {"X-FilamentHub-Bridge-Token": paired.json()["bridge_token"]}


async def _report(client, headers, system_id: int, external_present: bool = False) -> None:
    response = await client.post(
        "/api/v1/printer-bridge/snapshot",
        headers=headers,
        json={
            "material_system_id": system_id, "provider": "bambu",
            "transport": "orca_plugin_lan", "source_instance_id": SOURCE,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "slots": [
                {"provider_index": 0, "present": False},
                {"provider_index": 255, "kind": "external", "present": external_present,
                 **({"material": "PLA"} if external_present else {})},
            ],
            "slot_topology_complete": True,
        },
    )
    assert response.status_code == 200, response.text


async def _slots(client, printer_id: int) -> list[dict]:
    body = (await client.get(f"/api/v1/physical-printers/{printer_id}")).json()
    return body["material_systems"][0]["slots"]


async def _save_topology(
    client, printer_id: int, system_id: int, indices: list[int], provider: str = "bambu"
):
    slots = await _slots(client, printer_id)
    return await client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-systems/{system_id}",
        json={
            "kind": "mmu",
            "slots": [
                {"provider_index": i, "kind": ("external" if provider == "bambu" else "bypass") if i == 255 else "slot"} for i in indices
            ],
            "expected_slots": [
                {"material_slot_id": s["id"], "expected_revision": s["assignment_revision"],
                 "expected_spool_id": (s["assignment"] or {}).get("spool_id")}
                for s in slots
            ],
        },
    )


@pytest.mark.asyncio
async def test_hiding_the_external_slot_survives_provider_reports_and_restores_same_row(
    auth_client: AsyncClient,
) -> None:
    printer_id, system_id, headers = await _bambu_printer(auth_client)
    await _report(auth_client, headers, system_id)
    external_id = next(s["id"] for s in await _slots(auth_client, printer_id) if s["provider_index"] == 255)

    hidden = await _save_topology(auth_client, printer_id, system_id, [0])
    assert hidden.status_code == 200, hidden.text
    await _report(auth_client, headers, system_id)
    slots = await _slots(auth_client, printer_id)
    external = next(s for s in slots if s["provider_index"] == 255)
    assert external["id"] == external_id
    assert external["user_visibility"] == "hidden"
    assert external["active"] is True
    assert external["displayed"] is False

    # Material in the external holder shows it without changing the choice.
    await _report(auth_client, headers, system_id, external_present=True)
    external = next(s for s in await _slots(auth_client, printer_id) if s["provider_index"] == 255)
    assert external["user_visibility"] == "hidden"
    assert external["displayed"] is True

    restored = await _save_topology(auth_client, printer_id, system_id, [0, 255])
    assert restored.status_code == 200, restored.text
    external = next(s for s in await _slots(auth_client, printer_id) if s["provider_index"] == 255)
    assert external["id"] == external_id
    assert external["user_visibility"] == "shown"


@pytest.mark.asyncio
async def test_hiding_an_occupied_external_slot_is_accepted_and_keeps_it_displayed(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    printer_id, system_id, headers = await _bambu_printer(auth_client)
    await _report(auth_client, headers, system_id)
    spool = UserSpool(user_id=auth_user.id, initial_weight_g=1000, used_weight_g=0,
                      state=UserSpoolState.shelf, source="manual")
    db_session.add(spool)
    await db_session.commit()
    await db_session.refresh(spool)
    slots = await _slots(auth_client, printer_id)
    external = next(s for s in slots if s["provider_index"] == 255)
    assigned = await auth_client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{external['id']}",
        json={"expected_revision": external["assignment_revision"],
              "expected_spool_id": None, "spool_id": spool.id},
    )
    assert assigned.status_code == 200, assigned.text

    hidden = await _save_topology(auth_client, printer_id, system_id, [0])
    assert hidden.status_code == 200, hidden.text
    external = next(s for s in await _slots(auth_client, printer_id) if s["provider_index"] == 255)
    assert external["assignment"]["spool_id"] == spool.id
    assert external["user_visibility"] == "hidden"
    assert external["displayed"] is True


@pytest.mark.asyncio
async def test_hiding_a_bypass_slot_sticks_on_a_klipper_provider_system(
    auth_client: AsyncClient, db_session: AsyncSession
) -> None:
    # The application session does not autoflush (app/db/session.py); the test
    # session does, which would hide a mid-request re-read that drops pending rows.
    db_session.sync_session.autoflush = False
    printer_id = (await auth_client.post("/api/v1/physical-printers", json={"name": "Voron"})).json()["id"]
    created = await auth_client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        json={
            "name": "Happy Hare", "kind": "mmu", "provider": "happy_hare",
            "slots": [
                {"provider_index": 0, "kind": "slot"},
                {"provider_index": 1, "kind": "slot"},
                {"provider_index": 255, "kind": "bypass"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    system_id = created.json()["material_systems"][0]["id"]

    saved = await _save_topology(auth_client, printer_id, system_id, [0, 1], "happy_hare")
    assert saved.status_code == 200, saved.text
    bypass = next(
        s for s in (await _slots(auth_client, printer_id)) if s["provider_index"] == 255
    )
    assert bypass["user_visibility"] == "hidden"
    assert bypass["displayed"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("has_provider_identity", [False, True])
async def test_ams_tag_binding_updates_the_card_without_a_new_snapshot(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
    has_provider_identity: bool,
) -> None:
    printer_id, system_id, headers = await _bambu_printer(auth_client)
    uid = "01020304"
    foreign = User(
        email="foreign-ams-tag@example.com", username="foreign_ams_tag",
        password_hash="unused", active=True,
    )
    db_session.add(foreign)
    await db_session.flush()
    foreign_spool = UserSpool(user_id=foreign.id, initial_weight_g=1000, source="manual")
    db_session.add(foreign_spool)
    await db_session.flush()
    db_session.add(SpoolTag(
        user_id=foreign.id, spool_id=foreign_spool.id, uid=uid, technology="nfc", source="user",
    ))
    await db_session.commit()

    snapshot = await auth_client.post(
        "/api/v1/printer-bridge/snapshot", headers=headers,
        json={
            "material_system_id": system_id, "provider": "bambu",
            "transport": "orca_plugin_lan", "source_instance_id": SOURCE,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "slot_topology_complete": True,
            "slots": [{
                "provider_index": 0, "present": True, "tag_uid": uid,
                "material": "PLA", "color_hex": "cc1199", "remaining_grams": 600,
            }],
        },
    )
    assert snapshot.status_code == 200, snapshot.text
    stored = await db_session.scalar(select(MaterialSlotObservation))
    assert stored is not None
    provider_spool_id = None
    if has_provider_identity:
        # Model an existing unlinked observation with independently verified
        # inventory data. Bambu bridge tokens currently cannot report such IDs.
        inventory = UserSpool(user_id=auth_user.id, initial_weight_g=1000, source="manual")
        db_session.add(inventory)
        await db_session.flush()
        stored.spool_id = provider_spool_id = inventory.id
        stored.spool_identity_known = True
        await db_session.commit()

    def assert_slot(slot, status, spool_id, known):
        assert slot["assignment"] is None
        assert slot["observation"] == slot["observations"][0]
        observed = slot["observation"]
        assert (observed["tag_match_status"], observed["spool_id"], observed["spool_identity_known"]) == (
            status, spool_id, known,
        )
        assert (observed["tag_uid"], observed["material"], observed["color_hex"], observed["remaining_grams"]) == (
            uid, "PLA", "CC1199", 600,
        )

    initial_slot = (await _slots(auth_client, printer_id))[0]
    assert_slot(initial_slot, "unlinked", provider_spool_id, has_provider_identity)

    created = await auth_client.post(
        "/api/v1/spools/from-tag",
        json={"initial_weight_g": 1000, "tag": {"uid": uid}},
    )
    assert created.status_code == 201, created.text
    spool_id = created.json()["id"]
    status = "conflict" if has_provider_identity else "matched"
    projected_id = None if has_provider_identity else spool_id
    assert_slot((await _slots(auth_client, printer_id))[0], status, projected_id, not has_provider_identity)
    for path in ("/api/v1/physical-printers", "/api/v1/physical-printers/feed"):
        response = await auth_client.get(path)
        assert response.status_code == 200, response.text
        body = response.json()
        printer = next(p for p in (body["items"] if isinstance(body, dict) else body) if p["id"] == printer_id)
        assert_slot(printer["material_systems"][0]["slots"][0], status, projected_id, not has_provider_identity)

    removed = await auth_client.delete(f"/api/v1/spool-tags/{spool_id}/{uid}")
    assert removed.status_code == 204, removed.text
    assert_slot((await _slots(auth_client, printer_id))[0], "unlinked", provider_spool_id, has_provider_identity)

    another = await auth_client.post("/api/v1/spools", json={"initial_weight_g": 750})
    assert another.status_code == 201, another.text
    manually_linked = provider_spool_id if has_provider_identity else another.json()["id"]
    linked = await auth_client.post(f"/api/v1/spool-tags/{manually_linked}", json={"uid": uid})
    assert linked.status_code == 201, linked.text
    matched = (await _slots(auth_client, printer_id))[0]
    assert_slot(matched, "matched", manually_linked, True)
    assert matched["observation"]["observed_at"] == initial_slot["observation"]["observed_at"]
    assert matched["observation"]["received_at"] == initial_slot["observation"]["received_at"]
    await db_session.refresh(stored)
    assert stored.tag_match_status == "unlinked"
    assert stored.spool_id == provider_spool_id
