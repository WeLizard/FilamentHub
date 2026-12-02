"""The free tier's printer boundary in observation mode: it informs and restricts nothing."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.services import subscription_service

pytestmark = pytest.mark.asyncio


def _as(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token({"sub": user.email})}


@pytest.fixture(autouse=True)
def _own_settings(monkeypatch):
    # The settings are cached per process; a test must not leave its mode behind.
    monkeypatch.setattr(
        subscription_service, "_settings_cache", dict(subscription_service._settings_cache)
    )


async def test_the_boundary_tells_the_person_once_and_never_refuses_a_printer(
    client: AsyncClient, db_session: AsyncSession, admin_user: User, auth_user: User,
):
    path = "/api/v1/subscription/printer-limit"
    # Switched off, as it ships: nothing is counted or shown.
    silent = (await client.get(path, headers=_as(auth_user))).json()
    assert (silent["mode"], silent["over_limit"], silent["notice_pending"]) == ("off", False, False)

    # Only an administrator moves the switch, and enforcing is not on offer yet.
    settings = {"mode": "observe", "free_printers": 2}
    assert (
        await client.put("/api/v1/admin/printer-limit", headers=_as(auth_user), json=settings)
    ).status_code == 403
    assert (
        await client.put(
            "/api/v1/admin/printer-limit", headers=_as(admin_user),
            json={"mode": "enforce", "free_printers": 2},
        )
    ).status_code == 422
    saved = await client.put("/api/v1/admin/printer-limit", headers=_as(admin_user), json=settings)
    assert saved.status_code == 200 and saved.json() == settings

    for number in range(2):
        created = await client.post(
            "/api/v1/physical-printers", headers=_as(auth_user), json={"name": f"Printer {number}"}
        )
        assert created.status_code == 201
    # A card the plugin made from an OrcaSlicer profile is not a live printer,
    # and neither is anyone else's.
    db_session.add(UserPrinterDevice(user_id=auth_user.id, name="Seen in OrcaSlicer", supports_hh=False))
    await db_session.commit()
    await client.post("/api/v1/physical-printers", headers=_as(admin_user), json={"name": "Not mine"})
    at_the_number = (await client.get(path, headers=_as(auth_user))).json()
    assert (at_the_number["live_printers"], at_the_number["over_limit"]) == (2, False)

    # One more than the free tier is meant for: still created, and the person is told.
    third = await client.post(
        "/api/v1/physical-printers", headers=_as(auth_user), json={"name": "Printer 2"}
    )
    assert third.status_code == 201
    over = (await client.get(path, headers=_as(auth_user))).json()
    assert over == {
        "mode": "observe", "free_printers": 2, "live_printers": 3,
        "over_limit": True, "notice_pending": True,
    }

    seen = await client.post(path + "/notice-seen", headers=_as(auth_user))
    assert seen.status_code == 200 and seen.json()["notice_pending"] is False
    # Told once: a fourth printer does not bring the message back.
    await client.post("/api/v1/physical-printers", headers=_as(auth_user), json={"name": "Printer 3"})
    later = (await client.get(path, headers=_as(auth_user))).json()
    assert (later["live_printers"], later["over_limit"], later["notice_pending"]) == (4, True, False)
