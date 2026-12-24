"""Imported spools meet the catalogue: only the right filament, only on request."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.filament import Filament
from app.models.preset import Preset
from app.models.spool_compat_resource import SpoolCompatResource
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState
from app.services.catalog_match_service import CatalogMatcher, SpoolDescription
from app.services.spool_catalog_link_service import catalog_offers, link_offered_spools
from tests.conftest import accepted_legal
from tests.spoolmanager_import_link_test import _scenario
from tests.spoolmanager_import_test import HEADERS, _csv_row


def _filament(filament_id: int, material: str, name: str, color: str | None, hex_: str | None):
    return SimpleNamespace(
        id=filament_id, name=name, material_type=material, color_name=color, color_hex=hex_,
        diameter=1.75, brand=SimpleNamespace(name="Bambu Lab"),
    )


@pytest.mark.parametrize(
    ("filament", "spool", "expected"),
    [
        # The same product, written by another person or in another language.
        (("PLA", "PLA Matte", "Marine Blue", "#008AE0"), ("PLA", "PLA Matte", "Marine Blue", "#0078BF"), True),
        (("ASA", "ASA", "Белый", "#FFFAFA"), ("ASA", "Spool 3", "White", ""), True),
        (("PLA+", "PLA+ 2.0", "Midnight", None), ("PLA", "BambuLab PLA+ 2.0 Midnight - 02", "Midnight", ""), True),
        (("PLA+", "PLA+", "Black", "#000000"), ("PLA+/Pro", "4348", "Black", ""), True),
        # The catalogue says more than the person did: theirs to confirm.
        (("PLA", "PLA Matte", "Charcoal", "#000000"), ("PLA", "Spool 11", "Charcoal", ""), False),
        (("PLA+", "PLA+", "Pink", "#FF66CC"), ("PLA", "Spool 34", "Pink", ""), False),
        # Another colour or another product line, whatever else is equal.
        (("PLA", "Silk PLA", "Silk Gold", "#AA712C"), ("PLA", "Silk PLA", "Silk Purple", "#7B3FA0"), None),
        (("PLA", "PLA Matte", "Red", "#BC2726"), ("PLA", "PLA+ 2.0 High Speed Red", "Red", "#BC2726"), None),
        (("PLA", "PLA", "White", "#FFFFFF"), ("PLA", "Silk PLA", "Silk White", "#F2F2F2"), None),
        (("PLA", "PLA", "Blue", "#0000FF"), ("PLA", "PLA", "Sky Blue", "#87CEEB"), None),
        (("PLA", "PLA", "Red", "#FF0000"), ("PLA", "PLA", "", ""), None),
    ],
)
def test_a_description_is_matched_by_product_and_colour(filament, spool, expected) -> None:
    material, name, color, hex_ = spool
    match = CatalogMatcher([_filament(1, *filament)]).find(
        SpoolDescription("bambulab", material, name, color, hex_, 1.75)
    )
    assert (match.certain if match is not None else None) is expected


def test_two_equal_filaments_are_not_chosen_between() -> None:
    twins = [_filament(number, "PLA", "PLA", "Black", None) for number in (1, 2)]
    assert CatalogMatcher(twins).find(SpoolDescription("Bambu Lab", "PLA", "PLA Black", None, None)) is None


@pytest.mark.asyncio
async def test_an_imported_spool_is_linked_once_its_filament_is_in_the_catalogue(
    auth_client, auth_user, db_session: AsyncSession,
) -> None:
    file = {"file": ("spools.csv", HEADERS + _csv_row(name="Signal Red PETG - 01"), "text/csv")}
    preview = await auth_client.post("/api/v1/spools/import/spoolmanager/preview", files=file)
    fingerprint = preview.json()["rows"][0]["fingerprint"]
    imported = await auth_client.post(
        "/api/v1/spools/import/spoolmanager", files=file,
        data={"selected_fingerprints": f'["{fingerprint}"]'},
    )
    assert imported.status_code == 201, imported.text
    (spool_id,) = imported.json()["created_spool_ids"]
    (draft_id,) = imported.json()["created_draft_ids"]
    assert (await auth_client.get("/api/v1/spools/catalog-offers")).json()["spool_count"] == 0

    brand = Brand(name="Import-Brand", slug="import-brand", active=True)
    filament = Filament(
        brand=brand, name="PETG Signal Red", slug="petg-signal-red", material_type="PETG",
        color_name="Signal Red", color_hex="#FE0000", diameter=1.75, density=1.27,
        spool_weight=1000, active=True,
    )
    stranger = User(
        email="stranger@example.com", username="stranger", password_hash="unused", active=True,
        email_verified=True, **accepted_legal(),
    )
    foreign = UserSpool(
        user=stranger, initial_weight_g=1000, used_weight_g=0, state=UserSpoolState.shelf,
        source="csv_import",
        extra={"vendor": "Import Brand", "material": "PETG", "display_name": "PETG Signal Red"},
    )
    db_session.add_all([filament, foreign])
    await db_session.commit()
    foreign_id, filament_id = foreign.id, filament.id

    offers = (await auth_client.get("/api/v1/spools/catalog-offers")).json()
    assert offers["spool_count"] == 1
    (offer,) = offers["items"]
    assert (offer["spool_ids"], offer["names"], offer["certain"]) == ([spool_id], ["Signal Red PETG"], True)

    async def link(target_id: int) -> list[int]:
        response = await auth_client.post("/api/v1/spools/catalog-links", json={
            "items": [{"filament_id": target_id, "spool_ids": [spool_id, foreign_id, 10_000]}],
        })
        assert response.status_code == 200, response.text
        return response.json()["linked_spool_ids"]

    # Only what was offered is linked, whatever the request says.
    assert await link(filament_id + 1) == []
    assert await link(filament_id) == [spool_id]
    assert await link(filament_id) == []

    db_session.expire_all()
    spool = await db_session.get(UserSpool, spool_id)
    assert spool.filament_id == filament_id
    assert (spool.initial_weight_g, spool.used_weight_g) == (1000.0, 123.4)
    assert (await db_session.get(Preset, draft_id)).filament_id == filament_id
    assert (await db_session.get(UserSpool, foreign_id)).filament_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("whole", [True, False])
async def test_a_material_shared_with_a_printer_is_answered_only_as_a_whole(
    db_session: AsyncSession, whole: bool,
) -> None:
    """A printer keeps the number of an imported material; it must not change meaning by half."""
    user, target, ref, spools, _ = await _scenario(db_session)
    brand = await db_session.get(Brand, target.brand_id)
    ref.latest_payload = {
        "name": "CSV target", "vendor": {"name": brand.name}, "material": "PLA", "color_hex": "0000FF",
    }
    wire_id, ref_id, user_id, target_id = ref.wire_id, ref.id, user.id, target.id
    ids = [spool.id for spool in spools]
    await db_session.commit()
    chosen = ids if whole else ids[:1]

    offers = await catalog_offers(db_session, user_id)
    assert [spool.id for offer in offers for spool in offer.spools] == ids
    assert await link_offered_spools(db_session, user_id, dict.fromkeys(chosen, target_id)) == chosen
    await db_session.commit()

    db_session.expire_all()
    linked = [await db_session.get(UserSpool, spool_id) for spool_id in ids]
    ref = await db_session.get(SpoolCompatResource, ref_id)
    assert ref.wire_id == wire_id
    if whole:
        assert ref.filament_id == target_id
        assert [spool.compat_filament_ref_id for spool in linked] == [ref_id, ref_id]
    else:
        assert ref.filament_id is None
        assert [spool.filament_id for spool in linked] == [target_id, None]
        assert [spool.compat_filament_ref_id for spool in linked] == [None, ref_id]
