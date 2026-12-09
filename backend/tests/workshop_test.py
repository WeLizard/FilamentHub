"""The family workshop: its members have one set of printers and spools."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.notification import Notification, NotificationType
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


async def _workshop(client: AsyncClient, admin_user: User, auth_user: User) -> None:
    assert (await client.post("/api/v1/workshop", headers=_as(admin_user))).status_code == 201
    await _join(client, admin_user, auth_user)


async def _held_by(db: AsyncSession, user_id: int) -> set[int]:
    rows = await db.execute(select(UserSpool.id).where(held_spool_filter(user_id)))
    return set(rows.scalars().all())


async def _state(db: AsyncSession, spool_id: int) -> UserSpoolState:
    # Column reads go to the database; nothing cached in the session is trusted.
    return (await db.execute(select(UserSpool.state).where(UserSpool.id == spool_id))).scalar_one()


async def _slot(client: AsyncClient, user: User, printer_id: int) -> dict:
    card = await client.get(f"/api/v1/physical-printers/{printer_id}", headers=_as(user))
    assert card.status_code == 200, card.text
    slot = card.json()["material_systems"][0]["slots"][0]
    assignment = slot["assignment"] or {}
    return {
        "assignment_revision": slot["assignment_revision"],
        "spool_id": assignment.get("spool_id"),
    }


async def _place(
    client: AsyncClient, user: User, printer_id: int, slot_id: int, spool_id: int | None
):
    slot = await _slot(client, user, printer_id)
    return await client.patch(
        f"/api/v1/physical-printers/{printer_id}/material-slots/{slot_id}",
        headers=_as(user), json={**_put(slot, spool_id), "preset_id": None},
    )


async def test_members_have_one_set_of_printers_and_spools(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    """Owner decision 2026-12-09: in a workshop everything is common, marked whose it is."""
    outsider = await _person(db_session, "outsider")
    printer_id, slot_id = await _printer(client, admin_user, "Voron")
    owner_spool = await _spool(db_session, admin_user)
    member_spool = await _spool(db_session, auth_user)
    outsider_spool = await _spool(db_session, outsider)
    printer = await db_session.get(UserPrinterDevice, printer_id)
    printer.printer_hostname = "voron.local"
    await db_session.commit()
    await _workshop(client, admin_user, auth_user)

    # The owner's printer is in the member's list, without switching anything on.
    for path in ("/api/v1/physical-printers", "/api/v1/physical-printers/feed"):
        body = (await client.get(path, headers=_as(auth_user))).json()
        (card,) = body if isinstance(body, list) else body["items"]
        assert (card["id"], card["is_mine"], card["owner_name"]) == (printer_id, False, "adminuser")
        # How the printer is reached stays with its owner.
        assert (card["printer_hostname"], card["has_api_key"]) == (None, False)

    # Both shelves list both spools, in full, the other's marked with its owner.
    for viewer, other_spool, other_name in (
        (auth_user, owner_spool, "adminuser"), (admin_user, member_spool, "authuser"),
    ):
        feed = (await client.get("/api/v1/spools/feed", headers=_as(viewer))).json()
        by_id = {item["id"]: item for item in feed["items"]}
        assert set(by_id) == {owner_spool, member_spool}
        assert (by_id[other_spool]["owner_name"], by_id[other_spool]["price"]) == (
            other_name, 1990.0
        )
        listed = (await client.get("/api/v1/spools", headers=_as(viewer))).json()
        assert {item["id"] for item in listed} == {owner_spool, member_spool}

    # The member puts their spool into the owner's printer by the ordinary route.
    placed = await _place(client, auth_user, printer_id, slot_id, member_spool)
    assert placed.status_code == 200, placed.text
    assert await _state(db_session, member_spool) == UserSpoolState.active
    # A spool from outside the workshop does not go in.
    assert (await _place(client, auth_user, printer_id, slot_id, outsider_spool)).status_code == 404

    # Any member sets the printer up; removing it and its money stay the owner's.
    renamed = await client.patch(
        f"/api/v1/physical-printers/{printer_id}", headers=_as(auth_user), json={"name": "Voron 2.4"}
    )
    assert renamed.status_code == 200, renamed.text
    assert (
        await client.delete(f"/api/v1/physical-printers/{printer_id}", headers=_as(auth_user))
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/physical-printers/{printer_id}/economics",
            headers=_as(auth_user), json={"purchase_cost": 1},
        )
    ).status_code == 404

    # Outside the workshop none of it exists.
    assert (await client.get("/api/v1/physical-printers", headers=_as(outsider))).json() == []
    assert [item["id"] for item in (
        await client.get("/api/v1/spools/feed", headers=_as(outsider))
    ).json()["items"]] == [outsider_spool]
    for path in (f"/api/v1/physical-printers/{printer_id}", f"/api/v1/spools/{owner_spool}"):
        assert (await client.get(path, headers=_as(outsider))).status_code == 404


async def test_a_member_works_on_anothers_spool_and_deletion_follows_the_role(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    """Owner decision 2026-12-09: whether someone else's spool may be deleted is the role's."""
    owner_spool = await _spool(db_session, admin_user)
    member_spool = await _spool(db_session, auth_user)
    await _workshop(client, admin_user, auth_user)

    edited = await client.patch(
        f"/api/v1/spools/{owner_spool}", headers=_as(auth_user), json={"used_weight_g": 360},
    )
    assert edited.status_code == 200, edited.text
    used = await client.post(
        f"/api/v1/spools/{owner_spool}/use", headers=_as(auth_user), json={"delta_weight_g": 40},
    )
    assert used.status_code == 200, used.text
    assert used.json()["remaining_weight_g"] == 600
    # The owner's history says who did it.
    history = (await client.get(f"/api/v1/spools/{owner_spool}/usage", headers=_as(admin_user))).json()
    assert {event["actor_name"] for event in history} == {"authuser"}

    # A plain member does not delete another's spool; an administrator does.
    refused = await client.delete(f"/api/v1/spools/{owner_spool}", headers=_as(auth_user))
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "ERR_WORKSHOP_ADMIN_REQUIRED"
    assert (
        await client.delete(f"/api/v1/spools/{member_spool}", headers=_as(admin_user))
    ).status_code == 204
    assert await db_session.scalar(select(UserSpool.id).where(UserSpool.id == member_spool)) is None


async def test_leaving_takes_ones_own_back(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    owner_id = admin_user.id
    printer_id, slot_id = await _printer(client, admin_user, "Voron")
    member_printer, _member_slot = await _printer(client, auth_user, "Member printer")
    member_spool = await _spool(db_session, auth_user)
    await _workshop(client, admin_user, auth_user)
    assert (await _place(client, auth_user, printer_id, slot_id, member_spool)).status_code == 200
    folder = await client.post(
        "/api/v1/spools/collections", headers=_as(admin_user), json={"name": "Shelf A"}
    )
    assert folder.status_code == 201, folder.text
    folder_id = folder.json()["id"]
    filed = await client.post(
        f"/api/v1/spools/collections/{folder_id}/members",
        headers=_as(admin_user), json={"add": [member_spool], "remove": []},
    )
    assert filed.status_code == 200, filed.text

    overview = (await client.get("/api/v1/workshop", headers=_as(admin_user))).json()
    member = next(item for item in overview["workshop"]["members"] if not item["is_me"])
    removed = await client.delete(f"/api/v1/workshop/members/{member['id']}", headers=_as(admin_user))
    assert removed.status_code == 200, removed.text

    # The member's spool left the owner's slot and folder and is on their own shelf.
    assert await _held_by(db_session, owner_id) == set()
    assert await _state(db_session, member_spool) == UserSpoolState.shelf
    assert (await _slot(client, admin_user, printer_id))["spool_id"] is None
    (folder_after,) = (
        await client.get("/api/v1/spools/collections", headers=_as(admin_user))
    ).json()
    assert folder_after["spool_count"] == 0
    # Each sees only their own again.
    assert [item["id"] for item in (
        await client.get("/api/v1/physical-printers", headers=_as(auth_user))
    ).json()] == [member_printer]
    assert (await client.get("/api/v1/spools/feed", headers=_as(admin_user))).json()["items"] == []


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

    # A member does not invite.
    assert (
        await client.post(
            "/api/v1/workshop/invites", headers=_as(auth_user), json={"email": "x@example.com"}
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
    await _workshop(client, admin_user, auth_user)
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


async def test_the_household_shares_the_printer_api_spending_alerts_and_print_history(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    """Owner decision 2026-12-09: one printer at home, so everything around it is common.

    The printer reads every member's spool through the Spoolman-compatible API,
    finds a tag a member linked, the money spent is the household's, a spool
    running low is told to everyone and the print history is one.
    """
    outsider = await _person(db_session, "outsider")
    printer_id, _slot_id = await _printer(client, admin_user, "Voron")
    printer = await db_session.get(UserPrinterDevice, printer_id)
    printer.api_key = "household_printer_key"
    member_device = UserPrinterDevice(
        user_id=auth_user.id, name="Member Mini", device_fingerprint="member-mini",
        api_key="member_printer_key",
    )
    db_session.add(member_device)
    await db_session.commit()
    owner_spool = await _spool(db_session, admin_user)
    member_spool = await _spool(db_session, auth_user)
    await _spool(db_session, outsider)
    await _workshop(client, admin_user, auth_user)
    api = "/api/v1/spool_compat/household_printer_key/v1"

    # The owner's printer lists and reads the member's spool.
    listed = await client.get(f"{api}/spool")
    assert listed.status_code == 200, listed.text
    assert {item["id"] for item in listed.json()} == {owner_spool, member_spool}
    assert (await client.get(f"{api}/spool/{member_spool}")).status_code == 200

    # A tag the member linked on the site is found by the owner's printer.
    tagged = await client.post(
        f"/api/v1/spool_compat/member_printer_key/v1/spool/{member_spool}/tag",
        json={"uid": "04A1B2C3D4E5F6"},
    )
    assert tagged.status_code == 201, tagged.text
    found = await client.get(f"{api}/spool", params={"tag": "04A1B2C3D4E5F6"})
    assert [item["id"] for item in found.json()] == [member_spool]

    # The printer records what it used from the member's spool.
    used = await client.put(f"{api}/spool/{member_spool}/use", json={"use_weight": 25})
    assert used.status_code == 200, used.text
    assert used.json()["used_weight"] == pytest.approx(25)

    # Deletion follows the role: the member's printer may not remove the owner's spool.
    refused = await client.delete(f"/api/v1/spool_compat/member_printer_key/v1/spool/{owner_spool}")
    assert refused.status_code == 403

    # The money is the household's.
    spending = await client.get("/api/v1/spools/spending", headers=_as(admin_user))
    assert spending.status_code == 200, spending.text
    assert spending.json()["unpriced"]["spools_total"] == 2

    # A rule the owner sets on the member's spool fires for both of them.
    rule = await client.put(
        "/api/v1/stock-alerts/rules", headers=_as(admin_user),
        json={"scope": "spool", "spool_id": member_spool, "threshold_g": 500},
    )
    assert rule.status_code == 200, rule.text
    rules = await client.get("/api/v1/stock-alerts/rules", headers=_as(auth_user))
    assert [item["spool_id"] for item in rules.json()["rules"]] == [member_spool]
    dropped = await client.post(
        f"/api/v1/spools/{member_spool}/use", headers=_as(admin_user), json={"delta_weight_g": 600},
    )
    assert dropped.status_code == 200, dropped.text
    told = await db_session.execute(
        select(Notification.user_id).where(Notification.type == NotificationType.LOW_STOCK_SPOOL)
    )
    assert sorted(told.scalars()) == sorted([admin_user.id, auth_user.id])

    # A print the member runs on the owner's printer is in the owner's history.
    job = await client.post(
        "/api/v1/print-jobs", headers=_as(auth_user),
        json={
            "idempotency_key": "household-print-1", "title": "Bracket",
            "physical_printer_id": printer_id, "materials": [{"spool_id": member_spool}],
        },
    )
    assert job.status_code == 201, job.text
    history = await client.get("/api/v1/print-jobs", headers=_as(admin_user))
    assert [item["id"] for item in history.json()["items"]] == [job.json()["id"]]

    # Nothing of it reaches someone outside the workshop.
    assert (await client.get("/api/v1/print-jobs", headers=_as(outsider))).json()["items"] == []
    outside = await client.get("/api/v1/spools/spending", headers=_as(outsider))
    assert outside.json()["unpriced"]["spools_total"] == 1
