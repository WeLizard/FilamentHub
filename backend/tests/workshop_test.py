"""The family workshop: a member reaches what the owner shared and nothing else."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.user import User, UserRole
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_spool import UserSpool, UserSpoolState
from app.services.legal_acceptance_service import (
    CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    CURRENT_TERMS_VERSION,
)
from app.services.workshop_scope import held_spool_filter

pytestmark = pytest.mark.asyncio


def _as(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token({"sub": user.email})}


async def _person(db: AsyncSession, name: str, *, verified: bool = True) -> User:
    user = User(
        email=f"{name}@example.com",
        username=name,
        password_hash="$2b$12$test",
        active=True,
        email_verified=verified,
        role=UserRole.USER,
        terms_version_accepted=CURRENT_TERMS_VERSION,
        personal_data_consent_version=CURRENT_PERSONAL_DATA_CONSENT_VERSION,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _printer(client: AsyncClient, owner: User, name: str) -> tuple[int, int]:
    """A printer with one slot; returns its id and the slot's id."""
    created = await client.post("/api/v1/physical-printers", headers=_as(owner), json={"name": name})
    assert created.status_code == 201
    printer_id = created.json()["id"]
    system = await client.post(
        f"/api/v1/physical-printers/{printer_id}/material-systems",
        headers=_as(owner),
        json={
            "name": "Feed", "kind": "direct_feed", "provider": "manual",
            "capabilities": ["read", "write"], "slot_count": 1,
        },
    )
    assert system.status_code == 201
    return printer_id, system.json()["material_systems"][0]["slots"][0]["id"]


async def _spool(db: AsyncSession, owner: User) -> int:
    spool = UserSpool(
        user_id=owner.id, initial_weight_g=1000, used_weight_g=0,
        state=UserSpoolState.shelf, source="manual", price=1990.0, comment="bought on sale",
    )
    db.add(spool)
    await db.commit()
    return spool.id


async def _join(client: AsyncClient, admin: User, person: User, role: str = "member") -> None:
    invited = await client.post(
        "/api/v1/workshop/invites", headers=_as(admin), json={"email": person.email, "role": role}
    )
    assert invited.status_code == 200, invited.text
    waiting = await client.get("/api/v1/workshop", headers=_as(person))
    (invite,) = waiting.json()["pending_invites"]
    accepted = await client.post(
        f"/api/v1/workshop/invites/{invite['id']}/accept", headers=_as(person)
    )
    assert accepted.status_code == 200, accepted.text


def _put(slot: dict, spool_id: int | None) -> dict:
    return {
        "expected_revision": slot["assignment_revision"],
        "expected_spool_id": slot["spool_id"],
        "spool_id": spool_id,
    }


async def test_a_member_reaches_the_shared_printer_and_nothing_else(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    outsider = await _person(db_session, "outsider")
    shared_id, shared_slot = await _printer(client, admin_user, "Shared printer")
    private_id, private_slot = await _printer(client, admin_user, "Private printer")
    owner_spool = await _spool(db_session, admin_user)
    outsider_spool = await _spool(db_session, outsider)

    assert (await client.post("/api/v1/workshop", headers=_as(admin_user))).status_code == 201
    await _join(client, admin_user, auth_user)
    shared = await client.put(
        f"/api/v1/workshop/printers/{shared_id}", headers=_as(admin_user), json={"shared": True}
    )
    assert shared.status_code == 200

    listed = await client.get("/api/v1/workshop/printers", headers=_as(auth_user))
    (card,) = listed.json()
    assert (card["id"], card["owner_name"], card["is_mine"]) == (shared_id, "adminuser", False)
    # Nothing about how the printer is reached leaves the owner's account.
    assert not {"connectors", "printer_hostname", "has_api_key", "api_key"} & set(card)

    # The shared printer is in the member's own list, marked as the owner's;
    # the printer the owner kept is not.
    (listed_printer,) = (
        await client.get("/api/v1/physical-printers", headers=_as(auth_user))
    ).json()
    assert (listed_printer["id"], listed_printer["is_mine"]) == (shared_id, False)
    assert (
        await client.get(f"/api/v1/physical-printers/{private_id}", headers=_as(auth_user))
    ).status_code == 404

    # The member picks from the owner's shelf, without the owner's prices and notes.
    (choice,) = (
        await client.get(f"/api/v1/workshop/printers/{shared_id}/spools", headers=_as(auth_user))
    ).json()
    assert (choice["id"], choice["price"], choice["comment"]) == (owner_spool, None, None)

    slot = card["material_systems"][0]["slots"][0]
    placed = await client.patch(
        f"/api/v1/workshop/printers/{shared_id}/material-slots/{shared_slot}",
        headers=_as(auth_user), json=_put(slot, owner_spool),
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["material_systems"][0]["slots"][0]["spool_id"] == owner_spool
    # The printer's owner sees the same slot in their own card.
    own = await client.get(f"/api/v1/physical-printers/{shared_id}", headers=_as(admin_user))
    assert own.json()["material_systems"][0]["slots"][0]["assignment"]["spool_id"] == owner_spool

    # A spool from an account outside the workshop does not go into this printer.
    slot = placed.json()["material_systems"][0]["slots"][0]
    foreign = await client.patch(
        f"/api/v1/workshop/printers/{shared_id}/material-slots/{shared_slot}",
        headers=_as(auth_user), json=_put(slot, outsider_spool),
    )
    assert foreign.status_code == 404

    # A printer the owner did not share does not exist for the member.
    unshared_spools = await client.get(
        f"/api/v1/workshop/printers/{private_id}/spools", headers=_as(auth_user)
    )
    unshared_slot = await client.patch(
        f"/api/v1/workshop/printers/{private_id}/material-slots/{private_slot}",
        headers=_as(auth_user), json=_put(slot, None),
    )
    assert (unshared_spools.status_code, unshared_slot.status_code) == (404, 404)

    # Someone outside the workshop sees no workshop, printers or shelf.
    for path in ("/api/v1/workshop/printers", "/api/v1/workshop/shelf",
                 f"/api/v1/workshop/printers/{shared_id}/spools"):
        assert (await client.get(path, headers=_as(outsider))).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/workshop/printers/{shared_id}/material-slots/{shared_slot}",
            headers=_as(outsider), json=_put(slot, None),
        )
    ).status_code == 404


async def test_the_shelf_is_shared_only_while_its_owner_says_so(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    shared_id, shared_slot = await _printer(client, admin_user, "Shared printer")
    owner_spool = await _spool(db_session, admin_user)
    await client.post("/api/v1/workshop", headers=_as(admin_user))
    await _join(client, admin_user, auth_user)
    await client.put(
        f"/api/v1/workshop/printers/{shared_id}", headers=_as(admin_user), json={"shared": True}
    )

    shelf = (await client.get("/api/v1/workshop/shelf", headers=_as(auth_user))).json()
    (owner,) = shelf["owners"]
    assert owner["name"] == "adminuser" and [item["id"] for item in owner["spools"]] == [owner_spool]
    assert owner["spools"][0]["price"] is None

    hidden = await client.patch(
        "/api/v1/workshop/me", headers=_as(admin_user), json={"share_spools": False}
    )
    assert hidden.status_code == 200

    assert (await client.get("/api/v1/workshop/shelf", headers=_as(auth_user))).json() == {
        "owners": []
    }
    choices = await client.get(
        f"/api/v1/workshop/printers/{shared_id}/spools", headers=_as(auth_user)
    )
    assert choices.json() == []
    (card,) = (await client.get("/api/v1/workshop/printers", headers=_as(auth_user))).json()
    slot = card["material_systems"][0]["slots"][0]
    # Guessing the spool's number does not get around a hidden shelf.
    guessed = await client.patch(
        f"/api/v1/workshop/printers/{shared_id}/material-slots/{shared_slot}",
        headers=_as(auth_user), json=_put(slot, owner_spool),
    )
    assert guessed.status_code == 404


async def test_removal_ends_access_and_leaves_everyone_their_own(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    owner_printer, _slot = await _printer(client, admin_user, "Owner printer")
    member_printer, _slot = await _printer(client, auth_user, "Member printer")
    await client.post("/api/v1/workshop", headers=_as(admin_user))
    await _join(client, admin_user, auth_user)
    for user, printer_id in ((admin_user, owner_printer), (auth_user, member_printer)):
        await client.put(
            f"/api/v1/workshop/printers/{printer_id}", headers=_as(user), json={"shared": True}
        )
    assert len((await client.get("/api/v1/workshop/printers", headers=_as(auth_user))).json()) == 2

    overview = (await client.get("/api/v1/workshop", headers=_as(admin_user))).json()
    member = next(item for item in overview["workshop"]["members"] if not item["is_me"])
    removed = await client.delete(
        f"/api/v1/workshop/members/{member['id']}", headers=_as(admin_user)
    )
    assert removed.status_code == 200

    assert (await client.get("/api/v1/workshop/printers", headers=_as(auth_user))).status_code == 404
    # The removed member's printer is theirs alone again; the owner's is still shared.
    left = (await client.get("/api/v1/workshop/printers", headers=_as(admin_user))).json()
    assert [item["id"] for item in left] == [owner_printer]
    assert (
        await client.get(f"/api/v1/physical-printers/{member_printer}", headers=_as(auth_user))
    ).status_code == 200
    rows = await db_session.execute(
        select(UserPrinterDevice.id, UserPrinterDevice.workshop_id).order_by(UserPrinterDevice.id)
    )
    shared = {printer_id: workshop_id is not None for printer_id, workshop_id in rows.all()}
    assert shared == {owner_printer: True, member_printer: False}


async def test_the_trial_keeps_its_limits_and_always_has_an_administrator(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    # Only a site administrator starts a workshop during the trial.
    assert (await client.post("/api/v1/workshop", headers=_as(auth_user))).status_code == 403
    await client.post("/api/v1/workshop", headers=_as(admin_user))

    unverified = await _person(db_session, "unverified", verified=False)
    await client.post(
        "/api/v1/workshop/invites", headers=_as(admin_user), json={"email": unverified.email}
    )
    (invite,) = (await client.get("/api/v1/workshop", headers=_as(unverified))).json()[
        "pending_invites"
    ]
    # The invitation is to an address: an unproven address does not open it.
    refused = await client.post(
        f"/api/v1/workshop/invites/{invite['id']}/accept", headers=_as(unverified)
    )
    assert refused.status_code == 403

    await _join(client, admin_user, auth_user)
    third = await _person(db_session, "third")
    await _join(client, admin_user, third)
    # Three members and one unanswered invitation fill the four places.
    full = await client.post(
        "/api/v1/workshop/invites", headers=_as(admin_user), json={"email": "fifth@example.com"}
    )
    assert full.status_code == 409 and full.json()["detail"]["code"] == "ERR_WORKSHOP_MEMBER_LIMIT"

    # A member does not invite, and does not unshare someone else's printer.
    assert (
        await client.post(
            "/api/v1/workshop/invites", headers=_as(auth_user), json={"email": "x@example.com"}
        )
    ).status_code == 403

    printers = [await _printer(client, admin_user, f"Printer {number}") for number in range(5)]
    answers = [
        (
            await client.put(
                f"/api/v1/workshop/printers/{printer_id}",
                headers=_as(admin_user), json={"shared": True},
            )
        ).status_code
        for printer_id, _slot in printers
    ]
    assert answers == [200, 200, 200, 200, 409]
    assert (
        await client.put(
            f"/api/v1/workshop/printers/{printers[0][0]}",
            headers=_as(auth_user), json={"shared": False},
        )
    ).status_code == 403

    # The only administrator cannot leave the others without one.
    assert (await client.delete("/api/v1/workshop", headers=_as(admin_user))).status_code == 409
    overview = (await client.get("/api/v1/workshop", headers=_as(admin_user))).json()
    me = next(item for item in overview["workshop"]["members"] if item["is_me"])
    demoted = await client.patch(
        f"/api/v1/workshop/members/{me['id']}", headers=_as(admin_user), json={"role": "member"}
    )
    assert demoted.status_code == 409


async def _shared_workshop(
    client: AsyncClient, admin_user: User, auth_user: User, printer_id: int
) -> None:
    await client.post("/api/v1/workshop", headers=_as(admin_user))
    await _join(client, admin_user, auth_user)
    shared = await client.put(
        f"/api/v1/workshop/printers/{printer_id}", headers=_as(admin_user), json={"shared": True}
    )
    assert shared.status_code == 200


async def _held_by(db: AsyncSession, user_id: int) -> set[int]:
    rows = await db.execute(select(UserSpool.id).where(held_spool_filter(user_id)))
    return set(rows.scalars().all())


async def _state(db: AsyncSession, spool_id: int) -> UserSpoolState:
    # Column reads go to the database; nothing cached in the session is trusted.
    return (await db.execute(select(UserSpool.state).where(UserSpool.id == spool_id))).scalar_one()


async def test_a_members_spool_goes_into_the_shared_printer_and_stays_the_members(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    owner_id, member_id = admin_user.id, auth_user.id
    printer_id, slot_id = await _printer(client, admin_user, "Shared printer")
    private_id, private_slot = await _printer(client, admin_user, "Private printer")
    member_spool = await _spool(db_session, auth_user)
    await _shared_workshop(client, admin_user, auth_user, printer_id)

    # Both the member and the printer's owner are offered the member's spool.
    for viewer in (auth_user, admin_user):
        offered = await client.get(
            f"/api/v1/workshop/printers/{printer_id}/spools", headers=_as(viewer)
        )
        assert member_spool in [item["id"] for item in offered.json()]

    (card,) = (await client.get("/api/v1/workshop/printers", headers=_as(auth_user))).json()
    slot = card["material_systems"][0]["slots"][0]
    placed = await client.patch(
        f"/api/v1/workshop/printers/{printer_id}/material-slots/{slot_id}",
        headers=_as(auth_user), json={**_put(slot, member_spool), "preset_id": None},
    )
    assert placed.status_code == 200, placed.text
    slot = placed.json()["material_systems"][0]["slots"][0]
    assert (slot["spool_id"], slot["spool"]["user_id"]) == (member_spool, member_id)

    # The spool is still the member's: in use, and reachable to the printer's
    # owner only because it sits in that owner's slot.
    assert await _state(db_session, member_spool) == UserSpoolState.active
    assert await _held_by(db_session, owner_id) == {member_spool}
    # The owner is shown what sits in their slot, without the member's price.
    (held,) = (await client.get("/api/v1/workshop/held-spools", headers=_as(admin_user))).json()
    assert (held["id"], held["price"], held["comment"]) == (member_spool, None, None)
    assert (await client.get("/api/v1/workshop/held-spools", headers=_as(auth_user))).json() == []
    own = await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(admin_user))
    assert own.json()["material_systems"][0]["slots"][0]["assignment"]["spool_id"] == member_spool
    # The owner's shelf does not list it, and the owner cannot edit it.
    assert (await client.get("/api/v1/spools", headers=_as(admin_user))).json() == []
    assert (
        await client.get(f"/api/v1/spools/{member_spool}", headers=_as(admin_user))
    ).status_code == 404

    # A printer that is not shared takes only its owner's spools.
    own_private = await client.get(
        f"/api/v1/physical-printers/{private_id}", headers=_as(admin_user)
    )
    private = own_private.json()["material_systems"][0]["slots"][0]
    refused = await client.patch(
        f"/api/v1/physical-printers/{private_id}/material-slots/{private_slot}",
        headers=_as(admin_user),
        json={
            "expected_revision": private["assignment_revision"],
            "expected_spool_id": None,
            "spool_id": member_spool,
        },
    )
    assert refused.status_code == 404

    # The owner takes it out of the slot: it is back on the member's shelf.
    cleared = await client.patch(
        f"/api/v1/workshop/printers/{printer_id}/material-slots/{slot_id}",
        headers=_as(admin_user), json={**_put(slot, None), "preset_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert await _state(db_session, member_spool) == UserSpoolState.shelf
    assert await _held_by(db_session, owner_id) == set()


@pytest.mark.parametrize("ending", ["shelf closed", "printer unshared", "member removed"])
async def test_a_members_spool_leaves_the_slot_when_the_sharing_ends(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User, ending: str,
):
    owner_id = admin_user.id
    printer_id, slot_id = await _printer(client, admin_user, "Shared printer")
    member_spool = await _spool(db_session, auth_user)
    await _shared_workshop(client, admin_user, auth_user, printer_id)
    (card,) = (await client.get("/api/v1/workshop/printers", headers=_as(auth_user))).json()
    placed = await client.patch(
        f"/api/v1/workshop/printers/{printer_id}/material-slots/{slot_id}",
        headers=_as(auth_user),
        json={**_put(card["material_systems"][0]["slots"][0], member_spool), "preset_id": None},
    )
    assert placed.status_code == 200, placed.text

    if ending == "shelf closed":
        done = await client.patch(
            "/api/v1/workshop/me", headers=_as(auth_user), json={"share_spools": False}
        )
    elif ending == "printer unshared":
        done = await client.put(
            f"/api/v1/workshop/printers/{printer_id}",
            headers=_as(admin_user), json={"shared": False},
        )
    else:
        overview = (await client.get("/api/v1/workshop", headers=_as(admin_user))).json()
        member = next(item for item in overview["workshop"]["members"] if not item["is_me"])
        done = await client.delete(
            f"/api/v1/workshop/members/{member['id']}", headers=_as(admin_user)
        )
    assert done.status_code == 200, done.text

    # No account is left holding another's spool.
    assert await _held_by(db_session, owner_id) == set()
    assert await _state(db_session, member_spool) == UserSpoolState.shelf
    own = await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(admin_user))
    assert own.json()["material_systems"][0]["slots"][0]["assignment"] is None
    if ending == "shelf closed":
        # A closed shelf offers nothing, its owner's spools included.
        offered = await client.get(
            f"/api/v1/workshop/printers/{printer_id}/spools", headers=_as(auth_user)
        )
        assert member_spool not in [item["id"] for item in offered.json()]


async def test_a_shared_printer_works_for_a_member_like_their_own(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    """Owner decision 2026-12-09: what is shared works everywhere, marked whose it is."""
    outsider = await _person(db_session, "outsider")
    printer_id, _slot = await _printer(client, admin_user, "Voron")
    await _shared_workshop(client, admin_user, auth_user, printer_id)
    printer = await db_session.get(UserPrinterDevice, printer_id)
    printer.printer_hostname = "voron.local"
    await db_session.commit()

    for path in ("/api/v1/physical-printers", "/api/v1/physical-printers/feed"):
        body = (await client.get(path, headers=_as(auth_user))).json()
        (card,) = body if isinstance(body, list) else body["items"]
        assert (card["id"], card["is_mine"], card["shared"], card["owner_name"]) == (
            printer_id, False, True, "adminuser"
        )
        # How the printer is reached stays with its owner.
        assert (card["printer_hostname"], card["has_api_key"]) == (None, False)
    owner_card = (
        await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(admin_user))
    ).json()
    assert (owner_card["is_mine"], owner_card["printer_hostname"]) == (True, "voron.local")

    # Any member sets it up; the owner sees the change.
    renamed = await client.patch(
        f"/api/v1/physical-printers/{printer_id}", headers=_as(auth_user), json={"name": "Voron 2.4"}
    )
    assert renamed.status_code == 200, renamed.text
    system_id = owner_card["material_systems"][0]["id"]
    named = await client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-systems/{system_id}",
        headers=_as(auth_user), json={"name": "Toolhead"},
    )
    assert named.status_code == 200, named.text
    owner_card = (
        await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(admin_user))
    ).json()
    assert (owner_card["name"], owner_card["material_systems"][0]["name"]) == (
        "Voron 2.4", "Toolhead"
    )

    # Removing it and its money are the owner's.
    assert (
        await client.delete(f"/api/v1/physical-printers/{printer_id}", headers=_as(auth_user))
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/physical-printers/{printer_id}/economics", headers=_as(auth_user))
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/v1/physical-printers/{printer_id}/economics",
            headers=_as(auth_user), json={"purchase_cost": 1},
        )
    ).status_code == 404
    assert await db_session.get(UserPrinterDevice, printer_id) is not None

    # Outside the workshop it does not exist.
    assert (await client.get("/api/v1/physical-printers", headers=_as(outsider))).json() == []
    assert (
        await client.patch(
            f"/api/v1/physical-printers/{printer_id}", headers=_as(outsider), json={"name": "x"}
        )
    ).status_code == 404


async def test_the_presets_of_a_shared_printer_reach_every_member(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    from app.models.brand import Brand
    from app.models.filament import Filament
    from app.models.preset import Preset, PresetModerationStatus
    from app.services.sync_orchestrator import SyncOrchestrator

    outsider = await _person(db_session, "outsider")
    brand = Brand(name="Workshop Brand", slug="workshop-brand")
    db_session.add(brand)
    await db_session.flush()
    filament = Filament(brand_id=brand.id, name="PETG", slug="workshop-petg", material_type="PETG")
    db_session.add(filament)
    await db_session.flush()
    # The owner's own tuning, never published.
    preset = Preset(
        filament_id=filament.id, user_id=admin_user.id, name="Owner PETG on the Voron",
        extruder_temp=240.0, bed_temp=80.0, active=True,
        moderation_status=PresetModerationStatus.PENDING,
    )
    db_session.add(preset)
    await db_session.commit()
    spool = await _spool(db_session, admin_user)

    printer_id, slot_id = await _printer(client, admin_user, "Voron")
    await _shared_workshop(client, admin_user, auth_user, printer_id)
    card = (await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(auth_user))).json()
    slot = card["material_systems"][0]["slots"][0]
    placed = await client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{slot_id}",
        headers=_as(auth_user),
        json={**_put({**slot, "spool_id": None}, spool), "preset_id": preset.id},
    )
    assert placed.status_code == 200, placed.text

    # The member's printer list shows what sits in the shared slot, not an
    # unknown spool.
    held = await client.get("/api/v1/workshop/held-spools", headers=_as(auth_user))
    assert spool in [item["id"] for item in held.json()]

    member_plan = await SyncOrchestrator(db_session)._get_filament_presets(auth_user.id, since=None)
    assert preset.id in [item["id"] for item in member_plan]
    outsider_plan = await SyncOrchestrator(db_session)._get_filament_presets(outsider.id, since=None)
    assert preset.id not in [item["id"] for item in outsider_plan]

    async def exported(user: User) -> bool:
        answer = await client.post(
            "/api/v1/orcaslicer/presets/batch-export",
            headers=_as(user), json={"preset_ids": [preset.id]},
        )
        assert answer.status_code == 200, answer.text
        return answer.json()["profiles"][0]["config"] is not None

    assert await exported(auth_user)
    assert not await exported(outsider)


async def test_a_member_corrects_what_is_left_on_a_shared_spool_and_the_history_says_who(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    printer_id, _slot = await _printer(client, admin_user, "Voron")
    spool_id = await _spool(db_session, admin_user)
    await _shared_workshop(client, admin_user, auth_user, printer_id)

    corrected = await client.put(
        f"/api/v1/workshop/spools/{spool_id}/remaining",
        headers=_as(auth_user), json={"remaining_weight_g": 640, "expected_used_weight_g": 0},
    )
    assert corrected.status_code == 200, corrected.text
    assert (corrected.json()["remaining_weight_g"], corrected.json()["price"]) == (640, None)

    # Someone changed it meanwhile: the stale correction does not overwrite it.
    stale = await client.put(
        f"/api/v1/workshop/spools/{spool_id}/remaining",
        headers=_as(auth_user), json={"remaining_weight_g": 500, "expected_used_weight_g": 0},
    )
    assert stale.status_code == 409

    (event,) = (
        await client.get(f"/api/v1/spools/{spool_id}/usage", headers=_as(admin_user))
    ).json()
    assert (event["delta_weight_g"], event["actor_name"]) == (360, "authuser")

    # A closed shelf cannot be corrected, nor the person's own spool through this path.
    await client.patch("/api/v1/workshop/me", headers=_as(admin_user), json={"share_spools": False})
    closed = await client.put(
        f"/api/v1/workshop/spools/{spool_id}/remaining",
        headers=_as(auth_user), json={"remaining_weight_g": 600, "expected_used_weight_g": 360},
    )
    own = await client.put(
        f"/api/v1/workshop/spools/{spool_id}/remaining",
        headers=_as(admin_user), json={"remaining_weight_g": 600, "expected_used_weight_g": 360},
    )
    assert (closed.status_code, own.status_code) == (404, 404)
