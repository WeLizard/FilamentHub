"""Сервис для управления динамическими взвешенными пресетами."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.filament import Filament
from app.models.preset import Preset, PresetModerationStatus
from app.services.account_trust_service import trusted_contribution
from app.services.preset_recommender import get_recommended_preset_values


async def create_or_update_weighted_preset(
    filament_id: int,
    db: AsyncSession,
    min_presets_count: int = 4,
) -> Preset | None:
    """
    Создать или обновить динамический взвешенный пресет для филамента.

    Взвешенный пресет автоматически пересчитывается на основе всех пресетов
    для этого материала (исключая сам взвешенный пресет).

    Args:
        filament_id: ID филамента
        db: Database session
        min_presets_count: Минимальное количество пресетов для создания взвешенного (по умолчанию 4)

    Returns:
        Preset или None, если недостаточно пресетов для расчета
    """
    # Serialise every writer for one filament. The partial unique index is the
    # final backstop, while this lock keeps normal concurrent recomputes on the
    # update path instead of racing two inserts.
    filament_result = await db.execute(
        select(Filament).where(Filament.id == filament_id).with_for_update()
    )
    filament = filament_result.scalar_one_or_none()

    if not filament:
        raise ValueError(f"Filament {filament_id} not found")

    # Получаем все пресеты для филамента (исключая взвешенные)
    query = select(Preset).where(
        Preset.filament_id == filament_id,
        Preset.active == True,
        Preset.is_weighted == False,  # Исключаем взвешенные пресеты
        Preset.moderation_status == PresetModerationStatus.APPROVED,
        # The count that decides whether an average exists must use the same
        # contributions the average itself is computed from.
        trusted_contribution(),
    )
    result = await db.execute(query)
    presets = result.scalars().all()

    # Проверяем минимальное количество пресетов
    if len(presets) < min_presets_count:
        # Если недостаточно пресетов, удаляем существующий взвешенный пресет (если есть)
        existing_weighted = await db.execute(
            select(Preset).where(
                Preset.filament_id == filament_id,
                Preset.is_weighted == True,
            )
        )
        weighted_preset = existing_weighted.scalar_one_or_none()
        if weighted_preset:
            weighted_preset.active = False
            await db.flush()
        return None

    # Вычисляем взвешенные значения (используем существующую функцию)
    try:
        recommended_values = await get_recommended_preset_values(filament_id, db)
    except ValueError:
        # Если не удалось вычислить (например, нет пресетов), удаляем взвешенный пресет
        existing_weighted = await db.execute(
            select(Preset).where(
                Preset.filament_id == filament_id,
                Preset.is_weighted == True,
            )
        )
        weighted_preset = existing_weighted.scalar_one_or_none()
        if weighted_preset:
            weighted_preset.active = False
            await db.flush()
        return None

    # Ищем существующий взвешенный пресет
    existing_weighted_result = await db.execute(
        select(Preset).where(
            Preset.filament_id == filament_id,
            Preset.is_weighted == True,
        )
    )
    weighted_preset = existing_weighted_result.scalar_one_or_none()

    # Формируем название: "{Название материала} Gen"
    preset_name = f"{filament.name} Gen"

    # Описание с меткой уверенности по размеру выборки (мудрость толпы растёт с объёмом)
    _confidence_ru = {
        "low": "предварительная оценка",
        "medium": "средняя уверенность",
        "high": "высокая уверенность",
    }
    confidence_label = _confidence_ru.get(recommended_values.get("confidence", "low"), "предварительная оценка")
    preset_description = (
        f"Генеративно на основе {recommended_values['presets_count']} пресетов "
        f"для этого материала · {confidence_label}"
    )

    if weighted_preset:
        # Обновляем существующий взвешенный пресет
        weighted_preset.name = preset_name
        weighted_preset.description = preset_description
        weighted_preset.extruder_temp = recommended_values['extruder_temp']
        weighted_preset.bed_temp = recommended_values['bed_temp']
        weighted_preset.flow_rate = recommended_values.get('flow_rate')
        weighted_preset.fan_speed = recommended_values.get('fan_speed')
        # Retraction belongs to the printer (a Bowden needs 5 mm, a direct
        # drive 0.8 mm); a median over everyone's machines fits none of them,
        # so the generated preset leaves it to the printer profile.
        weighted_preset.retraction_length = None
        weighted_preset.retraction_speed = None
        weighted_preset.active = True
        # Генеративный пресет не проходит ручную модерацию — не выдаём его за APPROVED,
        # но он остаётся видимым (PUBLIC_PRESET_STATUSES включает AUTO_GENERATED).
        weighted_preset.moderation_status = PresetModerationStatus.AUTO_GENERATED

        await db.flush()
        return weighted_preset
    else:
        # Создаем новый взвешенный пресет
        weighted_preset = Preset(
            filament_id=filament_id,
            user_id=None,  # Системный пресет
            name=preset_name,
            description=preset_description,
            extruder_temp=recommended_values['extruder_temp'],
            bed_temp=recommended_values['bed_temp'],
            flow_rate=recommended_values.get('flow_rate'),
            fan_speed=recommended_values.get('fan_speed'),
            retraction_length=None,  # the printer's, see the update branch
            retraction_speed=None,
            is_official=False,
            is_weighted=True,  # Маркер взвешенного пресета
            active=True,
            moderation_status=PresetModerationStatus.AUTO_GENERATED,  # не авто-APPROVED (см. update-ветку)
            usage_count=0,
            rating=None,
            success_rate=None,
        )

        db.add(weighted_preset)
        await db.flush()
        return weighted_preset

