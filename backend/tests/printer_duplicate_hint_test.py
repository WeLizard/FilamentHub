"""«Похоже, это один принтер»: a farm is not asked, a real duplicate still is."""

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.print_job import PrintJob, PrintJobStatus
from app.models.user import User
from app.models.user_printer_device import UserPrinterDevice
from app.models.workshop import WORKSHOP_ROLE_ADMIN, WORKSHOP_ROLE_MEMBER, Workshop, WorkshopMember
from app.services.printer_merge_service import merge_printers, preview_printer_merge
from tests.workshop_printer_merge_test import _headers, _user

DAY = datetime.now(timezone.utc).replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(days=3)
URL = "/api/v1/physical-printers/duplicates"


async def _cards(db: AsyncSession, user: User, count: int) -> list[UserPrinterDevice]:
    cards = [UserPrinterDevice(user_id=user.id, name=f"P1S {i}", confirmed_at=DAY) for i in range(count)]
    db.add_all(cards)
    await db.flush()
    return cards


def _print(card, file_name: str, start_min: float, end_min: float, *, duration_min=None, source="printer_bridge"):
    return PrintJob(
        user_id=card.user_id, physical_printer_id=card.id, title=file_name, source=source,
        status=PrintJobStatus.completed, source_ref=f"{card.id}:{file_name}:{start_min}",
        source_payload_hash="a" * 64, file_name_snapshot=file_name,
        started_at=DAY + timedelta(minutes=start_min), finished_at=DAY + timedelta(minutes=end_min),
        actual_duration_s=duration_min * 60 if duration_min else None,
    )


async def _asked(client: AsyncClient, user: User) -> list[list[int]]:
    response = await client.get(URL, headers=_headers(user))
    assert response.status_code == 200, response.text
    return [pair["printer_ids"] for pair in response.json()]


@pytest.mark.asyncio
async def test_a_farm_is_not_taken_for_one_printer(client: AsyncClient, db_session: AsyncSession):
    farm = await _user(db_session, "farm")
    a, b, c, d = await _cards(db_session, farm, 4)
    db_session.add_all([
        # A batch started by hand, one machine after another.
        _print(a, "clip.3mf", 0, 60), _print(b, "clip.3mf", 4, 64), _print(c, "clip.3mf", 8, 68),
        # A and D share a file once, and once work on different ones side by side.
        _print(a, "lid.3mf", 200, 260), _print(d, "lid.3mf", 201, 261),
        _print(a, "box.3mf", 300, 420), _print(d, "pin.3mf", 330, 350),
    ])
    await db_session.commit()

    assert await _asked(client, farm) == []


@pytest.mark.asyncio
async def test_a_late_end_does_not_hide_a_real_duplicate(client: AsyncClient, db_session: AsyncSession):
    """The laptop slept through the end of a print and reported it hours later."""
    person = await _user(db_session, "two-orcas")
    a, b = await _cards(db_session, person, 2)
    db_session.add_all([
        _print(a, "lid.3mf", 0, 60), _print(b, "lid.3mf", 0.5, 60),
        # Only one computer saw this one; the print itself took an hour.
        _print(a, "box.3mf", 100, 600, duration_min=60), _print(b, "pin.3mf", 200, 230),
        # Both saw this one, and one of them learnt the end late.
        _print(a, "cup.3mf", 700, 1200), _print(b, "cup.3mf", 700.5, 760), _print(b, "cap.3mf", 800, 830),
        # Kept by hand: the times are the person's clicks.
        _print(a, "order 12", 1300, 1500, source="manual"), _print(b, "vase.3mf", 1320, 1400),
    ])
    await db_session.commit()

    assert await _asked(client, person) == [[a.id, b.id]]


@pytest.mark.asyncio
async def test_the_answer_different_printers_is_asked_once(client: AsyncClient, db_session: AsyncSession):
    owner, member = await _user(db_session, "owner"), await _user(db_session, "member")
    stranger = await _user(db_session, "stranger")
    workshop = Workshop(created_by_user_id=owner.id)
    db_session.add(workshop)
    await db_session.flush()
    db_session.add_all([
        WorkshopMember(workshop_id=workshop.id, user_id=owner.id, role=WORKSHOP_ROLE_ADMIN),
        WorkshopMember(workshop_id=workshop.id, user_id=member.id, role=WORKSHOP_ROLE_MEMBER),
    ])
    a, b, again = await _cards(db_session, owner, 3)
    ids = [a.id, b.id]
    db_session.add_all([
        _print(a, "lid.3mf", 0, 60), _print(b, "lid.3mf", 1, 61),
        _print(b, "cup.3mf", 100, 160), _print(again, "cup.3mf", 100.5, 160),
    ])
    await db_session.commit()
    a_id, b_id, again_id = a.id, b.id, again.id
    assert await _asked(client, owner) == [[a_id, b_id], [b_id, again_id]]

    async def answer(user: User, printer_ids: list[int]) -> int:
        body = {"printer_ids": printer_ids}
        return (await client.post(f"{URL}/different", json=body, headers=_headers(user))).status_code

    assert await answer(stranger, ids) == 404
    assert await answer(owner, [a_id, a_id]) == 422
    assert [await answer(owner, [b_id, a_id]), await answer(owner, ids)] == [204, 204]
    assert await _asked(client, owner) == [[b_id, again_id]]
    assert await _asked(client, member) == [[b_id, again_id]]

    # B's prints move onto its second card: "A is another machine" moves with them.
    preview = await preview_printer_merge(db_session, owner.id, b_id, again_id)
    assert preview["allowed"], preview
    await merge_printers(db_session, owner.id, b_id, again_id, preview["revision"])
    await db_session.commit()
    assert await _asked(client, owner) == []
