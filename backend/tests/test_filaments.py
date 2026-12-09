"""Tests for filaments endpoints."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.brand import Brand
from app.models.brand_territorial_grant import GrantSource
from app.models.filament import Filament
from app.models.filament_country_cell import FilamentCountryCell
from app.models.filament_line import FilamentLine
from app.models.filament_review import FilamentReview
from app.models.preset import Preset, PresetModerationStatus
from app.models.user import User
from app.services.grant_issuing import issue_territorial_grant
from app.services.organization_access import grant_brand_owner_membership


@pytest.mark.asyncio
async def test_list_filaments_empty(client: AsyncClient):
    """Test listing filaments when database is empty."""
    response = await client.get("/api/v1/filaments/")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0
    assert data["items"] == []
    assert data["page"] == 1
    assert data["size"] == 50


@pytest.mark.asyncio
async def test_strict_identity_search_combines_brand_material_and_color(
    client: AsyncClient, db_session: AsyncSession
):
    kingroon = Brand(name="Kingroon", slug="kingroon")
    other = Brand(name="Other", slug="other")
    db_session.add_all([kingroon, other])
    await db_session.flush()
    expected = Filament(brand_id=kingroon.id, name="ASA", slug="asa-black", material_type="ASA", color_name="Black")
    db_session.add_all([
        expected,
        Filament(brand_id=kingroon.id, name="PLA", slug="pla-black", material_type="PLA", color_name="Black"),
        Filament(brand_id=other.id, name="ASA", slug="asa-black", material_type="ASA", color_name="Black"),
    ])
    await db_session.commit()

    response = await client.get(
        "/api/v1/filaments/",
        params={"search_mode": "identity_all", "search": "kingroon asa black", "size": 1},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert [item["id"] for item in response.json()["items"]] == [expected.id]


@pytest.mark.asyncio
async def test_identity_search_ranks_exact_matches_before_pagination(
    client: AsyncClient, db_session: AsyncSession
):
    brand = Brand(name="Север", slug="north")
    other_brand = Brand(name="East", slug="east")
    db_session.add_all([brand, other_brand])
    await db_session.flush()
    line = FilamentLine(brand_id=brand.id, name="Prime")
    db_session.add(line)
    await db_session.flush()

    exact = Filament(
        brand_id=brand.id,
        line_id=line.id,
        name="Zulu Marine",
        slug="zulu-marine",
        material_type="PLA",
        color_name="Blue (Matte)",
        color_hex="#aB1234",
        diameter=1.75,
    )
    partial_all = Filament(
        brand_id=brand.id,
        line_id=line.id,
        name="Alpha Marine",
        slug="alpha-marine",
        material_type="PLA+",
        color_name="Blueberry",
        color_hex="#AB1234",
        diameter=1.75,
    )
    partial_missing = Filament(
        brand_id=brand.id,
        line_id=line.id,
        name="A Marine",
        slug="a-marine",
        material_type="PLA",
        color_name="Yellow",
        color_hex="#FFFF00",
        diameter=1.75,
    )
    unrelated = Filament(
        brand_id=other_brand.id,
        name="Stone",
        slug="stone",
        material_type="ABS",
        diameter=2.85,
    )
    db_session.add_all([exact, partial_all, partial_missing, unrelated])
    await db_session.commit()

    search = "север Prime marine PLA Blue #AB1234 1,75 мм"
    first_page = await client.get(
        "/api/v1/filaments/", params={"search_mode": "identity", "search": search, "size": 1}
    )
    assert first_page.status_code == 200
    assert [item["id"] for item in first_page.json()["items"]] == [exact.id]
    assert first_page.json()["total"] == first_page.json()["pages"] == 3

    all_results = await client.get(
        "/api/v1/filaments/",
        params={"search_mode": "identity", "search": search.replace("1,75 мм", "1.75")},
    )
    assert all_results.status_code == 200
    assert [item["id"] for item in all_results.json()["items"]] == [
        exact.id,
        partial_all.id,
        partial_missing.id,
    ]

    default_search = await client.get("/api/v1/filaments/", params={"search": search})
    assert default_search.status_code == 200
    assert default_search.json()["items"] == []


@pytest.mark.asyncio
async def test_brand_view_counts_only_what_the_filters_let_through(
    client: AsyncClient, db_session: AsyncSession, tmp_path, monkeypatch
):
    """The brand view must count under the reader's filters: a brand with no
    matching material would otherwise be a card that opens onto nothing."""
    zeta = Brand(name="Zeta", slug="zeta")
    from app.services import file_service
    from app.services.brand_logo_assets import PreparedLogo, save_logo_display

    monkeypatch.setattr(file_service, 'get_upload_root_dir', lambda: tmp_path)
    alpha = Brand(name="alpha", slug="alpha", logo_url="https://brand.example/logo.png", logo_bg="#abc123")
    petg_only = Brand(name="Mid", slug="mid")
    display = save_logo_display(alpha.logo_url, PreparedLogo(b'test prepared image', '#202329'))
    assert display is not None
    db_session.add_all([zeta, alpha, petg_only])
    await db_session.flush()
    db_session.add_all(
        [
            Filament(brand_id=zeta.id, name="A PLA", slug="zeta-a", material_type="PLA", diameter=1.75),
            Filament(brand_id=alpha.id, name="B PLA", slug="alpha-b", material_type="PLA", diameter=1.75),
            Filament(brand_id=zeta.id, name="C PLA", slug="zeta-c", material_type="PLA", diameter=1.75),
            Filament(brand_id=alpha.id, name="D PETG", slug="alpha-d", material_type="PETG", diameter=1.75),
            Filament(brand_id=alpha.id, name="E PLA+", slug="alpha-e", material_type="PLA+", diameter=1.75),
            Filament(brand_id=petg_only.id, name="F PETG", slug="mid-f", material_type="PETG", diameter=1.75),
        ]
    )
    await db_session.commit()

    params = {"group_by": "brand", "material_base": "PLA", "size": 1}
    first = (await client.get("/api/v1/filaments/", params=params)).json()
    second = (await client.get("/api/v1/filaments/", params={**params, "page": 2})).json()

    assert (first["total"], first["pages"], first["materials_total"]) == (2, 2, 4)
    assert first["items"] == []
    assert [(group["name"], group["materials_count"]) for group in first["brand_groups"]] == [
        ("alpha", 2)
    ]
    assert [(group["name"], group["materials_count"]) for group in second["brand_groups"]] == [
        ("Zeta", 2)
    ]

    everything = (await client.get("/api/v1/filaments/", params={"group_by": "brand"})).json()
    alpha_card = everything["brand_groups"][0]
    assert alpha_card["slug"] == "alpha"
    assert alpha_card["logo_url"] == alpha.logo_url
    assert alpha_card["logo_bg"] == "#abc123"
    assert alpha_card["logo_display_url"] == display.url
    assert alpha_card["logo_display_bg"] == "#202329"
    assert alpha_card["families"] == [
        {"base": "PLA", "count": 2},
        {"base": "PETG", "count": 1},
    ]


@pytest.mark.asyncio
async def test_family_and_line_groups_stay_together_across_pages(
    client: AsyncClient, db_session: AsyncSession
):
    """Lazy loading must not reopen a group already closed on an earlier page, and
    a header must count the whole group rather than the rows of one page."""
    brand = Brand(name="Grouped", slug="grouped")
    db_session.add(brand)
    await db_session.flush()
    silk = FilamentLine(brand_id=brand.id, name="Silk")
    db_session.add(silk)
    await db_session.flush()
    db_session.add_all(
        [
            Filament(brand_id=brand.id, name="A", slug="g-a", material_type="PLA", diameter=1.75),
            Filament(brand_id=brand.id, name="B", slug="g-b", material_type="PETG", diameter=1.75),
            Filament(
                brand_id=brand.id, name="C", slug="g-c", material_type="PLA", diameter=1.75,
                line_id=silk.id,
            ),
            Filament(brand_id=brand.id, name="D", slug="g-d", material_type="PETG", diameter=1.75),
        ]
    )
    await db_session.commit()

    async def pages(group_by: str):
        params = {"brand_id": brand.id, "group_by": group_by, "size": 2}
        return [
            (await client.get("/api/v1/filaments/", params={**params, "page": page})).json()
            for page in (1, 2)
        ]

    first, second = await pages("family")
    assert [item["name"] for item in first["items"] + second["items"]] == ["B", "D", "A", "C"]
    assert first["group_counts"] == {"PETG": 2}
    assert second["group_counts"] == {"PLA": 2}

    first, second = await pages("line")
    assert [item["name"] for item in first["items"] + second["items"]] == ["C", "A", "B", "D"]
    assert first["group_counts"] == {str(silk.id): 1, "": 3}


@pytest.mark.asyncio
async def test_create_filament(auth_client: AsyncClient, db_session: AsyncSession):
    """Test creating a filament."""
    # Create brand first
    brand = Brand(
        name="Test Brand",
        slug="test-brand",
        verified=False,
        active=True,
    )
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    # Create filament
    filament_data = {
        "brand_id": brand.id,
        "name": "Test Filament",
        "material_type": "PLA",
        "color_name": "Red",
        "color_hex": "#FF0000",
        "ral_code": "RAL 3020",
        "diameter": 1.75,
        # Density belongs to the manufacturer's facts: only a brand representative
        # may publish it (see filament_handling_guidance_test).
        "price_per_kg": 800.0,
        "spool_weight": 1000.0,
        "description": "Test filament description",
    }
    response = await auth_client.post("/api/v1/filaments/", json=filament_data)
    assert response.status_code == 201
    data = response.json()
    assert data["name"] == filament_data["name"]
    assert data["material_type"] == filament_data["material_type"]
    assert data["color_group"] == "red"
    assert data["color_group_source"] == "auto"
    assert data["ral_code"] == "3020"
    assert data["id"] is not None
    assert data["availability"] == "available"

    search_response = await auth_client.get("/api/v1/filaments/?search=RAL%203020")
    assert search_response.status_code == 200
    assert [item["id"] for item in search_response.json()["items"]] == [data["id"]]

    color_search = await auth_client.get("/api/v1/filaments/", params={"search": "красный"})
    assert color_search.status_code == 200
    assert [item["id"] for item in color_search.json()["items"]] == [data["id"]]

    color_filter = await auth_client.get("/api/v1/filaments/", params={"color_group": "red"})
    assert color_filter.status_code == 200
    assert [item["id"] for item in color_filter.json()["items"]] == [data["id"]]


@pytest.mark.asyncio
async def test_community_user_can_add_filament_to_verified_brand(
    auth_client: AsyncClient,
    db_session: AsyncSession,
):
    """Brand verification grants management rights but does not close catalog contributions."""
    brand = Brand(
        name="Verified Open Catalog Brand",
        slug="verified-open-catalog-brand",
        verified=True,
        active=True,
    )
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Community Added PETG",
            "material_type": "PETG",
            "color_name": "Purple",
            "color_hex": "#7C3AED",
        },
    )

    assert response.status_code == 201
    assert response.json()["brand_id"] == brand.id
    assert response.json()["name"] == "Community Added PETG"


@pytest.mark.asyncio
async def test_community_form_sending_empty_packaging_lists_still_creates_but_values_need_a_grant(
    auth_client: AsyncClient,
    db_session: AsyncSession,
):
    # The web form always sends the list fields; an empty list states no fact.
    brand = Brand(name="Open Brand", slug="open-brand", verified=False, active=True)
    db_session.add(brand)
    await db_session.commit()
    payload = {
        "brand_id": brand.id,
        "name": "Community PLA",
        "material_type": "PLA",
        "packagings": [],
        "technical_properties": [],
    }

    created = await auth_client.post("/api/v1/filaments/", json=payload)
    assert created.status_code == 201, created.text

    stated = await auth_client.post(
        "/api/v1/filaments/",
        json={**payload, "name": "Community PLA 2", "packagings": [{"net_weight_g": 1000}]},
    )
    assert stated.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("existing_name", "existing_color", "new_name", "new_color"),
    [
        # A different product of the same colour is not a duplicate.
        ("elegoo PLA+ rapid White", "white", "PLA Matte", "Белый"),
        ("PLA", "White", "PLA+", "White"),
    ],
)
async def test_a_different_product_of_the_same_brand_is_created(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    existing_name: str,
    existing_color: str,
    new_name: str,
    new_color: str,
):
    brand = Brand(name="ELEGOO", slug="elegoo", verified=False, active=True)
    db_session.add(brand)
    await db_session.flush()
    db_session.add(
        Filament(
            brand_id=brand.id,
            name=existing_name,
            slug="existing",
            material_type="PLA",
            color_name=existing_color,
            color_hex="#FFFFFF",
            diameter=1.75,
        )
    )
    await db_session.commit()

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": new_name,
            "material_type": "PLA",
            "color_name": new_color,
            "color_hex": "#FFFFFF",
            "diameter": 1.75,
        },
    )

    assert response.status_code == 201, response.json()
    assert response.json()["name"] == new_name


@pytest.mark.asyncio
async def test_the_same_product_written_differently_is_rejected_as_a_duplicate(
    auth_client: AsyncClient,
    db_session: AsyncSession,
):
    brand = Brand(name="ELEGOO", slug="elegoo", verified=False, active=True)
    db_session.add(brand)
    await db_session.flush()
    existing = Filament(
        brand_id=brand.id,
        name="PLA Matte",
        slug="pla-matte-white",
        material_type="PLA",
        color_name="White",
        color_hex="#FFFFFF",
        diameter=1.75,
    )
    db_session.add(existing)
    await db_session.commit()

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "pla-matte",
            "material_type": "pla",
            "color_name": "white",
            "color_hex": "#FFFFFF",
            "diameter": 1.75,
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "ERR_FILAMENT_ALREADY_EXISTS"
    assert detail["params"]["filament_id"] == existing.id


@pytest.mark.asyncio
async def test_slug_blocked_by_inactive_filaments_points_at_the_holder(
    auth_client: AsyncClient,
    db_session: AsyncSession,
):
    brand = Brand(name="Shelf Gone", slug="shelf-gone", verified=False, active=True)
    db_session.add(brand)
    await db_session.flush()
    holder = Filament(
        brand_id=brand.id,
        name="ABS",
        slug="abs-black",
        material_type="ABS",
        color_name="Black",
        color_hex="#000000",
        diameter=2.85,
        active=False,
    )
    db_session.add_all(
        [
            holder,
            Filament(
                brand_id=brand.id,
                name="ABS retired",
                slug="abs-black-1-75mm",
                material_type="ABS",
                color_name="Grey",
                color_hex="#888888",
                diameter=2.85,
                active=False,
            ),
        ]
    )
    await db_session.commit()

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "ABS",
            "material_type": "ABS",
            "color_name": "Black",
            "color_hex": "#000000",
            "diameter": 1.75,
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "ERR_FILAMENT_ALREADY_EXISTS"
    assert detail["params"]["filament_id"] == holder.id
    assert detail["params"]["inactive"] is True
    assert detail["params"]["brand_name"] == "Shelf Gone"


@pytest.mark.asyncio
async def test_create_filament_custom_filler_rejected_for_unverified(
    auth_client: AsyncClient, db_session: AsyncSession
):
    """A custom filler is rejected when the brand is not verified."""
    brand = Brand(name="Unverified Filler", slug="unverified-filler", verified=False, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Custom Filler Filament",
            "material_type": "PLA",
            "visual_settings": {"filler": "ceramic"},
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ERR_CUSTOM_FILLER_VERIFIED_ONLY"


@pytest.mark.asyncio
async def test_create_filament_additive_derived_effect_allowed_for_normal_user(
    auth_client: AsyncClient, db_session: AsyncSession
):
    """Effects derived from known additives are not custom, so an unverified brand can use them."""
    brand = Brand(name="Unverified Microspheres", slug="unverified-microspheres", verified=False, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Glass Beads Filament",
            "material_type": "PLA",
            "visual_settings": {"filler": "microspheres", "effects": ["microspheres"]},
            "additives": [{"code": "glass_beads"}],
        },
    )
    assert response.status_code == 201, response.json()


@pytest.mark.asyncio
async def test_create_filament_custom_filler_allowed_for_verified(
    admin_client: AsyncClient, db_session: AsyncSession
):
    """A verified brand (or admin) can set a custom filler."""
    brand = Brand(name="Verified Filler", slug="verified-filler", verified=True, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await admin_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Custom Filler Filament",
            "material_type": "PLA",
            "visual_settings": {"filler": "ceramic"},
        },
    )
    assert response.status_code == 201
    assert response.json()["visual_settings"]["filler"] == "ceramic"
    assert response.json()["visual_settings"]["effects"] == ["ceramic"]


@pytest.mark.asyncio
async def test_create_filament_with_combined_material_features(
    admin_client: AsyncClient, db_session: AsyncSession
):
    """Composition, claims, and independent visual effects round-trip together."""
    brand = Brand(name="Feature Brand", slug="feature-brand", verified=True, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await admin_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "PA612-CF ESD Sparkle",
            "material_type": "PA612",
            "visual_settings": {"effects": ["carbon", "glitter"]},
            "additives": [
                {"code": "carbon_fiber", "content_percent": 10, "content_basis": "weight"},
                {"code": "carbon_nanotubes"},
            ],
            "property_claims": [
                {"code": "esd", "standard": "IEC 61340", "rating": "10^6-10^9 ohm"},
            ],
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["visual_settings"]["filler"] == "carbon"
    assert data["visual_settings"]["effects"] == ["carbon", "glitter"]
    assert [item["code"] for item in data["additives"]] == ["carbon_fiber", "carbon_nanotubes"]
    assert data["property_claims"][0]["standard"] == "IEC 61340"

    update = await admin_client.patch(
        f"/api/v1/filaments/{data['id']}",
        json={
            "visual_settings": {
                "filler": "carbon",
                "effects": ["carbon", "glitter"],
            },
            "additives": [{"code": "glass_fiber", "content_percent": 15}],
            "property_claims": [{"code": "flame_retardant", "rating": "UL94 V-0"}],
        },
    )
    assert update.status_code == 200
    updated = update.json()
    assert updated["visual_settings"]["effects"] == ["carbon", "glitter"]
    assert updated["additives"] == [
        {"code": "glass_fiber", "content_percent": 15.0, "content_basis": None}
    ]
    assert updated["property_claims"][0]["rating"] == "UL94 V-0"


@pytest.mark.asyncio
async def test_known_functional_additives_round_trip_for_unverified_brand(
    auth_client: AsyncClient, db_session: AsyncSession
):
    """Workbook-backed additives are catalog vocabulary, not custom values."""
    brand = Brand(
        name="Known Additives",
        slug="known-additives",
        verified=False,
        active=True,
    )
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    additive_codes = [
        "debinding_metal",
        "phosphor",
        "tungsten_fill",
        "bismuth_fill",
        "active_foaming_agent",
        "flame_retardant_additives",
        "uv_stabilizers_hals",
        "impact_modifiers",
        "compatibilizers",
        "chain_extenders",
        "nucleating_agents",
        "antioxidants_heat_stabilizers",
        "antimicrobial_additives",
        "laser_marking_additives",
    ]

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Functional Additive Reference",
            "material_type": "PLA",
            "additives": [{"code": code} for code in additive_codes],
        },
    )

    assert response.status_code == 201
    assert [item["code"] for item in response.json()["additives"]] == additive_codes


@pytest.mark.asyncio
async def test_custom_material_feature_rejected_for_unverified_brand(
    auth_client: AsyncClient, db_session: AsyncSession
):
    brand = Brand(name="Closed Features", slug="closed-features", verified=False, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Unknown Blend",
            "material_type": "PLA",
            "additives": [{"code": "moon_dust"}],
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ERR_CUSTOM_MATERIAL_FEATURE_VERIFIED_ONLY"


@pytest.mark.asyncio
async def test_filament_line_create_and_assign(admin_client: AsyncClient, db_session: AsyncSession):
    """A line can be created, a filament assigned to it, and grouping data returned."""
    brand = Brand(name="Line Brand", slug="line-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    line_resp = await admin_client.post(
        f"/api/v1/filament-lines?brand_id={brand.id}", json={"name": "Pro Series"}
    )
    assert line_resp.status_code == 201
    line_id = line_resp.json()["id"]

    fil_resp = await admin_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Pro Red",
            "material_type": "PLA",
            "line_id": line_id,
        },
    )
    assert fil_resp.status_code == 201
    assert fil_resp.json()["line_id"] == line_id

    lines = await admin_client.get(f"/api/v1/filament-lines?brand_id={brand.id}")
    assert lines.status_code == 200
    assert lines.json()[0]["filaments_count"] == 1

    fil_list = await admin_client.get(f"/api/v1/filaments/?brand_id={brand.id}")
    assert any(item["line_name"] == "Pro Series" for item in fil_list.json()["items"])


@pytest.mark.asyncio
async def test_filament_import_csv(admin_client: AsyncClient, db_session: AsyncSession):
    """CSV import creates filaments, auto-creates a shared line, reports errors and dedups."""
    brand = Brand(name="Import Brand", slug="import-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)
    brand_id = brand.id

    csv_content = (
        "name,material_type,color_name,color_hex,price_per_kg,spool_weight,line,availability\n"
        "Imp Red,PLA,Red,#FF0000,1500,1000,Imp Line,available\n"
        "Imp Blue,PETG,Blue,#0000FF,1800,1000,Imp Line,available\n"
        ",PLA,Bad,,,,,\n"
    )

    def files():
        return {"file": ("import.csv", csv_content.encode("utf-8"), "text/csv")}

    preview = await admin_client.post(
        f"/api/v1/filament-import/preview?brand_id={brand_id}", files=files()
    )
    assert preview.status_code == 200
    resp = await admin_client.post(
        f"/api/v1/filament-import?brand_id={brand_id}",
        files=files(),
        data={"confirmation_token": preview.json()["confirmation_token"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 2
    assert data["errors"] == 1

    lines = await admin_client.get(f"/api/v1/filament-lines?brand_id={brand_id}")
    assert len(lines.json()) == 1
    assert lines.json()[0]["filaments_count"] == 2

    imported = await admin_client.get(f"/api/v1/filaments/?brand_id={brand_id}")
    imported_groups = {
        item["name"]: (item["color_group"], item["color_group_source"])
        for item in imported.json()["items"]
    }
    assert imported_groups == {
        "Imp Red": ("red", "auto"),
        "Imp Blue": ("blue", "auto"),
    }

    again_preview = await admin_client.post(
        f"/api/v1/filament-import/preview?brand_id={brand_id}", files=files()
    )
    again = await admin_client.post(
        f"/api/v1/filament-import?brand_id={brand_id}",
        files=files(),
        data={"confirmation_token": again_preview.json()["confirmation_token"]},
    )
    assert again.json()["skipped"] == 2
    assert again.json()["created"] == 0


@pytest.mark.asyncio
async def test_filament_line_palette(admin_client: AsyncClient, db_session: AsyncSession):
    """Palette endpoint creates one filament per color, auto-naming '<Line> <Color>' and deduping."""
    brand = Brand(name="Palette Brand", slug="palette-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    line_resp = await admin_client.post(
        f"/api/v1/filament-lines?brand_id={brand.id}", json={"name": "PLA Basic"}
    )
    line_id = line_resp.json()["id"]

    payload = {
        "material_type": "PLA",
        "visual_settings": {"effects": ["metallic", "glitter"]},
        "additives": [{"code": "glass_fiber", "content_percent": 10}],
        "property_claims": [{"code": "flame_retardant", "rating": "UL94 V-0"}],
        "diameter": 1.75,
        "price_per_kg": 1500,
        "variants": [
            {"color_name": "Red", "color_hex": "#FF0000"},
            {"color_name": "Blue", "color_hex": "#0000FF"},
            {"color_name": "Green", "color_hex": "#00FF00", "name": "Custom Green"},
        ],
    }
    resp = await admin_client.post(f"/api/v1/filament-lines/{line_id}/variants", json=payload)
    assert resp.status_code == 200
    assert resp.json()["created"] == 3

    fil_list = await admin_client.get(f"/api/v1/filaments/?brand_id={brand.id}")
    names = {item["name"] for item in fil_list.json()["items"]}
    assert "PLA Basic Red" in names
    assert "PLA Basic Blue" in names
    assert "Custom Green" in names
    groups = {
        item["name"]: (item["color_group"], item["color_group_source"])
        for item in fil_list.json()["items"]
    }
    assert groups == {
        "PLA Basic Red": ("red", "auto"),
        "PLA Basic Blue": ("blue", "auto"),
        "Custom Green": ("green", "auto"),
    }
    for item in fil_list.json()["items"]:
        assert item["visual_settings"]["effects"] == ["metallic", "glitter"]
        assert item["additives"][0]["code"] == "glass_fiber"
        assert item["property_claims"][0]["rating"] == "UL94 V-0"

    lines = await admin_client.get(f"/api/v1/filament-lines?brand_id={brand.id}")
    assert lines.json()[0]["filaments_count"] == 3

    again = await admin_client.post(
        f"/api/v1/filament-lines/{line_id}/variants",
        json={"material_type": "PLA", "variants": [{"color_name": "Red", "color_hex": "#FF0000"}]},
    )
    assert again.json()["skipped"] == 1
    assert again.json()["created"] == 0


@pytest.mark.asyncio
async def test_create_filament_with_availability(
    admin_client: AsyncClient, db_session: AsyncSession
):
    """A brand-set availability status is stored and returned."""
    brand = Brand(name="Avail Brand", slug="avail-brand")
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    response = await admin_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Discontinued PLA",
            "material_type": "PLA",
            "availability": "discontinued",
        },
    )
    assert response.status_code == 201
    filament_id = response.json()["id"]
    assert response.json()["availability"] == "discontinued"

    patch = await admin_client.patch(
        f"/api/v1/filaments/{filament_id}", json={"availability": "out_of_stock"}
    )
    assert patch.status_code == 200
    assert patch.json()["availability"] == "out_of_stock"


@pytest.mark.asyncio
async def test_get_filament(client: AsyncClient, db_session: AsyncSession):
    """Test getting a filament by ID."""
    # Create brand and filament
    brand = Brand(
        name="Test Brand 2",
        slug="test-brand-2",
        verified=False,
        active=True,
    )
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    filament = Filament(
        brand_id=brand.id,
        name="Test Filament 2",
        slug="test-filament-2",
        material_type="PETG",
        color_name="Blue",
        color_hex="#0000FF",
        diameter=1.75,
        density=1.27,
        price_per_kg=950.0,
        spool_weight=1000.0,
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    # Get filament via API
    response = await client.get(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == filament.id
    assert data["name"] == filament.name
    assert data["material_type"] == filament.material_type


@pytest.mark.asyncio
async def test_get_filament_not_found(client: AsyncClient):
    """Test getting non-existent filament."""
    response = await client.get("/api/v1/filaments/99999")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_filaments_filter_by_brand(client: AsyncClient, db_session: AsyncSession):
    """Test filtering filaments by brand."""
    # Create brands
    brand1 = Brand(name="Brand 1", slug="brand-1", active=True)
    brand2 = Brand(name="Brand 2", slug="brand-2", active=True)
    db_session.add_all([brand1, brand2])
    await db_session.commit()
    await db_session.refresh(brand1)
    await db_session.refresh(brand2)

    # Create filaments
    filament1 = Filament(
        brand_id=brand1.id,
        name="Filament 1",
        slug="filament-1",
        material_type="PLA",
        active=True,
    )
    filament2 = Filament(
        brand_id=brand2.id,
        name="Filament 2",
        slug="filament-2",
        material_type="PETG",
        active=True,
    )
    db_session.add_all([filament1, filament2])
    await db_session.commit()

    # Filter by brand1
    response = await client.get(f"/api/v1/filaments/?brand_id={brand1.id}")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == filament1.id


@pytest.mark.asyncio
async def test_list_filaments_filter_by_material_type(
    client: AsyncClient, db_session: AsyncSession
):
    """Test filtering filaments by material type."""
    # Create brand
    brand = Brand(name="Test Brand", slug="test-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    # Create filaments with different types
    filament1 = Filament(
        brand_id=brand.id,
        name="PLA Filament",
        slug="pla-filament",
        material_type="PLA",
        active=True,
    )
    filament2 = Filament(
        brand_id=brand.id,
        name="PETG Filament",
        slug="petg-filament",
        material_type="PETG",
        active=True,
    )
    db_session.add_all([filament1, filament2])
    await db_session.commit()

    # Filter by PLA
    response = await client.get("/api/v1/filaments/?material_type=PLA")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["material_type"] == "PLA"


@pytest.mark.asyncio
async def test_list_filaments_searches_catalog_fields(
    client: AsyncClient, db_session: AsyncSession
):
    """Search covers material, brand, type, the original color name and filler."""
    searchable_brand = Brand(
        name="Polymaker Search Brand",
        slug="polymaker-search-brand",
        active=True,
    )
    other_brand = Brand(name="Other Search Brand", slug="other-search-brand", active=True)
    db_session.add_all([searchable_brand, other_brand])
    await db_session.commit()
    await db_session.refresh(searchable_brand)
    await db_session.refresh(other_brand)

    db_session.add_all(
        [
            Filament(
                brand_id=searchable_brand.id,
                name="Engineering Material",
                slug="engineering-material",
                material_type="PETG-CF",
                color_name="Galaxy Black",
                visual_settings={
                    "color_type": "three",
                    "filler": "carbon",
                    "effects": ["carbon"],
                    "transparency": True,
                },
                additives=[{"code": "carbon_fiber"}, {"code": "carbon_nanotubes"}],
                property_claims=[
                    {"code": "esd", "standard": "IEC 61340"},
                    {"code": "wear_resistant"},
                ],
                active=True,
            ),
            Filament(
                brand_id=other_brand.id,
                name="Decorative Material",
                slug="decorative-material",
                material_type="PLA",
                color_name="Sakura Pink",
                active=True,
            ),
        ]
    )
    await db_session.commit()

    for term, expected_name in [
        ("Polymaker", "Engineering Material"),
        ("engineering", "Engineering Material"),
        ("petg-cf", "Engineering Material"),
        ("Sakura", "Decorative Material"),
        ("carbon", "Engineering Material"),
        ("nanotubes", "Engineering Material"),
        ("IEC 61340", "Engineering Material"),
        ("Углеродное волокно", "Engineering Material"),
        ("Износостойкий", "Engineering Material"),
        ("碳纳米管", "Engineering Material"),
        ("прозрачный", "Engineering Material"),
        ("多色", "Engineering Material"),
    ]:
        response = await client.get("/api/v1/filaments/", params={"search": term})
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["items"][0]["name"] == expected_name


@pytest.mark.asyncio
async def test_catalog_search_uses_only_the_selected_country_cell(
    client: AsyncClient, db_session: AsyncSession
):
    """Regional names are searchable without leaking matches from another market."""
    brand = Brand(name="Market Search Brand", slug="market-search-brand", active=True)
    db_session.add(brand)
    await db_session.flush()

    filament = Filament(
        brand_id=brand.id,
        name="Global Product Name",
        slug="global-product-name",
        material_type="PLA",
        color_name="Shared Green",
        active=True,
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add_all(
        [
            FilamentCountryCell(
                filament_id=filament.id,
                country="KZ",
                market_color_name="Алмалы жасыл",
                market_note="Тек Қазақстан нарығында",
                published=True,
            ),
            FilamentCountryCell(
                filament_id=filament.id,
                country="DE",
                market_color_name="Apfelgrün",
                published=True,
            ),
        ]
    )
    await db_session.commit()

    kz_name = await client.get("/api/v1/filaments/", params={"country": "KZ", "search": "Алмалы"})
    assert kz_name.status_code == 200
    assert kz_name.json()["total"] == 1
    assert kz_name.json()["items"][0]["color_name"] == "Алмалы жасыл"

    kz_note = await client.get(
        "/api/v1/filaments/", params={"country": "KZ", "search": "Қазақстан"}
    )
    assert kz_note.status_code == 200
    assert kz_note.json()["total"] == 1

    de_does_not_see_kz_match = await client.get(
        "/api/v1/filaments/", params={"country": "DE", "search": "Алмалы"}
    )
    assert de_does_not_see_kz_match.status_code == 200
    assert de_does_not_see_kz_match.json()["total"] == 0


@pytest.mark.asyncio
async def test_list_filaments_can_reach_items_after_first_hundred(
    client: AsyncClient, db_session: AsyncSession
):
    """Catalog pagination exposes records beyond the former frontend limit of 100."""
    brand = Brand(name="Large Catalog Brand", slug="large-catalog-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    db_session.add_all(
        [
            Filament(
                brand_id=brand.id,
                name=f"Material {index:03d}",
                slug=f"material-{index:03d}",
                material_type="PLA",
                active=True,
            )
            for index in range(105)
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/filaments/", params={"page": 2, "size": 100})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 105
    assert data["pages"] == 2
    assert [item["name"] for item in data["items"]] == [
        "Material 100",
        "Material 101",
        "Material 102",
        "Material 103",
        "Material 104",
    ]


@pytest.mark.asyncio
async def test_update_filament(admin_client: AsyncClient, db_session: AsyncSession):
    """Test updating a filament."""
    # Create brand and filament
    brand = Brand(name="Test Brand", slug="test-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    filament = Filament(
        brand_id=brand.id,
        name="Original Name",
        slug="original-name",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    # Update filament (using PATCH for partial update)
    update_data = {
        "name": "Updated Name",
        "description": "Updated description",
    }
    response = await admin_client.patch(f"/api/v1/filaments/{filament.id}", json=update_data)
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == update_data["name"]
    assert data["description"] == update_data["description"]

    manual_group = await admin_client.patch(
        f"/api/v1/filaments/{filament.id}",
        json={"color_group": "blue", "color_group_source": "manual"},
    )
    assert manual_group.status_code == 200
    assert manual_group.json()["color_group"] == "blue"

    changed_hex = await admin_client.patch(
        f"/api/v1/filaments/{filament.id}", json={"color_hex": "#00FF00"}
    )
    assert changed_hex.status_code == 200
    assert changed_hex.json()["color_group"] == "blue"
    assert changed_hex.json()["color_group_source"] == "manual"

    automatic_group = await admin_client.patch(
        f"/api/v1/filaments/{filament.id}",
        json={"color_group": None, "color_group_source": "auto"},
    )
    assert automatic_group.status_code == 200
    assert automatic_group.json()["color_group"] == "green"
    assert automatic_group.json()["color_group_source"] == "auto"

    multicolor = await admin_client.patch(
        f"/api/v1/filaments/{filament.id}",
        json={
            "color_group": None,
            "color_group_source": "manual",
            "visual_settings": {
                "color_type": "gradient",
                "colors": ["#00FF00", "#0000FF"],
                "finish": "matte",
                "filler": "none",
                "effects": [],
                "transparency": False,
            },
        },
    )
    assert multicolor.status_code == 200
    assert multicolor.json()["color_group"] is None
    assert multicolor.json()["color_group_source"] == "manual"

    multicolor_filter = await admin_client.get("/api/v1/filaments/", params={"multicolor": True})
    assert multicolor_filter.status_code == 200
    assert [item["id"] for item in multicolor_filter.json()["items"]] == [filament.id]


async def _brand_with_employee(db_session: AsyncSession, employee: User, admin_user: User) -> Brand:
    """A verified brand whose catalog the employee may edit."""
    brand = Brand(name="Creality", slug="creality", active=True, verified=True)
    db_session.add(brand)
    await db_session.flush()
    organization, _ = await grant_brand_owner_membership(
        db_session, brand=brand, user=employee, granted_by_id=admin_user.id
    )
    await issue_territorial_grant(
        db_session,
        brand=brand,
        user=employee,
        country=None,
        source=GrantSource.application,
        approved_by_id=admin_user.id,
        organization_id=organization.id,
    )
    await db_session.commit()
    return brand


@pytest.mark.asyncio
async def test_brand_employee_may_delete_a_filament_nobody_contributed_to(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """An untouched entry carries nothing, so removing it costs nobody anything."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    response = await auth_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 204
    assert await db_session.get(Filament, filament.id) is None


@pytest.mark.asyncio
async def test_brand_employee_may_not_delete_a_filament_with_presets(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """Deleting the entry would take the community's presets with it."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        Preset(
            filament_id=filament.id,
            name="Generic PLA on Ender 3",
            extruder_temp=205,
            bed_temp=60,
        )
    )
    await db_session.commit()
    await db_session.refresh(filament)

    response = await auth_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "ERR_FILAMENT_HAS_CONTRIBUTIONS"
    assert await db_session.get(Filament, filament.id) is not None


@pytest.mark.asyncio
async def test_brand_employee_may_not_delete_a_filament_with_reviews(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """A review is somebody's work too, even when no preset was ever made."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        FilamentReview(
            filament_id=filament.id,
            user_id=admin_user.id,
            success=True,
            rating=4,
            comment="Prints fine out of the box.",
        )
    )
    await db_session.commit()

    response = await auth_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 409
    assert await db_session.get(Filament, filament.id) is not None


@pytest.mark.asyncio
async def test_brand_employee_may_take_a_contributed_filament_off_the_shelf(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """The way out of a bad entry: it leaves the catalog, the work stays."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        Preset(
            filament_id=filament.id,
            name="Generic PLA on Ender 3",
            extruder_temp=205,
            bed_temp=60,
        )
    )
    await db_session.commit()

    response = await auth_client.patch(f"/api/v1/filaments/{filament.id}", json={"active": False})
    assert response.status_code == 200
    assert response.json()["active"] is False

    listed = await auth_client.get("/api/v1/filaments/")
    assert all(item["id"] != filament.id for item in listed.json()["items"])


@pytest.mark.asyncio
async def test_administrator_may_still_delete_a_contributed_filament(
    admin_client: AsyncClient,
    admin_user: User,
    db_session: AsyncSession,
):
    """Someone has to be able to clear out genuine junk; that someone is us."""
    brand = Brand(name="Creality", slug="creality", active=True, verified=True)
    db_session.add(brand)
    await db_session.flush()
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        Preset(
            filament_id=filament.id,
            name="Generic PLA on Ender 3",
            extruder_temp=205,
            bed_temp=60,
        )
    )
    await db_session.commit()

    response = await admin_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 204
    assert await db_session.get(Filament, filament.id) is None


@pytest.mark.asyncio
async def test_a_review_its_author_deleted_no_longer_holds_the_filament(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """A review is removed by clearing a flag, and what is gone protects nothing."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        FilamentReview(
            filament_id=filament.id,
            user_id=admin_user.id,
            success=True,
            rating=4,
            comment="Withdrawn later.",
            active=False,
        )
    )
    await db_session.commit()

    response = await auth_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 204
    assert await db_session.get(Filament, filament.id) is None


@pytest.mark.asyncio
async def test_a_draft_awaiting_moderation_still_holds_the_filament(
    auth_client: AsyncClient,
    auth_user: User,
    admin_user: User,
    db_session: AsyncSession,
):
    """A preset hidden from the catalogue is not a preset nobody wrote."""
    brand = await _brand_with_employee(db_session, auth_user, admin_user)
    filament = Filament(
        brand_id=brand.id, name="Generic PLA", slug="generic-pla", material_type="PLA"
    )
    db_session.add(filament)
    await db_session.flush()
    db_session.add(
        Preset(
            filament_id=filament.id,
            user_id=admin_user.id,
            name="Imported from the slicer",
            extruder_temp=205,
            bed_temp=60,
            active=False,
            moderation_status=PresetModerationStatus.PENDING,
        )
    )
    await db_session.commit()

    response = await auth_client.delete(f"/api/v1/filaments/{filament.id}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "ERR_FILAMENT_HAS_CONTRIBUTIONS"
    assert await db_session.get(Filament, filament.id) is not None


@pytest.mark.asyncio
async def test_thermochromic_temperature_round_trips_and_clears_with_colour_type(
    admin_client: AsyncClient, db_session: AsyncSession
):
    brand = Brand(name="Heat Brand", slug="heat-brand", verified=True, active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    created = await admin_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Heat Shift",
            "material_type": "PLA",
            "visual_settings": {"color_type": "thermochromic", "thermochromic_temp_c": 31},
        },
    )
    assert created.status_code == 201
    assert created.json()["visual_settings"]["thermochromic_temp_c"] == 31

    changed = await admin_client.patch(
        f"/api/v1/filaments/{created.json()['id']}",
        json={"visual_settings": {"color_type": "single", "thermochromic_temp_c": 31}},
    )
    assert changed.status_code == 200
    assert changed.json()["visual_settings"]["thermochromic_temp_c"] is None
