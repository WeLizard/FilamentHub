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
    member_spool = await _spool(db_session, auth_user)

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

    # The owner's own endpoints stay closed to the member.
    assert (
        await client.get(f"/api/v1/physical-printers/{shared_id}", headers=_as(auth_user))
    ).status_code == 404
    assert (await client.get("/api/v1/physical-printers", headers=_as(auth_user))).json() == []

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

    # A spool from another account does not go into this printer.
    slot = placed.json()["material_systems"][0]["slots"][0]
    foreign = await client.patch(
        f"/api/v1/workshop/printers/{shared_id}/material-slots/{shared_slot}",
        headers=_as(auth_user), json=_put(slot, member_spool),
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
