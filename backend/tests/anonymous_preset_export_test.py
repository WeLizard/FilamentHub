"""Signed-out readers can download exactly what the public catalog shows."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.filament import Filament
from app.models.preset import Preset, PresetModerationStatus
from app.services.preset_publication import apply_managed_orca_identity


async def _preset(
    db: AsyncSession,
    suffix: str,
    *,
    status: PresetModerationStatus = PresetModerationStatus.APPROVED,
    preset_active: bool = True,
    filament_active: bool = True,
) -> Preset:
    brand = Brand(name=f"Anon Brand {suffix}", slug=f"anon-brand-{suffix}", active=True)
    db.add(brand)
    await db.flush()
    filament = Filament(
        brand_id=brand.id,
        name=f"Anon PLA {suffix}",
        slug=f"anon-pla-{suffix}",
        material_type="PLA",
        diameter=1.75,
        active=filament_active,
    )
    db.add(filament)
    await db.flush()
    preset = Preset(
        filament_id=filament.id,
        name=f"Anon preset {suffix}",
        is_official=False,
        extruder_temp=210,
        bed_temp=60,
        orcaslicer_settings={"nozzle_temperature": ["210"]},
        moderation_status=status,
        active=preset_active,
    )
    db.add(preset)
    await db.flush()
    apply_managed_orca_identity(preset)
    await db.commit()
    return preset


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [PresetModerationStatus.APPROVED, PresetModerationStatus.AUTO_GENERATED]
)
async def test_signed_out_reader_downloads_a_public_preset(
    client: AsyncClient, db_session: AsyncSession, status: PresetModerationStatus
):
    preset = await _preset(db_session, f"public-{status.value}", status=status)

    exported = await client.get(f"/api/v1/presets/{preset.id}/export/orcaslicer.json")
    info = await client.get(f"/api/v1/presets/{preset.id}/export/orcaslicer.info")

    assert exported.status_code == 200, exported.text
    body = exported.json()
    assert body["bundle_id"] == f"filamenthub:{preset.id}"
    assert body["fhub_id"] == str(preset.id)
    assert info.status_code == 200, info.text
    assert f"sync_info = filamenthub:preset:{preset.id}" in info.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("suffix", "options"),
    [
        ("pending", {"status": PresetModerationStatus.PENDING}),
        ("rejected", {"status": PresetModerationStatus.REJECTED}),
        ("draft", {"status": PresetModerationStatus.NOT_REQUIRED}),
        ("inactive", {"preset_active": False}),
        ("hidden-filament", {"filament_active": False}),
    ],
)
async def test_signed_out_reader_cannot_download_what_the_catalog_hides(
    client: AsyncClient, db_session: AsyncSession, suffix: str, options: dict
):
    preset = await _preset(db_session, f"hidden-{suffix}", **options)

    exported = await client.get(f"/api/v1/presets/{preset.id}/export/orcaslicer.json")
    info = await client.get(f"/api/v1/presets/{preset.id}/export/orcaslicer.info")

    assert exported.status_code == 404
    assert info.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [PresetModerationStatus.PENDING, PresetModerationStatus.REJECTED]
)
async def test_an_unpublished_preset_is_closed_to_others_with_its_files(
    auth_client: AsyncClient, auth_user, db_session: AsyncSession,
    status: PresetModerationStatus,
):
    """Its page was closed to a stranger while both of its files were given out."""
    preset = await _preset(db_session, f"waiting-{status.value}", status=status)
    paths = [f"/api/v1/presets/{preset.id}" + tail for tail in (
        "", "/export/orcaslicer.json", "/export/orcaslicer.info",
    )]

    assert [(await auth_client.get(path)).status_code for path in paths] == [404] * 3

    preset.user_id = auth_user.id
    await db_session.commit()
    assert [(await auth_client.get(path)).status_code for path in paths] == [200] * 3


@pytest.mark.asyncio
async def test_a_bad_token_is_rejected_rather_than_treated_as_anonymous(
    client: AsyncClient, db_session: AsyncSession
):
    preset = await _preset(db_session, "bad-token")

    exported = await client.get(
        f"/api/v1/presets/{preset.id}/export/orcaslicer.json",
        headers={"Authorization": "Bearer not-a-real-token"},
    )

    assert exported.status_code == 401
