"""A spool's consumption has to be traceable, not just counted."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState


async def test_estimate_that_did_not_debit_cannot_return_material(
    auth_client, auth_user, db_session
):
    spool = await _spool(db_session, auth_user.id)
    spool.used_weight_g = 100
    estimate = PresetUsageEvent(
        user_id=auth_user.id, spool_id=spool.id,
        event_type=PresetUsageEventType.print_estimate,
        delta_weight_g=20, remaining_weight_g=None,
    )
    db_session.add(estimate)
    await db_session.commit()
    from fastapi import HTTPException

    from app.services.spool_usage_service import revert_spool_usage

    with pytest.raises(HTTPException) as error:
        await revert_spool_usage(
            db_session, user_id=auth_user.id, spool_id=spool.id, event_id=estimate.id
        )
    assert error.value.detail["code"] == "ERR_USAGE_EVENT_NOT_REVERTIBLE"
    assert spool.used_weight_g == 100


async def test_opening_balance_is_recorded_without_claiming_a_print(
    auth_client, auth_user, db_session
):
    created = await auth_client.post(
        "/api/v1/spools", json={"initial_weight_g": 1000, "used_weight_g": 5}
    )
    assert created.status_code == 201, created.text
    history = await auth_client.get(f"/api/v1/spools/{created.json()['id']}/usage")
    assert history.status_code == 200
    event, = history.json()
    assert event["event_type"] == "reconcile_adjust"
    assert event["remaining_weight_g"] == 995
    assert event["meta"]["reason"] == "opening_balance"
    assert event["job_ref"] is None


async def _spool(db: AsyncSession, user_id: int) -> UserSpool:
    spool = UserSpool(
        user_id=user_id,
        initial_weight_g=1000,
        used_weight_g=0,
        state=UserSpoolState.active,
        source="manual",
    )
    db.add(spool)
    await db.commit()
    await db.refresh(spool)
    return spool


@pytest.mark.asyncio
async def test_writing_off_by_hand_leaves_a_record(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    spool = await _spool(db_session, auth_user.id)

    used = await auth_client.post(
        f"/api/v1/spools/{spool.id}/use", json={"delta_weight_g": 120}
    )
    assert used.status_code == 200

    history = await auth_client.get(f"/api/v1/spools/{spool.id}/usage")
    assert history.status_code == 200
    events = history.json()
    assert len(events) == 1
    assert events[0]["event_type"] == "manual_adjust"
    assert events[0]["delta_weight_g"] == 120
    # Without the remaining weight the history cannot be read without replaying
    # every earlier row.
    assert events[0]["remaining_weight_g"] == 880
    assert events[0]["device_name"] is None


@pytest.mark.asyncio
async def test_history_belongs_to_its_owner(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    stranger = User(
        email="usage-stranger@example.com",
        username="usage_stranger",
        password_hash="$2b$12$test",
        active=True,
    )
    db_session.add(stranger)
    await db_session.commit()
    await db_session.refresh(stranger)
    spool = await _spool(db_session, stranger.id)

    hidden = await auth_client.get(f"/api/v1/spools/{spool.id}/usage")
    assert hidden.status_code == 404


@pytest.mark.asyncio
async def test_a_spool_never_owes_more_than_it_held(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    """A stale form must not silently debit a smaller amount."""
    spool = await _spool(db_session, auth_user.id)
    path = f"/api/v1/spools/{spool.id}"
    first = await auth_client.post(f"{path}/use", json={"delta_weight_g": 980})
    assert first.status_code == 200

    conflict = await auth_client.post(f"{path}/use", json={"delta_weight_g": 50})
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {
        "code": "ERR_SPOOL_WEIGHT_CONFLICT", "params": {"remaining_weight_g": 20}
    }
    await db_session.refresh(spool)
    assert spool.used_weight_g == 980
    assert spool.remaining_weight_g == 20
    assert spool.state == UserSpoolState.active
    events = (await auth_client.get(f"{path}/usage")).json()
    assert [event["delta_weight_g"] for event in events] == [980]

    retry = await auth_client.post(f"{path}/use", json={"delta_weight_g": 20})
    assert retry.status_code == 200

    await db_session.refresh(spool)
    assert spool.used_weight_g == 1000
    assert spool.remaining_weight_g == 0
    assert spool.state == UserSpoolState.empty

    assert (await auth_client.post(f"{path}/use", json={"delta_weight_g": 1})).status_code == 409
    events = (await auth_client.get(f"{path}/usage")).json()
    assert [event["delta_weight_g"] for event in events] == [20, 980]
    assert events[0]["remaining_weight_g"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [0.5, 0.1, 0.3])
async def test_exact_fractional_writeoff(
    auth_client: AsyncClient, auth_user: User, db_session: AsyncSession, remaining: float,
) -> None:
    spool = await _spool(db_session, auth_user.id)
    path = f"/api/v1/spools/{spool.id}/use"
    first = await auth_client.post(path, json={"delta_weight_g": 1000 - remaining})
    assert first.status_code == 200
    last = await auth_client.post(path, json={"delta_weight_g": remaining})
    assert last.status_code == 200
    assert last.json()["remaining_weight_g"] == 0
    assert last.json()["state"] == "empty"


@pytest.mark.asyncio
async def test_reverting_gives_the_grams_back_once(
    auth_client: AsyncClient,
    auth_user: User,
    db_session: AsyncSession,
) -> None:
    """A wrong write-off has to be undoable, and only once."""
    spool = await _spool(db_session, auth_user.id)
    await auth_client.post(f"/api/v1/spools/{spool.id}/use", json={"delta_weight_g": 200})
    event_id = (await auth_client.get(f"/api/v1/spools/{spool.id}/usage")).json()[0]["id"]

    reverted = await auth_client.post(
        f"/api/v1/spools/{spool.id}/usage/{event_id}/revert"
    )
    assert reverted.status_code == 200
    assert reverted.json()["delta_weight_g"] == -200
    assert reverted.json()["remaining_weight_g"] == 1000

    await db_session.refresh(spool)
    assert spool.used_weight_g == 0

    again = await auth_client.post(f"/api/v1/spools/{spool.id}/usage/{event_id}/revert")
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "ERR_USAGE_EVENT_ALREADY_REVERTED"
    await db_session.refresh(spool)
    assert spool.used_weight_g == 0
