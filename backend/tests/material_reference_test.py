"""Typical material values come from the catalog and the reference, never from code."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.filament import Filament
from app.models.material_property import MaterialProperty
from app.services.material_reference_service import (
    EMPTY_CATALOG_DENSITY_G_CM3,
    load_material_reference,
    reset_material_reference,
)


async def _brands(db: AsyncSession, count: int) -> list[Brand]:
    brands = [Brand(name=f"Reference Brand {i}", slug=f"reference-brand-{i}") for i in range(count)]
    db.add_all(brands)
    await db.flush()
    return brands


def _filament(brand: Brand, material_type: str, n: int, **values) -> Filament:
    return Filament(
        name=f"{material_type} {n}",
        slug=f"{brand.slug}-{material_type.lower().replace(' ', '-')}-{n}",
        brand_id=brand.id,
        material_type=material_type,
        **values,
    )


@pytest.mark.asyncio
async def test_a_value_needs_several_filaments_from_more_than_one_brand(db_session: AsyncSession):
    """One brand's odd cards must not become the typical value of a whole type."""
    (only,) = await _brands(db_session, 1)
    db_session.add_all(
        _filament(only, "PCTG", n, density=1.5, recommended_nozzle_temp_min=250, recommended_nozzle_temp_max=260)
        for n in range(5)
    )
    await db_session.commit()

    typical = (await load_material_reference(db_session)).typical("PCTG")

    assert typical.density is None
    assert typical.nozzle is None


@pytest.mark.asyncio
async def test_the_median_of_published_values_is_the_typical_value(db_session: AsyncSession):
    first, second = await _brands(db_session, 2)
    published = [
        (first, 1.04, 230, 250, 90, 100),
        (first, 1.05, 240, 260, 95, 105),
        (second, 1.06, 240, 270, 100, 110),
        (second, 1.40, 260, 280, 100, 110),  # an outlier the median ignores
    ]
    db_session.add_all(
        _filament(
            brand, "ABS", n,
            density=density,
            recommended_nozzle_temp_min=n_low, recommended_nozzle_temp_max=n_high,
            recommended_bed_temp_min=b_low, recommended_bed_temp_max=b_high,
        )
        for n, (brand, density, n_low, n_high, b_low, b_high) in enumerate(published)
    )
    await db_session.commit()

    reference = await load_material_reference(db_session)
    typical = reference.typical("ABS+")  # a grade of ABS falls back to the base polymer

    assert typical.density is not None and typical.density.value == pytest.approx(1.055)
    assert typical.nozzle is not None and typical.nozzle.value == 255.0
    assert (typical.nozzle.low, typical.nozzle.high) == (240.0, 265.0)
    assert typical.bed is not None and typical.bed.value == 105.0
    assert reference.density("ABS") == pytest.approx(1.055)
    assert reference.temperatures("ABS") == (255.0, 105.0)


@pytest.mark.asyncio
async def test_a_filler_keeps_its_own_density(db_session: AsyncSession):
    """Glass-filled nylon is heavier than plain nylon; the reference keeps them apart."""
    first, second = await _brands(db_session, 2)
    for n, brand in enumerate((first, second, first)):
        db_session.add(_filament(brand, "PA6", n, density=1.14))
        db_session.add(_filament(brand, "PA6-GF", n, density=1.35))
    await db_session.commit()

    reference = await load_material_reference(db_session)

    assert reference.density("PA6") == pytest.approx(1.14)
    assert reference.density("PA6-GF") == pytest.approx(1.35)
    assert reference.density("PA6 GF30") == pytest.approx(1.35)
    # Silk is a look, not a filler: it reads the plain material's value.
    assert reference.density("PA6 Silk") == pytest.approx(1.14)


@pytest.mark.asyncio
async def test_an_administrators_reference_value_wins(db_session: AsyncSession):
    first, second = await _brands(db_session, 2)
    for n, brand in enumerate((first, second, first)):
        db_session.add(_filament(brand, "PETG", n, density=1.27, recommended_nozzle_temp_min=230))
    db_session.add(
        MaterialProperty(
            material_type="PETG", display_name="PETG", density=1.29, print_temp_range="235-255°C"
        )
    )
    await db_session.commit()

    typical = (await load_material_reference(db_session)).typical("PETG")

    assert typical.density is not None
    assert (typical.density.value, typical.density.source) == (1.29, "reference")
    assert typical.nozzle is not None
    assert (typical.nozzle.value, typical.nozzle.low, typical.nozzle.high) == (245.0, 235.0, 255.0)


@pytest.mark.asyncio
async def test_unknown_types_use_the_whole_catalog_and_an_empty_one_still_answers(
    db_session: AsyncSession,
):
    reference = await load_material_reference(db_session)
    assert reference.density("PEBA") == EMPTY_CATALOG_DENSITY_G_CM3

    reset_material_reference()
    first, second = await _brands(db_session, 2)
    for n, brand in enumerate((first, second, first)):
        db_session.add(_filament(brand, "PLA", n, density=1.24, recommended_bed_temp_min=55))
    await db_session.commit()

    reference = await load_material_reference(db_session)
    assert reference.typical("PEBA").density is None
    assert reference.density("PEBA") == pytest.approx(1.24)
    assert reference.temperatures("PEBA")[1] == 55.0


@pytest.mark.asyncio
async def test_forms_read_typical_values_over_http(client: AsyncClient, db_session: AsyncSession):
    first, second = await _brands(db_session, 2)
    for n, brand in enumerate((first, second, first)):
        db_session.add(
            _filament(brand, "TPU", n, density=1.21, recommended_bed_temp_min=30, recommended_bed_temp_max=40)
        )
    await db_session.commit()

    found = await client.get("/api/v1/filaments/material-types/typical", params={"material_type": "TPU 95A"})
    unknown = await client.get("/api/v1/filaments/material-types/typical", params={"material_type": "PEBA"})

    assert found.status_code == 200
    assert found.json()["density"] == pytest.approx(1.21)
    assert found.json()["bed_temp"] == 35.0
    assert found.json()["nozzle_temp"] is None
    assert unknown.status_code == 200
    assert unknown.json()["density"] is None
