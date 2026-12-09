"""Tests for preset moderation service."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bad_word import BadWord
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.preset import Preset, PresetModerationStatus
from app.services.preset_moderation import _BAD_WORDS_CACHE, check_bad_words, moderate_preset


@pytest.mark.asyncio
async def test_check_bad_words_loads_custom_word_from_db(db_session: AsyncSession):
    """Регресс: кастомное слово из таблицы bad_words должно отклонять текст.

    Модель BadWord отсутствовала — путь модерации молча отдавал пустой список,
    и русская нецензурщина из пользовательского словаря не ловилась.
    """
    _BAD_WORDS_CACHE.clear()
    try:
        db_session.add(BadWord(word="запретслово", language="ru"))
        await db_session.commit()

        is_valid, reason = await check_bad_words("это запретслово в тексте", db_session)
        assert is_valid is False
        assert reason is not None
        assert reason.get("code") == "ERR_BAD_WORDS"

        ok, ok_reason = await check_bad_words("совершенно нормальный текст", db_session)
        assert ok is True
        assert ok_reason is None
    finally:
        _BAD_WORDS_CACHE.clear()


@pytest.mark.asyncio
async def test_spanish_colour_name_passes_while_the_english_list_still_works(db_session: AsyncSession):
    # "Negro" is "black" in Spanish and Portuguese; the English list rejected
    # presets such as "Kingroon PLA Negro" on sync (production, 2026-12-08).
    _BAD_WORDS_CACHE.clear()
    try:
        assert await check_bad_words("Kingroon PLA Negro", db_session, "preset_name") == (True, None)

        is_valid, reason = await check_bad_words("PLA dick", db_session, "preset_name")
        assert is_valid is False
        assert reason == {"code": "ERR_BAD_WORDS", "params": {"field_name": "preset_name"}}
    finally:
        _BAD_WORDS_CACHE.clear()


@pytest.mark.asyncio
async def test_moderation_can_return_pending_when_manual_review_enabled(
    db_session: AsyncSession,
):
    """Soft-risk signals should produce PENDING when manual review is enabled."""
    brand = Brand(name="Moderation Brand", slug="moderation-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    filament = Filament(
        brand_id=brand.id,
        name="Moderation PLA",
        slug="moderation-pla",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    existing = Preset(
        filament_id=filament.id,
        user_id=1,
        name="Duplicate Risk Preset",
        is_official=False,
        extruder_temp=240.0,
        bed_temp=60.0,
        flow_rate=100.0,
        fan_speed=80,
        retraction_length=5.0,
        retraction_speed=45.0,
        moderation_status=PresetModerationStatus.APPROVED,
        active=True,
    )
    db_session.add(existing)
    await db_session.commit()

    candidate = Preset(
        filament_id=filament.id,
        user_id=1,
        name="Duplicate Risk Preset",
        is_official=False,
        extruder_temp=260.0,  # PLA soft_max=250 => soft warning
        bed_temp=60.0,
        flow_rate=100.0,
        fan_speed=80,
        retraction_length=5.0,
        retraction_speed=45.0,
        active=True,
    )

    status, reason = await moderate_preset(
        candidate,
        filament,
        db_session,
        is_official=False,
        allow_manual_review=True,
    )

    assert status == PresetModerationStatus.PENDING
    assert isinstance(reason, dict)
    assert reason.get("code") == "ERR_PRESET_REQUIRES_MANUAL_REVIEW"


@pytest.mark.asyncio
async def test_moderation_auto_approves_when_manual_review_disabled(
    db_session: AsyncSession,
):
    """The same soft-risk profile should be approved when manual review is disabled."""
    brand = Brand(name="Auto Brand", slug="auto-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    filament = Filament(
        brand_id=brand.id,
        name="Auto PLA",
        slug="auto-pla",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    existing = Preset(
        filament_id=filament.id,
        user_id=2,
        name="Auto Duplicate Preset",
        is_official=False,
        extruder_temp=240.0,
        bed_temp=60.0,
        flow_rate=100.0,
        fan_speed=80,
        retraction_length=5.0,
        retraction_speed=45.0,
        moderation_status=PresetModerationStatus.APPROVED,
        active=True,
    )
    db_session.add(existing)
    await db_session.commit()

    candidate = Preset(
        filament_id=filament.id,
        user_id=2,
        name="Auto Duplicate Preset",
        is_official=False,
        extruder_temp=260.0,
        bed_temp=60.0,
        flow_rate=100.0,
        fan_speed=80,
        retraction_length=5.0,
        retraction_speed=45.0,
        active=True,
    )

    status, reason = await moderate_preset(
        candidate,
        filament,
        db_session,
        is_official=False,
        allow_manual_review=False,
    )

    assert status == PresetModerationStatus.APPROVED
    assert reason is None


@pytest.mark.asyncio
async def test_moderation_still_rejects_invalid_settings_with_manual_review_disabled(
    db_session: AsyncSession,
):
    """Hard validation must reject presets even when manual review is disabled."""
    brand = Brand(name="Reject Brand", slug="reject-brand", active=True)
    db_session.add(brand)
    await db_session.commit()
    await db_session.refresh(brand)

    filament = Filament(
        brand_id=brand.id,
        name="Reject PLA",
        slug="reject-pla",
        material_type="PLA",
        active=True,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)

    candidate = Preset(
        filament_id=filament.id,
        user_id=3,
        name="Invalid Preset",
        is_official=False,
        extruder_temp=600.0,  # hard max violation
        bed_temp=60.0,
        active=True,
    )

    status, reason = await moderate_preset(
        candidate,
        filament,
        db_session,
        is_official=False,
        allow_manual_review=False,
    )

    assert status == PresetModerationStatus.REJECTED
    assert isinstance(reason, dict)
    assert reason.get("code") == "ERR_EXTRUDER_TEMP_TOO_HIGH"
