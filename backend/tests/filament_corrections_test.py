"""Owner review queue for shared filament correction requests."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.filament import Filament
from app.models.filament_correction_request import FilamentCorrectionRequest

pytestmark = pytest.mark.asyncio
QUEUE = "/api/v1/admin/filament-corrections"


async def _request(db: AsyncSession) -> tuple[Filament, FilamentCorrectionRequest]:
    brand = Brand(name="Correction Queue", slug="correction-queue", active=True)
    db.add(brand)
    await db.flush()
    filament = Filament(
        brand_id=brand.id,
        name="PLA White",
        slug="pla-white",
        material_type="PLA",
        color_hex=None,
        visual_settings={"finish": "matte", "transparency": False},
    )
    db.add(filament)
    await db.flush()
    request = FilamentCorrectionRequest(
        filament_id=filament.id,
        filament_name=filament.name,
        link="/brands/correction-queue/filaments/pla-white",
        request_message="Please add #FFFFFF. Source: https://maker.example/pla",
        requester_name="Test User",
        source_urls=["https://maker.example/pla"],
        dedupe_key=f"request-{filament.id}",
        original_color_hex=None,
        original_transparency=False,
    )
    db.add(request)
    await db.commit()
    await db.refresh(filament)
    await db.refresh(request)
    return filament, request


async def test_admin_can_review_and_apply_request_once(
    admin_client: AsyncClient, db_session: AsyncSession
) -> None:
    filament, request = await _request(db_session)

    response = await admin_client.get(QUEUE)

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["request_message"].endswith(
        "https://maker.example/pla"
    )
    assert response.json()["items"][0]["source_urls"] == [
        "https://maker.example/pla"
    ]

    applied = await admin_client.post(
        f"{QUEUE}/{request.id}/resolve",
        json={
            "action": "apply",
            "color_hex": "#ffffff",
            "transparency": True,
            "reason": "Verified against the maker page.",
        },
    )

    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    assert applied.json()["resolution_reason"] == "Verified against the maker page."
    await db_session.refresh(filament)
    assert filament.color_hex == "#FFFFFF"
    assert filament.visual_settings == {"finish": "matte", "transparency": True}

    repeated = await admin_client.post(
        f"{QUEUE}/{request.id}/resolve", json={"action": "reject"}
    )
    assert repeated.status_code == 409


async def test_stale_request_remains_pending_and_can_be_rejected(
    admin_client: AsyncClient, db_session: AsyncSession
) -> None:
    filament, request = await _request(db_session)
    filament.color_hex = "#222222"
    await db_session.commit()

    stale = await admin_client.post(
        f"{QUEUE}/{request.id}/resolve",
        json={"action": "apply", "color_hex": "#FFFFFF"},
    )
    assert stale.status_code == 409
    await db_session.refresh(request)
    assert request.status == "pending"

    rejected = await admin_client.post(
        f"{QUEUE}/{request.id}/resolve",
        json={"action": "reject", "reason": "The source does not support the claim."},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert await db_session.scalar(
        select(FilamentCorrectionRequest.status).where(
            FilamentCorrectionRequest.id == request.id
        )
    ) == "rejected"
