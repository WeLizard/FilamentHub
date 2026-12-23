"""Word moderation by language and audience (RFC_TEXT_MODERATION_BY_LANGUAGE_AND_AUDIENCE)."""

import importlib.util
import json
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.bad_word import BadWord
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.preset import Preset, PresetModerationStatus
from app.models.text_review_flag import TextReviewFlag
from app.models.word_substitute import WordSubstitute
from app.services.preset_moderation import moderate_preset
from app.services.text_moderation import (
    AdminWords,
    Outcome,
    check_text,
    invalidate_admin_words_cache,
    moderate_public_text,
)
from app.services.word_substitutes import (
    Substitute,
    expand_search,
    invalidate_substitutes_cache,
    reader_languages,
    substitute_text,
)

# Real product and profile names the old global English filter rejected
# (OrcaSlicer bundled profiles, normalized catalogue, local catalogue; 2026-12-09).
REAL_NAMES_THAT_MUST_PASS = [
    "Kingroon PLA Negro",
    "Elegoo Neptune 4 Max 1.0 nozzle",
    "Elegoo Neptune 3 Max 1.0 nozzle",
    "Brick Red (PMS: 7610C",
    "Hemp Based PLA",
    "TITI FLEX HARD",
    "Nude Pink",
    "L-EGO Nude Color",
    "Virgin PLA",
    "Extruder screw flange lube",
    "PLA Preto Fosco",
    "PETG Nero",
    "PLA+ Noir mat",
    "PLA Schwarz",
    "PLA 100000",
    "黑色 PLA 哑光",
    "Чёрный матовый PETG",
]


@pytest.mark.parametrize("text", REAL_NAMES_THAT_MUST_PASS)
def test_real_catalogue_and_profile_names_pass(text: str):
    assert check_text(text).outcome is Outcome.PASS


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("PLA fuck", "en"),
        ("sh1t happens", "en"),
        ("f.u.c.k this", "en"),
        ("Это хуйня", "ru"),
        ("пиздец пластик", "ru"),
        ("заебал этот принтер", "ru"),
        ("бля", "ru"),
        ("долбоёб", "ru"),
        ("xуйня", "ru"),  # Latin "x" dodging the Russian list
        ("傻逼塑料", "zh"),
    ],
)
def test_obscenity_is_rejected_in_its_own_language(text: str, language: str):
    verdict = check_text(text, "preset_name")
    assert verdict.outcome is Outcome.REJECT
    assert verdict.language == language
    assert verdict.error_detail() == {
        "code": "ERR_BAD_WORDS",
        "params": {"field_name": "preset_name"},
    }


@pytest.mark.parametrize(
    "text",
    [
        "страхует",
        "застрахуйте",
        "хулиган",
        "небо",
        "себя",
        "хлеб",
        "учеба",
        "ребёнок",
        "корабля",
        "рубля",
        "сабля",
        "гребля",
        "употреблять",
        "оскорблять",
        "бляха",
        "мудрый",
        "мандарин",
        "Херсон",
        "оскорбление",
        "погреб",
        "требовать",
    ],
)
def test_ordinary_russian_words_with_the_same_letters_pass(text: str):
    assert check_text(text).outcome is Outcome.PASS


@pytest.mark.parametrize("text", ["Эта сука", "nazi PLA", "Ааааааа PLA", "王八蛋"])
def test_doubtful_text_goes_to_a_moderator(text: str):
    assert check_text(text).outcome is Outcome.REVIEW


def test_text_without_letters_or_digits_is_rejected():
    verdict = check_text("!!! ---", "filament_name")
    assert verdict.outcome is Outcome.REJECT
    assert verdict.error_detail()["code"] == "ERR_NO_LETTERS_OR_DIGITS"


@pytest.mark.asyncio
async def test_administrator_words_apply_with_their_severity(db_session: AsyncSession):
    invalidate_admin_words_cache()
    try:
        db_session.add_all(
            [
                BadWord(word="запретслово", language="ru", severity="hard"),
                BadWord(word="spamword", language="en", severity="soft"),
            ]
        )
        await db_session.commit()
        assert (await moderate_public_text("это запретслово", db_session)).outcome is Outcome.REJECT
        assert (await moderate_public_text("PLA spamword", db_session)).outcome is Outcome.REVIEW
        assert (await moderate_public_text("нормальный текст", db_session)).outcome is Outcome.PASS
    finally:
        invalidate_admin_words_cache()


async def _filament(db: AsyncSession, slug: str) -> Filament:
    brand = Brand(name=f"Brand {slug}", slug=f"brand-{slug}", active=True)
    db.add(brand)
    await db.flush()
    filament = Filament(
        brand_id=brand.id, name=f"PLA {slug}", slug=slug, material_type="PLA", active=True
    )
    db.add(filament)
    await db.commit()
    return filament


def _preset(filament: Filament, name: str) -> Preset:
    return Preset(
        filament_id=filament.id,
        user_id=1,
        name=name,
        is_official=False,
        extruder_temp=210.0,
        bed_temp=60.0,
        flow_rate=100.0,
        fan_speed=100,
        retraction_length=1.0,
        retraction_speed=40.0,
    )


@pytest.mark.asyncio
async def test_preset_words_reject_or_wait_for_a_moderator(db_session: AsyncSession):
    filament = await _filament(db_session, "words")
    invalidate_admin_words_cache()

    status, reason = await moderate_preset(
        _preset(filament, "PLA fuck"), filament, db_session, allow_manual_review=False
    )
    assert status is PresetModerationStatus.REJECTED
    assert reason["code"] == "ERR_BAD_WORDS"

    # A doubtful word waits for a moderator even where settings risk does not.
    status, reason = await moderate_preset(
        _preset(filament, "PLA nazi"), filament, db_session, allow_manual_review=False
    )
    assert status is PresetModerationStatus.PENDING
    assert reason["flags"][0]["code"] == "WARN_TEXT_NEEDS_REVIEW"

    status, _ = await moderate_preset(
        _preset(filament, "Kingroon PLA Negro"), filament, db_session, allow_manual_review=False
    )
    assert status is PresetModerationStatus.APPROVED


@pytest.mark.asyncio
async def test_renaming_the_account_is_checked_like_signing_up(auth_client: AsyncClient):
    refused = await auth_client.patch(
        "/api/v1/auth/me/username", json={"new_username": "fuck_you"}
    )
    renamed = await auth_client.patch(
        "/api/v1/auth/me/username", json={"new_username": "layer_fan"}
    )

    assert refused.status_code == 400
    assert refused.json()["detail"]["code"] == "ERR_BAD_WORDS"
    assert renamed.status_code == 200


@pytest.mark.asyncio
async def test_public_filament_with_a_doubtful_word_stays_visible_and_is_flagged(
    auth_client: AsyncClient, db_session: AsyncSession, admin_user
):
    invalidate_admin_words_cache()
    brand = Brand(name="Flag Brand", slug="flag-brand", active=True)
    db_session.add(brand)
    await db_session.commit()

    plain = await auth_client.post(
        "/api/v1/filaments/",
        json={
            "brand_id": brand.id,
            "name": "Silk PLA",
            "material_type": "PLA",
            "color_name": "Nude Pink",
        },
    )
    assert plain.status_code == 201

    rejected = await auth_client.post(
        "/api/v1/filaments/",
        json={"brand_id": brand.id, "name": "PLA fuck", "material_type": "PLA"},
    )
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == {
        "code": "ERR_BAD_WORDS",
        "params": {"field_name": "filament_name"},
    }

    doubtful = await auth_client.post(
        "/api/v1/filaments/",
        json={"brand_id": brand.id, "name": "Nazi Grey PLA", "material_type": "PLA"},
    )
    assert doubtful.status_code == 201
    filament_id = doubtful.json()["id"]

    flags = (await db_session.execute(select(TextReviewFlag))).scalars().all()
    assert [(f.entity_type, f.entity_id, f.field_name, f.matched_word) for f in flags] == [
        ("filament", filament_id, "filament_name", "nazi")
    ]

    auth_client.headers["Authorization"] = (
        f"Bearer {create_access_token({'sub': admin_user.email})}"
    )
    queue = await auth_client.get("/api/v1/admin/text-review-flags")
    assert queue.status_code == 200
    item = queue.json()["items"][0]
    assert item["entity_label"] == "Flag Brand · Nazi Grey PLA"
    assert item["entity_url"].startswith("/brands/flag-brand/filaments/")
    assert item["can_hide"] is True

    hidden = await auth_client.post(
        f"/api/v1/admin/text-review-flags/{item['id']}/resolve", json={"decision": "hide"}
    )
    assert hidden.status_code == 200
    assert hidden.json()["status"] == "removed"
    filament = await db_session.get(Filament, filament_id)
    await db_session.refresh(filament)
    assert filament.active is False
    assert (await auth_client.get("/api/v1/admin/text-review-flags")).json()["total"] == 0


@pytest.mark.asyncio
async def test_moderator_corrects_or_clears_a_name_and_leaves_material_names_to_their_form(
    auth_client: AsyncClient, db_session: AsyncSession, auth_user, admin_user
):
    # A profile name has no hide action; the queue used to offer only "keep".
    brand = Brand(name="Edit Brand", slug="edit-brand", active=True)
    db_session.add(brand)
    await db_session.flush()
    filament = Filament(brand_id=brand.id, name="Odd PLA", slug="odd-pla", material_type="PLA")
    db_session.add(filament)
    await db_session.flush()
    full_name = TextReviewFlag(
        entity_type="user", entity_id=auth_user.id, field_name="full_name",
        text_snapshot="banaaaaaaaannnsss", reason="repeated_chars",
    )
    username = TextReviewFlag(
        entity_type="user", entity_id=auth_user.id, field_name="username",
        text_snapshot=auth_user.username, reason="repeated_chars",
    )
    material = TextReviewFlag(
        entity_type="filament", entity_id=filament.id, field_name="filament_name",
        text_snapshot="Odd PLA", reason="bad_word",
    )
    auth_user.full_name = "banaaaaaaaannnsss"
    db_session.add_all([full_name, username, material])
    await db_session.commit()
    auth_client.headers["Authorization"] = f"Bearer {create_access_token({'sub': admin_user.email})}"

    items = {item["id"]: item for item in (await auth_client.get("/api/v1/admin/text-review-flags")).json()["items"]}
    assert (items[full_name.id]["can_edit"], items[full_name.id]["can_clear"]) == (True, True)
    assert (items[username.id]["can_edit"], items[username.id]["can_clear"]) == (True, False)
    assert (items[material.id]["can_edit"], items[material.id]["can_clear"]) == (False, False)

    resolve = "/api/v1/admin/text-review-flags/{}/resolve"
    taken = await auth_client.post(resolve.format(username.id), json={"decision": "edit", "text": admin_user.username.upper()})
    assert taken.status_code == 400
    assert taken.json()["detail"]["code"] == "ERR_USERNAME_EXISTS"
    assert (await auth_client.post(resolve.format(username.id), json={"decision": "clear"})).status_code == 400
    renamed = await auth_client.post(resolve.format(username.id), json={"decision": "edit", "text": "  banana_maker "})
    assert renamed.json()["status"] == "cleared"

    cleared = await auth_client.post(resolve.format(full_name.id), json={"decision": "clear"})
    assert cleared.json()["status"] == "removed"

    refused = await auth_client.post(resolve.format(material.id), json={"decision": "edit", "text": "Fine PLA"})
    assert refused.json()["detail"]["code"] == "ERR_TEXT_REVIEW_FLAG_CANNOT_EDIT"

    await db_session.refresh(auth_user)
    await db_session.refresh(filament)
    assert (auth_user.username, auth_user.full_name, filament.name) == ("banana_maker", None, "Odd PLA")


NEGRO = Substitute(word="negro", native_languages=("es", "pt"), ru="Чёрный", en="Black", zh="黑色")


@pytest.mark.parametrize(
    ("readers", "interface", "shown"),
    [
        (["en"], "en", "Kingroon PLA Black"),
        (["ru", "en"], "ru", "Kingroon PLA Чёрный"),
        (["zh"], "zh", "Kingroon PLA 黑色"),
        (["es", "en"], "en", "Kingroon PLA Negro"),  # a Spanish reader on the English interface
        (["pt"], "ru", "Kingroon PLA Negro"),
    ],
)
def test_substitute_follows_the_readers_languages(readers, interface, shown):
    assert substitute_text("Kingroon PLA Negro", (NEGRO,), readers, interface) == shown


def test_substitute_keeps_case_and_whole_words():
    assert substitute_text("PLA NEGRO", (NEGRO,), ["en"], "en") == "PLA BLACK"
    assert substitute_text("Negroni Red", (NEGRO,), ["en"], "en") == "Negroni Red"


def test_search_by_the_shown_name_finds_the_stored_one():
    assert expand_search("pla black", (NEGRO,)) == ["pla black", "pla negro"]
    assert expand_search("чёрный", (NEGRO,)) == ["чёрный", "negro"]


def test_reader_languages_from_accept_language():
    assert reader_languages("es-ES,es;q=0.9,en;q=0.8") == ["es", "en"]
    assert reader_languages(None) == []


@pytest.mark.asyncio
async def test_catalogue_search_and_public_page_use_substitutes(
    client: AsyncClient, db_session: AsyncSession
):
    invalidate_substitutes_cache()
    db_session.add(
        WordSubstitute(
            word="negro",
            native_languages=["es", "pt"],
            substitute_ru="Чёрный",
            substitute_en="Black",
            substitute_zh="黑色",
        )
    )
    brand = Brand(name="Kingroon", slug="kingroon", active=True)
    db_session.add(brand)
    await db_session.flush()
    db_session.add(
        Filament(
            brand_id=brand.id, name="PLA Negro", slug="pla-negro", material_type="PLA", active=True
        )
    )
    await db_session.commit()
    try:
        found = await client.get("/api/v1/filaments/", params={"search": "PLA Black"})
        assert [item["name"] for item in found.json()["items"]] == ["PLA Negro"]

        async def render(accept_language: str) -> str:
            response = await client.get(
                "/api/v1/public-pages/render",
                headers={
                    "X-Original-URI": "/brands/kingroon/filaments/pla-negro",
                    "Accept-Language": accept_language,
                },
            )
            assert response.status_code == 200
            return response.text

        english = await render("en-US,en;q=0.9")
        assert "<h1>PLA Black</h1>" in english
        assert (
            '<title data-seo-field="title">PLA Negro' in english
        )  # search engines get the real name
        assert "<h1>PLA Negro</h1>" in await render("es-ES,en;q=0.5")
    finally:
        invalidate_substitutes_cache()


def _rejected_preset_migration():
    path = Path(__file__).parents[1] / "alembic" / "versions" / "text_review_and_substitutes.py"
    spec = importlib.util.spec_from_file_location("text_review_and_substitutes_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_presets_the_old_filter_refused_go_to_a_moderator_not_to_the_catalogue():
    recheck = _rejected_preset_migration().recheck_preset
    old_reason = '{"code": "ERR_BAD_WORDS", "params": {"field_name": "preset_name"}}'

    # The rejection that started this work: settings were never checked, so a moderator decides.
    reason = json.loads(recheck("Kingroon PLA Negro", None, old_reason, AdminWords()))
    assert reason["code"] == "ERR_PRESET_REQUIRES_MANUAL_REVIEW"
    assert reason["flags"] == []
    # A doubtful word is named for the moderator.
    reason = json.loads(recheck("PLA Crap Grey", None, old_reason, AdminWords()))
    assert reason["flags"][0]["params"]["word"] == "crap"
    # Still obscene, or refused for something else: left as it is.
    assert recheck("PLA fuck", None, old_reason, AdminWords()) is None
    assert (
        recheck("PLA Negro", None, '{"code": "ERR_PRESET_TEMP_OUT_OF_RANGE"}', AdminWords()) is None
    )
