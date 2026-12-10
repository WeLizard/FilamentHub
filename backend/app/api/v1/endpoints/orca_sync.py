"""Endpoints for OrcaSlicer synchronisation (printer & print profiles)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import (
    get_current_active_user,
    require_preset_read,
    require_preset_write,
    require_sync_report,
)
from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_DEVICE_NOT_FOUND,
    ERR_EXPORT_PRINT_DISABLED,
    ERR_EXPORT_PRINTER_DISABLED,
    ERR_IMPORT_FILAMENT_DISABLED,
    ERR_IMPORT_PRINT_DISABLED,
    ERR_IMPORT_PRINTER_DISABLED,
    ERR_INTERNAL_ERROR,
    ERR_INVALID_FILENAME,
    ERR_NOTIFICATION_NOT_FOUND,
    ERR_ORCA_LOCAL_PROFILE_ID_REQUIRED,
    ERR_ORCA_PROFILE_SNAPSHOT_CONTEXT_REQUIRED,
    ERR_ORCA_PROFILE_SNAPSHOT_SUPERSEDED,
    ERR_PRESET_IDS_REQUIRED,
    ERR_PRESET_NOT_FOUND,
    ERR_PRESET_VERSION_NOT_FOUND,
    ERR_SYNC_ITEM_FAILED,
    ERR_TOO_MANY_PROFILES,
    raise_error,
)
from app.db.session import get_db
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.notification import DeletedPresetDecisionItem, Notification, NotificationType
from app.models.orca_profile_sync import OrcaProfileBinding, OrcaProfileSyncScope
from app.models.preset import PUBLIC_PRESET_STATUSES, Preset, PresetModerationStatus
from app.models.print_profile import PrintProfile
from app.models.print_profile_filament import PrintProfileFilament
from app.models.print_profile_printer import PrintProfilePrinter
from app.models.printer_profile import PrinterProfile
from app.models.user import User, UserRole
from app.models.user_saved_preset import UserSavedPreset
from app.models.user_spool import UserSpool
from app.schemas.orca_sync import (
    BatchExportItem,
    BatchExportRequest,
    BatchExportResponse,
    DeletedPresetAction,
    DeletedPresetActionResponse,
    DeletedPresetsRequest,
    DeletedPresetsResponse,
    FilamentPresetSyncRequest,
    FilamentPresetSyncResponse,
    OrcaProfileSnapshotFinalizeRequest,
    OrcaProfileSnapshotFinalizeResponse,
    OrcaProfileSnapshotStartRequest,
    OrcaProfileSnapshotStartResponse,
    OrcaSyncResult,
    PrinterProfileSyncRequest,
    PrinterProfileSyncResponse,
    PrintProfileSyncRequest,
    PrintProfileSyncResponse,
)
from app.schemas.print_profile import PrintProfileListResponse, PrintProfileResponse
from app.schemas.printer_profile import PrinterProfileListResponse, PrinterProfileResponse
from app.services.catalog_url_service import choose_filament_slug
from app.services.orca_import_guard import hold_account_import_lock
from app.services.orca_printer_identity import resolve_orca_printer_id
from app.services.orca_printer_identity import (
    resolve_orca_printer_link as _resolve_print_profile_printer_link,
)
from app.services.orca_schema_observer import observe_orca_schema_fields
from app.services.orca_settings_security import sanitize_orca_settings_for_storage
from app.services.orca_transport import merge_orca_roundtrip_settings
from app.services.orcaslicer_preset_contract import (
    TEMPERATURE_PLACEHOLDERS,
    extract_structured_filament_values,
    forget_inherited_temperatures,
    inherited_temperatures,
    is_allowed_orca_preset_name,
    with_inherited_temperatures,
)
from app.services.preset_moderation import moderate_preset
from app.services.print_profile_configuration_service import (
    infer_and_replace_configuration_links,
    refresh_owner_configuration_projections,
)
from app.services.slug_service import generate_unique_slug

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orcaslicer", tags=["orcaslicer"])


def _preset_id_from_sync_info(value: str | None) -> int | None:
    if not value:
        return None
    normalized = value.strip()
    if normalized.startswith("filamenthub:preset:"):
        tail = normalized[len("filamenthub:preset:"):]
        return int(tail) if tail.isdigit() else None
    if normalized.startswith("fhub:"):
        parts = normalized.split(":")
        return int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
    return None


def _is_shareable_preset_source(preset: Preset) -> bool:
    """Only catalog-visible presets may become another user's fork source."""
    return preset.is_official or (
        preset.active and preset.moderation_status in PUBLIC_PRESET_STATUSES
    )


def _sent_temperatures(payload: Any, extracted: dict[str, Any]) -> set[str]:
    """Temperature columns this sync carries a real value for."""
    return {
        field
        for field in TEMPERATURE_PLACEHOLDERS
        if getattr(payload, field) is not None or extracted.get(field) is not None
    }


def _serialize_moderation_reason(reason: Any) -> str | None:
    if reason is None:
        return None
    if isinstance(reason, (dict, list)):
        return json.dumps(reason, ensure_ascii=False)
    return str(reason)


async def _resolve_preset_filament(
    preset: Preset,
    filament_hint: Filament | None,
    db: AsyncSession,
) -> Filament | None:
    if preset.filament_id is None:
        return None
    if filament_hint is not None and filament_hint.id == preset.filament_id:
        return filament_hint
    return await db.get(Filament, preset.filament_id)


async def _apply_orca_import_moderation(
    preset: Preset,
    filament_hint: Filament | None,
    db: AsyncSession,
) -> None:
    """Применить модерацию к пресету при импорте из Orca.

    Для импорта мы не блокируем сохранение: всё, что не APPROVED, переводим в PENDING
    с сохранением причины в moderation_reason.
    """
    if preset.is_official:
        preset.moderation_status = PresetModerationStatus.APPROVED
        preset.moderation_reason = None
        return

    filament = await _resolve_preset_filament(preset, filament_hint, db)
    if filament is None:
        # No material means no reference values, so there is nothing to moderate.
        # Moderation runs when the draft is bound to a filament and becomes a preset.
        preset.moderation_status = PresetModerationStatus.NOT_REQUIRED
        preset.moderation_reason = None
        return

    moderation_status, moderation_reason = await moderate_preset(
        preset,
        filament,
        db,
        is_official=False,
    )

    if moderation_status == PresetModerationStatus.APPROVED:
        preset.moderation_status = PresetModerationStatus.APPROVED
        preset.moderation_reason = None
        return

    preset.moderation_status = PresetModerationStatus.PENDING
    preset.moderation_reason = _serialize_moderation_reason(moderation_reason)


def _normalize_for_match(value: str | None) -> str:
    """Нормализовать строку для сопоставления (lowercase, убрать лишние пробелы)."""
    if not value:
        return ""
    return " ".join(str(value).lower().strip().split())


def _slugify_string(value: str, fallback: str = "item") -> str:
    """Generate a stable slug-like value for compatibility links."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or fallback


async def _resolve_print_profile_filament_link(
    *,
    db: AsyncSession,
    identifier: str,
) -> tuple[int | None, str]:
    """Resolve imported compatible filament entry to a FilamentHub filament link."""
    name = (identifier or "").strip()
    if not name:
        return None, ""

    filament: Filament | None = None
    if name.isdigit():
        filament = await db.get(Filament, int(name))

    if filament is None:
        result = await db.execute(
            select(Filament).where(
                or_(
                    Filament.slug == name,
                    Filament.name == name,
                )
            )
        )
        filament = result.scalars().first()

    if filament is None and "@" in name:
        short_name = name.split("@", 1)[0].strip()
        if short_name:
            result = await db.execute(select(Filament).where(Filament.name == short_name))
            filament = result.scalars().first()

    if filament is not None:
        return filament.id, filament.slug

    return None, _slugify_string(name)[:200]


def _orca_compatible_list(raw: object) -> list[str] | None:
    """Read a compatibility list the way the host serialises it.

    The plugin forwards a preset's config untouched, and Orca hands out this key
    as one string of quoted names separated by semicolons. Read only as a list,
    it looked empty, so an imported process ended up compatible with nothing.
    """
    if isinstance(raw, (list, tuple)):
        items = [str(item).strip().strip('"') for item in raw]
    elif isinstance(raw, str):
        items = [part.strip().strip('"') for part in raw.split(";")]
    else:
        return None
    names = [item for item in items if item]
    return names or None


async def _sync_imported_print_profile_links(
    *,
    db: AsyncSession,
    profile: PrintProfile,
) -> None:
    """Synchronise junction links for print profile import from OrcaSlicer."""
    await profile.awaitable_attrs.printer_links
    await profile.awaitable_attrs.filament_links
    profile.printer_links.clear()
    profile.filament_links.clear()

    printer_slugs: set[str] = set()
    for entry in profile.compatible_printers or []:
        printer_id, printer_slug = await _resolve_print_profile_printer_link(
            db=db,
            owner_user_id=profile.owner_user_id,
            identifier=entry,
        )
        if not printer_slug or printer_slug in printer_slugs:
            continue
        printer_slugs.add(printer_slug)
        profile.printer_links.append(
            PrintProfilePrinter(
                printer_id=printer_id,
                printer_slug=printer_slug,
                relation_type="explicit",
            )
        )

    condition = ""
    if isinstance(profile.extra_metadata, dict):
        condition = str(profile.extra_metadata.get("compatible_printers_condition") or "").strip()
    if condition:
        condition_slug = _slugify_string(condition, fallback="condition")[:200]
        if condition_slug in printer_slugs:
            condition_slug = f"{condition_slug}-{len(printer_slugs) + 1}"[:200]
        profile.printer_links.append(
            PrintProfilePrinter(
                printer_id=None,
                printer_slug=condition_slug,
                relation_type="condition",
                condition=condition,
            )
        )

    filament_slugs: set[str] = set()
    for entry in profile.compatible_filaments or []:
        filament_id, filament_slug = await _resolve_print_profile_filament_link(
            db=db,
            identifier=entry,
        )
        if not filament_slug or filament_slug in filament_slugs:
            continue
        filament_slugs.add(filament_slug)
        profile.filament_links.append(
            PrintProfileFilament(
                filament_id=filament_id,
                filament_slug=filament_slug,
                relation_type="explicit",
            )
        )

    await db.flush()
    await infer_and_replace_configuration_links(db, profile=profile)


def _declared_material_type(payload) -> str:
    """The material the author set, before any guess from the parent's name.

    Orca writes ``filament_type`` into a saved preset only when it differs from
    the parent, so a present value is the author's own choice: a copy of
    "Bambu PLA Basic" switched to PETG is PETG. The parent name decides only
    when the preset does not say.
    """
    declared = (payload.orcaslicer_settings or {}).get("filament_type")
    if isinstance(declared, list):
        declared = declared[0] if declared else None
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    if payload.inherits:
        return _extract_material_type_from_inherits(payload.inherits)
    return payload.material_type or "PLA"


def _extract_material_type_from_inherits(inherits: str | None) -> str:
    """
    Извлечь тип материала из inherits (родительский пресет OrcaSlicer).

    Примеры:
    - "Generic PLA @System" -> "PLA"
    - "Generic PETG @System" -> "PETG"
    - "Generic ABS @System" -> "ABS"
    """
    if not inherits:
        return "PLA"  # По умолчанию

    inherits_upper = inherits.upper()

    # Порядок важен - проверяем более специфичные сначала
    if "PETG" in inherits_upper or "PET" in inherits_upper:
        return "PETG"
    if "ABS" in inherits_upper:
        return "ABS"
    if "ASA" in inherits_upper:
        return "ASA"
    if "TPU" in inherits_upper:
        return "TPU"
    if "PC" in inherits_upper:
        return "PC"
    if "PA" in inherits_upper or "NYLON" in inherits_upper:
        return "PA"
    if "PVA" in inherits_upper:
        return "PVA"
    if "PLA" in inherits_upper:
        return "PLA"

    # По умолчанию PLA
    return "PLA"


def _merge_extra_metadata(
    metadata: dict[str, Any] | None,
    condition: str | None,
) -> dict[str, Any] | None:
    """Merge metadata dict with compatibility condition, returning None if empty."""
    merged: dict[str, Any] = dict(metadata or {})
    if condition:
        merged["compatible_printers_condition"] = condition
    return merged or None


def _convert_printable_area_from_orca(printable_area: Any) -> dict[str, float] | None:
    """
    Преобразовать printable_area из формата OrcaSlicer в наш формат.

    OrcaSlicer формат: ["0x0", "220x0", "220x220", "0x220"] (массив строк с координатами углов)
    Наш формат: {"x": 220, "y": 220} (ширина и глубина)

    Возвращает dict с ключами "x" и "y" или None, если не удалось преобразовать.
    """
    if not printable_area:
        return None

    try:
        # Если это уже наш формат (dict с x и y)
        if isinstance(printable_area, dict):
            if "x" in printable_area and "y" in printable_area:
                return {"x": float(printable_area["x"]), "y": float(printable_area["y"])}
            # Если это старый формат с x_min, y_min, x_max, y_max
            if "x_min" in printable_area and "y_min" in printable_area and "x_max" in printable_area and "y_max" in printable_area:
                x = float(printable_area["x_max"]) - float(printable_area["x_min"])
                y = float(printable_area["y_max"]) - float(printable_area["y_min"])
                return {"x": x, "y": y}

        # Если это массив строк (формат OrcaSlicer)
        if isinstance(printable_area, list) and len(printable_area) >= 2:
            # Парсим первую и третью координаты для определения размеров
            # ["0x0", "220x0", "220x220", "0x220"]
            # Извлекаем максимальные координаты
            max_x = 0
            max_y = 0

            for coord_str in printable_area:
                if isinstance(coord_str, str) and "x" in coord_str:
                    parts = coord_str.split("x")
                    if len(parts) == 2:
                        try:
                            x_val = float(parts[0])
                            y_val = float(parts[1])
                            max_x = max(max_x, x_val)
                            max_y = max(max_y, y_val)
                        except (ValueError, TypeError):
                            continue

            if max_x > 0 and max_y > 0:
                return {"x": max_x, "y": max_y}
    except (ValueError, TypeError, AttributeError):
        pass

    return None


def _extract_nozzle_diameters_from_settings(settings: dict[str, Any] | None) -> list[float] | None:
    """
    Извлечь диаметры сопла из orcaslicer_settings профиля.

    В OrcaSlicer поле nozzle_diameter может быть:
    - Массивом строк: ["0.4"] или ["0.4", "0.6"]
    - Строкой: "0.4"
    - Числом: 0.4

    Возвращает список float значений или None, если не найдено.
    """
    if not settings:
        return None

    nozzle_diameter = settings.get("nozzle_diameter")
    if nozzle_diameter is None:
        return None

    diameters: list[float] = []

    try:
        # Массив строк или чисел
        if isinstance(nozzle_diameter, list):
            for item in nozzle_diameter:
                try:
                    if isinstance(item, (int, float)):
                        diameters.append(float(item))
                    elif isinstance(item, str):
                        diameters.append(float(item))
                except (ValueError, TypeError):
                    continue
        # Строка
        elif isinstance(nozzle_diameter, str):
            diameters.append(float(nozzle_diameter))
        # Число
        elif isinstance(nozzle_diameter, (int, float)):
            diameters.append(float(nozzle_diameter))
    except (ValueError, TypeError):
        return None

    # Фильтруем разумные значения (0.15-1.5 мм)
    valid_diameters = [d for d in diameters if 0.15 <= d <= 1.5]
    return valid_diameters if valid_diameters else None


def _can_edit_profile(profile: PrinterProfile | PrintProfile, user: User) -> bool:
    """Whether the user may modify the profile in place; otherwise sync forks a personal copy."""
    if user.role == UserRole.ADMIN:
        return True
    return profile.owner_user_id == user.id and not profile.is_official


async def _disambiguate_local_external_id(
    *,
    db: AsyncSession,
    model: type[PrinterProfile] | type[PrintProfile],
    owner_user_id: int,
    external_id: str | None,
    name: str,
) -> str | None:
    """Keep legacy id-only clients from colliding sibling named profiles."""
    if not external_id:
        return None
    if external_id.startswith("orca-local-v1:"):
        return external_id
    existing = (
        await db.execute(
            select(model).where(
                model.owner_user_id == owner_user_id,
                model.external_id == external_id,
            )
        )
    ).scalars().first()
    if existing is None or existing.name == name:
        return external_id
    name_hash = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    return f"orca-user:{external_id[:165]}:{name_hash}"


def _has_durable_local_identity(payload: Any) -> bool:
    return bool(
        getattr(payload, "local_profile_id", None)
        and str(getattr(payload, "external_id", "") or "").startswith("orca-local-v1:")
    )


def _profile_import_snapshot_context(request: Any, kind: str) -> tuple[str, str, str, str] | None:
    values = (
        getattr(request, "source_instance_id", None),
        getattr(request, "account_id", None),
        getattr(request, "snapshot_id", None),
    )
    if not any(values):
        return None
    if not all(values):
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_ORCA_PROFILE_SNAPSHOT_CONTEXT_REQUIRED,
        )
    return kind, values[0], values[1], values[2]


async def _require_current_profile_snapshot(
    *,
    db: AsyncSession,
    owner_user_id: int,
    context: tuple[str, str, str, str],
) -> OrcaProfileSyncScope:
    kind, source_instance_id, account_id, snapshot_id = context
    scope = (
        await db.execute(
            select(OrcaProfileSyncScope)
            .where(
                OrcaProfileSyncScope.owner_user_id == owner_user_id,
                OrcaProfileSyncScope.source_instance_id == source_instance_id,
                OrcaProfileSyncScope.account_id == account_id,
                OrcaProfileSyncScope.kind == kind,
            )
            .with_for_update()
        )
    ).scalars().first()
    if (
        scope is None
        or scope.current_snapshot_id != snapshot_id
        or scope.status != "open"
    ):
        raise_error(
            status.HTTP_409_CONFLICT,
            ERR_ORCA_PROFILE_SNAPSHOT_SUPERSEDED,
        )
    return scope


async def _bound_profile_id(
    *,
    db: AsyncSession,
    owner_user_id: int,
    context: tuple[str, str, str, str] | None,
    local_profile_id: str | None,
) -> int | None:
    if context is None or not local_profile_id:
        return None
    kind, source_instance_id, account_id, _snapshot_id = context
    binding = (
        await db.execute(
            select(OrcaProfileBinding).where(
                OrcaProfileBinding.owner_user_id == owner_user_id,
                OrcaProfileBinding.source_instance_id == source_instance_id,
                OrcaProfileBinding.account_id == account_id,
                OrcaProfileBinding.kind == kind,
                OrcaProfileBinding.local_profile_id == local_profile_id,
            )
        )
    ).scalars().first()
    if binding is None:
        return None
    return binding.printer_profile_id if kind == "machine" else binding.print_profile_id


async def _legacy_profile_id_for_durable_identity(
    *,
    db: AsyncSession,
    model: type[PrinterProfile] | type[PrintProfile],
    owner_user_id: int,
    payload: Any,
) -> int | None:
    """Adopt one exact pre-registry Orca row during the protocol upgrade."""
    if not _has_durable_local_identity(payload) or not payload.setting_id:
        return None
    candidates = list(
        (
            await db.execute(
                select(model).where(
                    model.owner_user_id == owner_user_id,
                    model.is_official.is_(False),
                    model.source == "orcaslicer",
                    model.name == payload.name,
                    model.setting_id == payload.setting_id,
                    or_(
                        model.external_id.is_(None),
                        ~model.external_id.like("orca-local-v1:%"),
                    ),
                )
            )
        ).scalars()
    )
    return candidates[0].id if len(candidates) == 1 else None


async def _record_profile_binding(
    *,
    db: AsyncSession,
    owner_user_id: int,
    context: tuple[str, str, str, str] | None,
    local_profile_id: str | None,
    profile_id: int | None,
    name: str,
    settings: dict[str, Any],
) -> None:
    if context is None or not local_profile_id or profile_id is None:
        return
    kind, source_instance_id, account_id, snapshot_id = context
    binding = (
        await db.execute(
            select(OrcaProfileBinding).where(
                OrcaProfileBinding.owner_user_id == owner_user_id,
                OrcaProfileBinding.source_instance_id == source_instance_id,
                OrcaProfileBinding.account_id == account_id,
                OrcaProfileBinding.kind == kind,
                OrcaProfileBinding.local_profile_id == local_profile_id,
            )
        )
    ).scalars().first()
    content_hash = hashlib.sha256(
        json.dumps(settings, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    now = datetime.now(timezone.utc)
    if binding is None:
        binding = OrcaProfileBinding(
            owner_user_id=owner_user_id,
            source_instance_id=source_instance_id,
            account_id=account_id,
            kind=kind,
            local_profile_id=local_profile_id,
            printer_profile_id=profile_id if kind == "machine" else None,
            print_profile_id=profile_id if kind == "process" else None,
            present=True,
            last_snapshot_id=snapshot_id,
            last_name=name,
            content_hash=content_hash,
            last_seen_at=now,
        )
        db.add(binding)
        return
    binding.printer_profile_id = profile_id if kind == "machine" else None
    binding.print_profile_id = profile_id if kind == "process" else None
    binding.present = True
    binding.last_snapshot_id = snapshot_id
    binding.last_name = name
    binding.content_hash = content_hash
    binding.last_seen_at = now


async def _upsert_printer_profile(
    *,
    payload,
    current_user: User,
    db: AsyncSession,
) -> OrcaSyncResult:
    from app.schemas.orca_sync import OrcaPrinterProfilePayload

    if not isinstance(payload, OrcaPrinterProfilePayload):
        raise ValueError("Invalid payload type for printer profile import")

    # Names and notes synced from OrcaSlicer are the owner's private drafts:
    # their words are not moderated here (RFC_TEXT_MODERATION_BY_LANGUAGE_AND_AUDIENCE).
    # A preset is checked by moderate_preset once it is offered to others.

    profile: PrinterProfile | None = None
    storage_external_id = await _disambiguate_local_external_id(
        db=db,
        model=PrinterProfile,
        owner_user_id=current_user.id,
        external_id=payload.external_id,
        name=payload.name,
    )

    # Проверяем метки из orcaslicer_settings (приоритетный способ идентификации)
    orcaslicer_settings = payload.orcaslicer_settings or {}
    fhub_id_from_metadata = orcaslicer_settings.get("fhub_id")
    fhub_source = orcaslicer_settings.get("fhub_source")

    # Приоритет 1: Ищем по fhub_id из payload (явное указание)
    if payload.fhub_id:
        profile = await db.get(PrinterProfile, payload.fhub_id)
        if profile:
            if not _can_edit_profile(profile, current_user):
                # Fork-on-edit: official/foreign profile — keep resolving among own profiles,
                # otherwise a personal copy is created below
                logger.info(
                    f"Printer profile {profile.id} is not editable by user {current_user.id}, forking"
                )
                profile = None
            else:
                logger.info(f"Found printer profile by fhub_id from payload: {payload.fhub_id}")

    # Приоритет 2: Ищем по меткам из orcaslicer_settings
    if profile is None:
        if fhub_id_from_metadata and fhub_source == "filamenthub":
            try:
                fhub_id_int = int(fhub_id_from_metadata)
                profile = await db.get(PrinterProfile, fhub_id_int)
                if profile:
                    if not _can_edit_profile(profile, current_user):
                        logger.info(
                            f"Printer profile {profile.id} is not editable by user {current_user.id}, forking"
                        )
                        profile = None
                    else:
                        logger.info(f"Found printer profile by fhub_id from metadata: {fhub_id_int}")
            except (ValueError, TypeError):
                logger.warning(f"Invalid fhub_id in metadata: {fhub_id_from_metadata}")

    # Приоритет 3: Ищем по external_id (fallback)
    if profile is None and storage_external_id:
        query = select(PrinterProfile).where(
            PrinterProfile.external_id == storage_external_id,
            PrinterProfile.owner_user_id == current_user.id,
        )
        if current_user.role != UserRole.ADMIN:
            query = query.where(PrinterProfile.is_official.is_(False))
        result = await db.execute(query)
        profile = result.scalars().first()
        if (
            profile is not None
            and profile.name != payload.name
            and not _has_durable_local_identity(payload)
        ):
            # Older plugin builds used raw setting_id as external_id. Orca can
            # keep that id in several separately named user configurations, so
            # an id-only hit is not enough evidence that this is the same one.
            profile = None
        if profile:
            logger.info(
                f"Found printer profile by external_id {payload.external_id} instead of fhub_id {payload.fhub_id}"
            )

    # Приоритет 4: настройка Orca, если она приехала
    if profile is None and payload.setting_id and not _has_durable_local_identity(payload):
        query = (
            select(PrinterProfile)
            .where(
                PrinterProfile.setting_id == payload.setting_id,
                PrinterProfile.name == payload.name,
                PrinterProfile.owner_user_id == current_user.id,
                PrinterProfile.is_official.is_(False),
            )
            .order_by(PrinterProfile.id.desc())
        )
        result = await db.execute(query)
        profile = result.scalars().first()

    # Приоритет 5: имя внутри аккаунта. Идентификаторы Orca за историю сменили
    # формат трижды, а имя пресета внутри бандла уникально и переживает это,
    # поэтому без этого шага каждая смена формата плодила копию.
    if profile is None and payload.name and not _has_durable_local_identity(payload):
        query = (
            select(PrinterProfile)
            .where(
                PrinterProfile.name == payload.name,
                PrinterProfile.owner_user_id == current_user.id,
                PrinterProfile.is_official.is_(False),
            )
            .order_by(PrinterProfile.id.desc())
        )
        result = await db.execute(query)
        profile = result.scalars().first()

    # Приоритет 6: Ищем по slug (fallback)
    if profile is None and payload.slug and not _has_durable_local_identity(payload):
        query = select(PrinterProfile).where(
            PrinterProfile.slug == payload.slug,
            PrinterProfile.owner_user_id == current_user.id,
        )
        if current_user.role != UserRole.ADMIN:
            query = query.where(PrinterProfile.is_official.is_(False))
        result = await db.execute(query)
        profile = result.scalars().first()

    printer_id = await resolve_orca_printer_id(
        db=db,
        printer_id=payload.printer_id,
        printer_slug=payload.printer_slug,
        known_printer_id=profile.printer_id if profile is not None else None,
        owner_user_id=current_user.id,
        profile_metadata=payload.extra_metadata,
        profile_settings=payload.orcaslicer_settings,
        profile_vendor=payload.vendor,
    )

    if profile is not None and not _can_edit_profile(profile, current_user):
        # Defensive: resolution above only yields editable profiles
        profile = None

    if profile:
        if payload.slug and payload.slug != profile.slug:
            profile.slug = await generate_unique_slug(
                db=db,
                model=PrinterProfile,
                source=payload.slug,
                fallback=f"printer-profile-{current_user.id}",
                exclude_id=profile.id,
            )

        profile.name = payload.name
        profile.description = payload.description
        profile.printer_id = printer_id
        profile.active = payload.active if payload.active is not None else profile.active
        profile.source = payload.source or profile.source
        profile.vendor = payload.vendor or profile.vendor
        profile.setting_id = payload.setting_id or profile.setting_id
        profile.external_id = storage_external_id or profile.external_id
        profile.default_print_profile_slug = (
            payload.default_print_profile_slug or profile.default_print_profile_slug
        )
        # Обновляем nozzle_diameters: сначала из payload, потом из orcaslicer_settings
        if payload.nozzle_diameters is not None and payload.nozzle_diameters != [0.0]:
            profile.nozzle_diameters = payload.nozzle_diameters
        elif not profile.nozzle_diameters or profile.nozzle_diameters == [0.0]:
            # Если диаметры не указаны, извлекаем из orcaslicer_settings
            extracted_diameters = _extract_nozzle_diameters_from_settings(payload.orcaslicer_settings)
            if extracted_diameters:
                profile.nozzle_diameters = extracted_diameters

        # Обновляем printable_area: сначала из payload, потом из orcaslicer_settings
        if payload.printable_area is not None:
            profile.printable_area = payload.printable_area
        elif payload.orcaslicer_settings and "printable_area" in payload.orcaslicer_settings:
            # Преобразуем из формата OrcaSlicer в наш формат
            converted_area = _convert_printable_area_from_orca(payload.orcaslicer_settings.get("printable_area"))
            if converted_area:
                profile.printable_area = converted_area

        # Обновляем printable_height_mm: сначала из payload, потом из orcaslicer_settings
        if payload.printable_height_mm is not None:
            profile.printable_height_mm = payload.printable_height_mm
        elif payload.orcaslicer_settings and "printable_height" in payload.orcaslicer_settings:
            printable_height_raw = payload.orcaslicer_settings.get("printable_height")
            if printable_height_raw:
                try:
                    if isinstance(printable_height_raw, str):
                        profile.printable_height_mm = float(printable_height_raw)
                    elif isinstance(printable_height_raw, (int, float)):
                        profile.printable_height_mm = float(printable_height_raw)
                except (ValueError, TypeError):
                    pass  # Оставляем старое значение
        if payload.extra_metadata:
            profile.extra_metadata = payload.extra_metadata
        if payload.orcaslicer_settings:
            # Сохраняем метки FilamentHub при обновлении
            updated_settings = merge_orca_roundtrip_settings(
                profile.orcaslicer_settings,
                payload.orcaslicer_settings,
                "machine",
            )

            # Always ensure bundle_id is present and correct (regenerated from profile.id —
            # it's the canonical identity and may have been stripped/changed in the payload).
            updated_settings["bundle_id"] = f"filamenthub:{profile.id}"

            # Legacy markers: preserve from payload if present, else from existing settings.
            if "fhub_id" in updated_settings and "fhub_source" in updated_settings:
                logger.info(f"Using fhub_id and fhub_source from payload.orcaslicer_settings for printer profile {profile.id}")
            elif profile.orcaslicer_settings:
                existing_fhub_id = profile.orcaslicer_settings.get("fhub_id")
                existing_fhub_source = profile.orcaslicer_settings.get("fhub_source")

                if existing_fhub_id and existing_fhub_source == "filamenthub":
                    updated_settings["fhub_id"] = existing_fhub_id
                    updated_settings["fhub_source"] = existing_fhub_source
                    logger.info(f"Preserving existing fhub_id and fhub_source for printer profile {profile.id}")

            profile.orcaslicer_settings = updated_settings
        else:
            profile.orcaslicer_settings = profile.orcaslicer_settings or {}
        # Обновляем отдельные колонки из payload или orcaslicer_settings
        if payload.start_gcode:
            profile.start_gcode = payload.start_gcode
        elif payload.orcaslicer_settings and "machine_start_gcode" in payload.orcaslicer_settings:
            profile.start_gcode = payload.orcaslicer_settings.get("machine_start_gcode")

        if payload.end_gcode:
            profile.end_gcode = payload.end_gcode
        elif payload.orcaslicer_settings and "machine_end_gcode" in payload.orcaslicer_settings:
            profile.end_gcode = payload.orcaslicer_settings.get("machine_end_gcode")

        if payload.notes:
            profile.notes = payload.notes
        elif payload.orcaslicer_settings and "printer_notes" in payload.orcaslicer_settings:
            profile.notes = payload.orcaslicer_settings.get("printer_notes")

        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=profile.id,
            status="updated",
            message="Profile updated",
        )

    slug_source = payload.slug or payload.name
    slug = await generate_unique_slug(
        db=db,
        model=PrinterProfile,
        source=slug_source,
        fallback=f"printer-profile-{current_user.id}",
    )

    # Извлекаем диаметр сопла: сначала из payload, потом из orcaslicer_settings
    nozzle_diameters = payload.nozzle_diameters
    if not nozzle_diameters or nozzle_diameters == [0.0]:
        # Извлекаем из orcaslicer_settings профиля
        extracted_diameters = _extract_nozzle_diameters_from_settings(payload.orcaslicer_settings)
        if extracted_diameters:
            nozzle_diameters = extracted_diameters

    # Извлекаем дополнительные поля из orcaslicer_settings, если payload их не передал
    printable_area = payload.printable_area
    if not printable_area:
        printable_area_raw = payload.orcaslicer_settings.get("printable_area") if payload.orcaslicer_settings else None
        if printable_area_raw:
            # Преобразуем из формата OrcaSlicer в наш формат
            printable_area = _convert_printable_area_from_orca(printable_area_raw)

    printable_height_mm = payload.printable_height_mm
    if not printable_height_mm:
        printable_height_raw = payload.orcaslicer_settings.get("printable_height") if payload.orcaslicer_settings else None
        if printable_height_raw:
            try:
                if isinstance(printable_height_raw, str):
                    printable_height_mm = float(printable_height_raw)
                elif isinstance(printable_height_raw, (int, float)):
                    printable_height_mm = float(printable_height_raw)
            except (ValueError, TypeError):
                printable_height_mm = None

    start_gcode = payload.start_gcode
    if not start_gcode:
        start_gcode = payload.orcaslicer_settings.get("machine_start_gcode") if payload.orcaslicer_settings else None

    end_gcode = payload.end_gcode
    if not end_gcode:
        end_gcode = payload.orcaslicer_settings.get("machine_end_gcode") if payload.orcaslicer_settings else None

    notes = payload.notes
    if not notes:
        notes = payload.orcaslicer_settings.get("printer_notes") if payload.orcaslicer_settings else None

    # Подготавливаем orcaslicer_settings с метками
    profile_orcaslicer_settings = dict(payload.orcaslicer_settings or {})

    # FilamentHub identity markers. New format: bundle_id (Orca 2.4+ Cloud bundle model).
    # Legacy fhub_id/fhub_source kept for backward compat with older fork builds.
    # Both get the profile.id after flush (see below).
    profile_orcaslicer_settings["bundle_id"] = None  # set after flush
    profile_orcaslicer_settings["fhub_id"] = None  # set after flush
    profile_orcaslicer_settings["fhub_source"] = "filamenthub"

    profile = PrinterProfile(
        name=payload.name,
        slug=slug,
        description=payload.description,
        printer_id=printer_id,
        owner_user_id=current_user.id,
        is_official=False,
        active=payload.active if payload.active is not None else True,
        source=payload.source or "user",
        vendor=payload.vendor,
        setting_id=payload.setting_id,
        external_id=storage_external_id,
        default_print_profile_slug=payload.default_print_profile_slug,
        nozzle_diameters=nozzle_diameters,
        printable_area=printable_area,
        printable_height_mm=printable_height_mm,
        extra_metadata=payload.extra_metadata,
        orcaslicer_settings=profile_orcaslicer_settings,
        start_gcode=start_gcode,
        end_gcode=end_gcode,
        notes=notes,
    )
    db.add(profile)
    await db.flush()

    # Обновляем bundle_id и fhub_id после получения ID
    # (reassign the dict: plain JSON columns don't track in-place mutation)
    if profile.orcaslicer_settings:
        profile.orcaslicer_settings = {
            **profile.orcaslicer_settings,
            "bundle_id": f"filamenthub:{profile.id}",
            "fhub_id": profile.id,
        }

    return OrcaSyncResult(
        external_id=payload.external_id,
        fhub_id=profile.id,
        status="created",
        message="Profile created",
    )


async def _upsert_print_profile(
    *,
    payload,
    current_user: User,
    db: AsyncSession,
) -> OrcaSyncResult:
    from app.schemas.orca_sync import OrcaPrintProfilePayload

    if not isinstance(payload, OrcaPrintProfilePayload):
        raise ValueError("Invalid payload type for print profile import")

    # Names and notes synced from OrcaSlicer are the owner's private drafts:
    # their words are not moderated here (RFC_TEXT_MODERATION_BY_LANGUAGE_AND_AUDIENCE).
    # A preset is checked by moderate_preset once it is offered to others.

    profile: PrintProfile | None = None
    storage_external_id = await _disambiguate_local_external_id(
        db=db,
        model=PrintProfile,
        owner_user_id=current_user.id,
        external_id=payload.external_id,
        name=payload.name,
    )

    # Проверяем метки из orcaslicer_settings (приоритетный способ идентификации)
    orcaslicer_settings = payload.orcaslicer_settings or {}
    fhub_id_from_metadata = orcaslicer_settings.get("fhub_id")
    fhub_source = orcaslicer_settings.get("fhub_source")

    # Приоритет 1: Ищем по fhub_id из payload (явное указание)
    if payload.fhub_id:
        profile = await db.get(PrintProfile, payload.fhub_id)
        if profile:
            if not _can_edit_profile(profile, current_user):
                # Fork-on-edit: official/foreign profile — keep resolving among own profiles,
                # otherwise a personal copy is created below
                logger.info(
                    f"Print profile {profile.id} is not editable by user {current_user.id}, forking"
                )
                profile = None
            else:
                logger.info(f"Found print profile by fhub_id from payload: {payload.fhub_id}")

    # Приоритет 2: Ищем по меткам из orcaslicer_settings
    if profile is None:
        if fhub_id_from_metadata and fhub_source == "filamenthub":
            try:
                fhub_id_int = int(fhub_id_from_metadata)
                profile = await db.get(PrintProfile, fhub_id_int)
                if profile:
                    if not _can_edit_profile(profile, current_user):
                        logger.info(
                            f"Print profile {profile.id} is not editable by user {current_user.id}, forking"
                        )
                        profile = None
                    else:
                        logger.info(f"Found print profile by fhub_id from metadata: {fhub_id_int}")
            except (ValueError, TypeError):
                logger.warning(f"Invalid fhub_id in metadata: {fhub_id_from_metadata}")

    # Приоритет 3: Ищем по external_id (fallback)
    if profile is None and storage_external_id:
        query = select(PrintProfile).where(
            PrintProfile.external_id == storage_external_id,
            PrintProfile.owner_user_id == current_user.id,
        )
        if current_user.role != UserRole.ADMIN:
            query = query.where(PrintProfile.is_official.is_(False))
        result = await db.execute(query)
        profile = result.scalars().first()
        if (
            profile is not None
            and profile.name != payload.name
            and not _has_durable_local_identity(payload)
        ):
            # See the printer-profile branch above: a legacy raw Orca id can be
            # shared by several differently named saved process profiles.
            profile = None
        if profile:
            logger.info(
                f"Found print profile by external_id {payload.external_id} instead of fhub_id {payload.fhub_id}"
            )

    # Приоритет 4: настройка Orca, если она приехала
    if profile is None and payload.setting_id and not _has_durable_local_identity(payload):
        query = (
            select(PrintProfile)
            .where(
                PrintProfile.setting_id == payload.setting_id,
                PrintProfile.name == payload.name,
                PrintProfile.owner_user_id == current_user.id,
                PrintProfile.is_official.is_(False),
            )
            .order_by(PrintProfile.id.desc())
        )
        result = await db.execute(query)
        profile = result.scalars().first()

    # Приоритет 5: имя внутри аккаунта, по той же причине, что и у конфигураций
    # принтера: имя пресета переживает смену формата идентификаторов Orca.
    if profile is None and payload.name and not _has_durable_local_identity(payload):
        query = (
            select(PrintProfile)
            .where(
                PrintProfile.name == payload.name,
                PrintProfile.owner_user_id == current_user.id,
                PrintProfile.is_official.is_(False),
            )
            .order_by(PrintProfile.id.desc())
        )
        result = await db.execute(query)
        profile = result.scalars().first()

    # Приоритет 6: Ищем по slug (fallback)
    if profile is None and payload.slug and not _has_durable_local_identity(payload):
        query = select(PrintProfile).where(
            PrintProfile.slug == payload.slug,
            PrintProfile.owner_user_id == current_user.id,
        )
        if current_user.role != UserRole.ADMIN:
            query = query.where(PrintProfile.is_official.is_(False))
        result = await db.execute(query)
        profile = result.scalars().first()

    settings_for_compat = payload.orcaslicer_settings or {}
    compatible_condition = payload.compatible_printers_condition or (
        str(settings_for_compat.get("compatible_printers_condition") or "").strip() or None
    )
    compatible_printers = _orca_compatible_list(
        payload.compatible_printers
        if payload.compatible_printers
        else settings_for_compat.get("compatible_printers")
    )
    compatible_filaments = _orca_compatible_list(
        payload.compatible_filaments
        if payload.compatible_filaments
        else settings_for_compat.get("compatible_filaments")
    )
    # A saved Orca process normally contains only its local delta. Effective
    # compatible_printers may therefore live on the system/user parent. Resolve
    # that lineage server-side as a fallback for recovery and older plugins;
    # never guess when names are ambiguous.
    inherits = str(settings_for_compat.get("inherits") or "").strip()
    process_parent_chain_resolved = True
    visited_process_parents: set[int] = set()
    while inherits and (
        compatible_printers is None
        or compatible_filaments is None
        or not compatible_condition
    ):
        parent_candidates = list(
            (
                await db.execute(
                    select(PrintProfile)
                    .where(
                        PrintProfile.name == inherits,
                        PrintProfile.active.is_(True),
                        or_(
                            PrintProfile.owner_user_id == current_user.id,
                            (
                                PrintProfile.owner_user_id.is_(None)
                                & PrintProfile.is_official.is_(True)
                            ),
                        ),
                    )
                    .order_by(
                        (PrintProfile.owner_user_id == current_user.id).desc(),
                        PrintProfile.id,
                    )
                )
            ).scalars()
        )
        owned_parents = [
            candidate
            for candidate in parent_candidates
            if candidate.owner_user_id == current_user.id
        ]
        parent = (
            owned_parents[0]
            if len(owned_parents) == 1
            else parent_candidates[0]
            if not owned_parents and len(parent_candidates) == 1
            else None
        )
        if parent is not None:
            if parent.id in visited_process_parents:
                break
            visited_process_parents.add(parent.id)
            if compatible_printers is None:
                compatible_printers = parent.compatible_printers
            if compatible_filaments is None:
                compatible_filaments = parent.compatible_filaments
            if not compatible_condition and isinstance(parent.extra_metadata, dict):
                compatible_condition = (
                    str(
                        parent.extra_metadata.get("compatible_printers_condition")
                        or ""
                    ).strip()
                    or None
                )
            parent_settings = (
                parent.orcaslicer_settings
                if isinstance(parent.orcaslicer_settings, dict)
                else {}
            )
            inherits = str(parent_settings.get("inherits") or "").strip()
        else:
            process_parent_chain_resolved = False
            break

    if profile is not None and not _can_edit_profile(profile, current_user):
        # Defensive: resolution above only yields editable profiles
        profile = None

    if profile:
        if payload.slug and payload.slug != profile.slug:
            profile.slug = await generate_unique_slug(
                db=db,
                model=PrintProfile,
                source=payload.slug,
                fallback=f"print-profile-{current_user.id}",
                exclude_id=profile.id,
            )

        profile.name = payload.name
        profile.description = payload.description
        profile.category = payload.category
        profile.active = payload.active if payload.active is not None else profile.active
        profile.source = payload.source or profile.source
        profile.vendor = payload.vendor or profile.vendor
        profile.setting_id = payload.setting_id or profile.setting_id
        profile.external_id = storage_external_id or profile.external_id
        profile.quality_tier = payload.quality_tier or profile.quality_tier
        profile.default_nozzle = payload.default_nozzle or profile.default_nozzle
        if payload.layer_height_mm is not None:
            profile.layer_height_mm = payload.layer_height_mm
        profile.compatible_printers = compatible_printers
        profile.compatible_filaments = compatible_filaments
        if payload.orcaslicer_settings:
            # Сохраняем метки FilamentHub при обновлении
            updated_settings = merge_orca_roundtrip_settings(
                profile.orcaslicer_settings,
                payload.orcaslicer_settings,
                "process",
            )

            # Приоритет: метки из payload.orcaslicer_settings (если есть), иначе существующие метки
            if "fhub_id" in updated_settings and "fhub_source" in updated_settings:
                # Метки пришли из OrcaSlicer - используем их
                logger.info(f"Using fhub_id and fhub_source from payload.orcaslicer_settings for print profile {profile.id}")
            elif profile.orcaslicer_settings:
                # Если метки не пришли, но были раньше - сохраняем существующие
                existing_fhub_id = profile.orcaslicer_settings.get("fhub_id")
                existing_fhub_source = profile.orcaslicer_settings.get("fhub_source")

                if existing_fhub_id and existing_fhub_source == "filamenthub":
                    updated_settings["fhub_id"] = existing_fhub_id
                    updated_settings["fhub_source"] = existing_fhub_source
                    logger.info(f"Preserving existing fhub_id and fhub_source for print profile {profile.id}")

            profile.orcaslicer_settings = updated_settings
        else:
            profile.orcaslicer_settings = profile.orcaslicer_settings or {}
        if payload.extra_metadata:
            profile.extra_metadata = payload.extra_metadata
        if compatible_condition:
            extra = dict(profile.extra_metadata or {})
            extra["compatible_printers_condition"] = compatible_condition
            profile.extra_metadata = extra
        profile.notes = payload.notes
        await _sync_imported_print_profile_links(db=db, profile=profile)
        if not process_parent_chain_resolved:
            profile.configuration_links_resolved = False

        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=profile.id,
            status="updated",
            message="Profile updated",
        )

    slug_source = payload.slug or payload.name
    slug = await generate_unique_slug(
        db=db,
        model=PrintProfile,
        source=slug_source,
        fallback=f"print-profile-{current_user.id}",
    )

    # Подготавливаем orcaslicer_settings с метками
    profile_orcaslicer_settings = dict(payload.orcaslicer_settings or {})

    # FilamentHub identity markers. New format: bundle_id (Orca 2.4+ Cloud bundle model).
    # Legacy fhub_id/fhub_source kept for backward compat with older fork builds.
    # Both get the profile.id after flush (see below).
    profile_orcaslicer_settings["bundle_id"] = None  # set after flush
    profile_orcaslicer_settings["fhub_id"] = None  # set after flush
    profile_orcaslicer_settings["fhub_source"] = "filamenthub"

    profile = PrintProfile(
        name=payload.name,
        slug=slug,
        description=payload.description,
        category=payload.category,
        owner_user_id=current_user.id,
        is_official=False,
        active=payload.active if payload.active is not None else True,
        source=payload.source or "user",
        vendor=payload.vendor,
        external_id=storage_external_id,
        setting_id=payload.setting_id,
        quality_tier=payload.quality_tier,
        default_nozzle=payload.default_nozzle,
        layer_height_mm=payload.layer_height_mm,
        compatible_printers=compatible_printers,
        compatible_filaments=compatible_filaments,
        orcaslicer_settings=profile_orcaslicer_settings,
        extra_metadata=_merge_extra_metadata(payload.extra_metadata, compatible_condition),
        notes=payload.notes,
    )
    db.add(profile)
    await db.flush()

    # Обновляем bundle_id и fhub_id после получения ID
    # (reassign the dict: plain JSON columns don't track in-place mutation)
    if profile.orcaslicer_settings:
        profile.orcaslicer_settings = {
            **profile.orcaslicer_settings,
            "bundle_id": f"filamenthub:{profile.id}",
            "fhub_id": profile.id,
        }
    await _sync_imported_print_profile_links(db=db, profile=profile)
    if not process_parent_chain_resolved:
        profile.configuration_links_resolved = False

    return OrcaSyncResult(
        external_id=payload.external_id,
        fhub_id=profile.id,
        status="created",
        message="Profile created",
    )


@router.get("/printer-profiles", response_model=PrinterProfileListResponse)
async def list_printer_profiles_for_sync(
    current_user: Annotated[User, Depends(require_preset_read)],
    db: Annotated[AsyncSession, Depends(get_db)],
    updated_since: datetime | None = Query(
        default=None,
        description="Возвращать только профили, обновленные после указанной даты (ISO 8601).",
    ),
    include_official: bool = Query(
        default=True,
        description="Включить официальные профили FilamentHub в выдачу.",
    ),
) -> PrinterProfileListResponse:
    """Return printer profiles for OrcaSlicer synchronisation."""
    # Проверяем разрешение на экспорт профилей принтера
    if not current_user.allow_printer_profiles_export:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_EXPORT_PRINTER_DISABLED)

    query = select(PrinterProfile).options(selectinload(PrinterProfile.printer))
    if include_official:
        query = query.where(
            or_(
                PrinterProfile.owner_user_id == current_user.id,
                PrinterProfile.is_official.is_(True),
            )
        )
    else:
        query = query.where(PrinterProfile.owner_user_id == current_user.id)

    if updated_since:
        query = query.where(PrinterProfile.updated_at >= updated_since)

    query = query.order_by(PrinterProfile.updated_at.desc())
    result = await db.execute(query)
    profiles = result.scalars().all()

    items = [PrinterProfileResponse.model_validate(profile) for profile in profiles]
    total = len(items)

    return PrinterProfileListResponse(
        items=items,
        total=total,
        page=1,
        size=total,
        pages=1,
    )


@router.get("/print-profiles", response_model=PrintProfileListResponse)
async def list_print_profiles_for_sync(
    current_user: Annotated[User, Depends(require_preset_read)],
    db: Annotated[AsyncSession, Depends(get_db)],
    updated_since: datetime | None = Query(
        default=None,
        description="Возвращать только профили, обновленные после указанной даты (ISO 8601).",
    ),
    include_official: bool = Query(
        default=True,
        description="Включить официальные профили FilamentHub в выдачу.",
    ),
) -> PrintProfileListResponse:
    """Return print profiles for OrcaSlicer synchronisation."""
    # Проверяем разрешение на экспорт профилей печати
    if not current_user.allow_print_profiles_export:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_EXPORT_PRINT_DISABLED)

    query = select(PrintProfile).options(
        selectinload(PrintProfile.printer_links),
        selectinload(PrintProfile.filament_links),
        selectinload(PrintProfile.configuration_links),
    )
    if include_official:
        query = query.where(
            or_(
                PrintProfile.owner_user_id == current_user.id,
                PrintProfile.is_official.is_(True),
            )
        )
    else:
        query = query.where(PrintProfile.owner_user_id == current_user.id)

    if updated_since:
        query = query.where(PrintProfile.updated_at >= updated_since)

    query = query.order_by(PrintProfile.updated_at.desc())
    result = await db.execute(query)
    profiles = result.scalars().all()

    items = [PrintProfileResponse.model_validate(profile) for profile in profiles]
    total = len(items)

    return PrintProfileListResponse(
        items=items,
        total=total,
        page=1,
        size=total,
        pages=1,
    )


@router.get(
    "/presets/{preset_id}/info",
    status_code=status.HTTP_200_OK,
)
async def get_preset_info_file(
    preset_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> str:
    """
    Получить .info файл для пресета FilamentHub.

    Используется OrcaSlicer для записи меток после импорта пресета.
    Возвращает содержимое .info файла в формате plain text.
    """
    preset = await db.get(Preset, preset_id)
    if not preset:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_NOT_FOUND)

    # Проверяем права доступа (публичный пресет или свой пресет)
    if not preset.active and preset.user_id != current_user.id:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)

    # Генерируем .info файл
    from app.services.orcaslicer_exporter import preset_to_orcaslicer_info
    info_content = preset_to_orcaslicer_info(preset)

    # Возвращаем как plain text (не JSON)
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(content=info_content, media_type="text/plain")


def _require_profile_import_preference(user: User, kind: str) -> None:
    if kind == "machine" and not user.allow_printer_profiles_import:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_IMPORT_PRINTER_DISABLED)
    if kind == "process" and not user.allow_print_profiles_import:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_IMPORT_PRINT_DISABLED)


@router.post(
    "/profile-snapshots/start",
    response_model=OrcaProfileSnapshotStartResponse,
    status_code=status.HTTP_200_OK,
)
async def start_profile_snapshot(
    payload: OrcaProfileSnapshotStartRequest,
    current_user: Annotated[User, Depends(require_preset_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrcaProfileSnapshotStartResponse:
    """Open the only current snapshot for this local Orca profile collection."""
    _require_profile_import_preference(current_user, payload.kind)
    await hold_account_import_lock(db, current_user.id)
    scope = (
        await db.execute(
            select(OrcaProfileSyncScope)
            .where(
                OrcaProfileSyncScope.owner_user_id == current_user.id,
                OrcaProfileSyncScope.source_instance_id == payload.source_instance_id,
                OrcaProfileSyncScope.account_id == payload.account_id,
                OrcaProfileSyncScope.kind == payload.kind,
            )
            .with_for_update()
        )
    ).scalars().first()
    snapshot_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    if scope is None:
        scope = OrcaProfileSyncScope(
            owner_user_id=current_user.id,
            source_instance_id=payload.source_instance_id,
            account_id=payload.account_id,
            kind=payload.kind,
            current_snapshot_id=snapshot_id,
            status="open",
            created_at=now,
        )
        db.add(scope)
    else:
        scope.current_snapshot_id = snapshot_id
        scope.status = "open"
        scope.created_at = now
        scope.finalized_at = None
    bound_local_profile_ids = list(
        (
            await db.execute(
                select(OrcaProfileBinding.local_profile_id).where(
                    OrcaProfileBinding.owner_user_id == current_user.id,
                    OrcaProfileBinding.source_instance_id == payload.source_instance_id,
                    OrcaProfileBinding.account_id == payload.account_id,
                    OrcaProfileBinding.kind == payload.kind,
                ).order_by(OrcaProfileBinding.local_profile_id)
            )
        ).scalars()
    )
    await db.commit()
    return OrcaProfileSnapshotStartResponse(
        snapshot_id=snapshot_id,
        bound_local_profile_ids=bound_local_profile_ids,
    )


@router.post(
    "/profile-snapshots/finalize",
    response_model=OrcaProfileSnapshotFinalizeResponse,
    status_code=status.HTTP_200_OK,
)
async def finalize_profile_snapshot(
    payload: OrcaProfileSnapshotFinalizeRequest,
    current_user: Annotated[User, Depends(require_preset_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrcaProfileSnapshotFinalizeResponse:
    """Record presence without deleting a profile that disappeared locally."""
    _require_profile_import_preference(current_user, payload.kind)
    await hold_account_import_lock(db, current_user.id)
    scope = (
        await db.execute(
            select(OrcaProfileSyncScope)
            .where(
                OrcaProfileSyncScope.owner_user_id == current_user.id,
                OrcaProfileSyncScope.source_instance_id == payload.source_instance_id,
                OrcaProfileSyncScope.account_id == payload.account_id,
                OrcaProfileSyncScope.kind == payload.kind,
            )
            .with_for_update()
        )
    ).scalars().first()
    if scope is None or scope.current_snapshot_id != payload.snapshot_id:
        return OrcaProfileSnapshotFinalizeResponse(status="superseded")
    if scope.status == "finalized":
        bindings = list(
            (
                await db.execute(
                    select(OrcaProfileBinding).where(
                        OrcaProfileBinding.owner_user_id == current_user.id,
                        OrcaProfileBinding.source_instance_id == payload.source_instance_id,
                        OrcaProfileBinding.account_id == payload.account_id,
                        OrcaProfileBinding.kind == payload.kind,
                    )
                )
            ).scalars()
        )
        return OrcaProfileSnapshotFinalizeResponse(
            status="already_finalized",
            present_count=sum(1 for binding in bindings if binding.present),
            absent_count=sum(1 for binding in bindings if not binding.present),
        )

    present_ids = set(payload.present_local_profile_ids)
    bindings = list(
        (
            await db.execute(
                select(OrcaProfileBinding)
                .where(
                    OrcaProfileBinding.owner_user_id == current_user.id,
                    OrcaProfileBinding.source_instance_id == payload.source_instance_id,
                    OrcaProfileBinding.account_id == payload.account_id,
                    OrcaProfileBinding.kind == payload.kind,
                )
                .with_for_update()
            )
        ).scalars()
    )
    now = datetime.now(timezone.utc)
    present_count = absent_count = 0
    for binding in bindings:
        binding.present = binding.local_profile_id in present_ids
        binding.last_snapshot_id = payload.snapshot_id
        if binding.present:
            binding.last_seen_at = now
            present_count += 1
        else:
            absent_count += 1
    scope.status = "finalized"
    scope.finalized_at = now
    await db.commit()
    return OrcaProfileSnapshotFinalizeResponse(
        status="finalized",
        present_count=present_count,
        absent_count=absent_count,
    )


@router.post(
    "/printer-profiles/import",
    response_model=PrinterProfileSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def import_printer_profiles(
    payload: PrinterProfileSyncRequest,
    current_user: Annotated[User, Depends(require_preset_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PrinterProfileSyncResponse:
    """Import or update printer profiles submitted by OrcaSlicer."""
    # Проверяем разрешение на импорт профилей принтера
    if not current_user.allow_printer_profiles_import:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_IMPORT_PRINTER_DISABLED)

    await hold_account_import_lock(db, current_user.id)
    snapshot_context = _profile_import_snapshot_context(payload, "machine")
    if snapshot_context is not None:
        await _require_current_profile_snapshot(
            db=db,
            owner_user_id=current_user.id,
            context=snapshot_context,
        )
        if any(item.local_profile_id is None for item in payload.profiles):
            raise_error(
                status.HTTP_400_BAD_REQUEST,
                ERR_ORCA_LOCAL_PROFILE_ID_REQUIRED,
            )

    results: list[OrcaSyncResult] = []

    for item in payload.profiles:
        try:
            item.orcaslicer_settings = sanitize_orca_settings_for_storage(
                item.orcaslicer_settings,
                "machine",
            )
            bound_profile_id = await _bound_profile_id(
                db=db,
                owner_user_id=current_user.id,
                context=snapshot_context,
                local_profile_id=item.local_profile_id,
            )
            if bound_profile_id is None:
                bound_profile_id = await _legacy_profile_id_for_durable_identity(
                    db=db,
                    model=PrinterProfile,
                    owner_user_id=current_user.id,
                    payload=item,
                )
            if bound_profile_id is not None:
                item.fhub_id = bound_profile_id
            result = await _upsert_printer_profile(
                payload=item,
                current_user=current_user,
                db=db,
            )
            if result.status != "error":
                await _record_profile_binding(
                    db=db,
                    owner_user_id=current_user.id,
                    context=snapshot_context,
                    local_profile_id=item.local_profile_id,
                    profile_id=result.fhub_id,
                    name=item.name,
                    settings=item.orcaslicer_settings,
                )
                await observe_orca_schema_fields(
                    db=db,
                    settings=item.orcaslicer_settings,
                    scope="machine",
                )
        except HTTPException as exc:
            logger.warning("Failed to sync printer profile: %s", exc.detail)
            result = OrcaSyncResult(
                external_id=getattr(item, "external_id", None),
                fhub_id=getattr(item, "fhub_id", None),
                status="error",
                message=exc.detail,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Unexpected error while syncing printer profile")
            result = OrcaSyncResult(
                external_id=getattr(item, "external_id", None),
                fhub_id=getattr(item, "fhub_id", None),
                status="error",
                # Подробности уже в логе строкой выше: текст исключения
                # называет таблицы, ограничения и куски SQL — наружу ему нельзя.
                message=ERR_SYNC_ITEM_FAILED,
            )
        results.append(result)

    if any(result.status != "error" for result in results):
        # A process may target the factory parent of a newly imported custom
        # machine. Re-project those inherited links even when the unchanged
        # process profile was correctly omitted from this incremental sync.
        await refresh_owner_configuration_projections(
            db,
            owner_user_id=current_user.id,
        )
    await db.commit()
    return PrinterProfileSyncResponse(results=results)


@router.post(
    "/print-profiles/import",
    response_model=PrintProfileSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def import_print_profiles(
    payload: PrintProfileSyncRequest,
    current_user: Annotated[User, Depends(require_preset_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PrintProfileSyncResponse:
    """Import or update print profiles submitted by OrcaSlicer."""
    # Проверяем разрешение на импорт профилей печати
    if not current_user.allow_print_profiles_import:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_IMPORT_PRINT_DISABLED)

    await hold_account_import_lock(db, current_user.id)
    snapshot_context = _profile_import_snapshot_context(payload, "process")
    if snapshot_context is not None:
        await _require_current_profile_snapshot(
            db=db,
            owner_user_id=current_user.id,
            context=snapshot_context,
        )
        if any(item.local_profile_id is None for item in payload.profiles):
            raise_error(
                status.HTTP_400_BAD_REQUEST,
                ERR_ORCA_LOCAL_PROFILE_ID_REQUIRED,
            )

    results: list[OrcaSyncResult] = []

    for item in payload.profiles:
        try:
            bound_profile_id = await _bound_profile_id(
                db=db,
                owner_user_id=current_user.id,
                context=snapshot_context,
                local_profile_id=item.local_profile_id,
            )
            if bound_profile_id is None:
                bound_profile_id = await _legacy_profile_id_for_durable_identity(
                    db=db,
                    model=PrintProfile,
                    owner_user_id=current_user.id,
                    payload=item,
                )
            if bound_profile_id is not None:
                item.fhub_id = bound_profile_id
            result = await _upsert_print_profile(
                payload=item,
                current_user=current_user,
                db=db,
            )
            if result.status != "error":
                await _record_profile_binding(
                    db=db,
                    owner_user_id=current_user.id,
                    context=snapshot_context,
                    local_profile_id=item.local_profile_id,
                    profile_id=result.fhub_id,
                    name=item.name,
                    settings=item.orcaslicer_settings,
                )
                await observe_orca_schema_fields(
                    db=db,
                    settings=item.orcaslicer_settings,
                    scope="process",
                )
        except HTTPException as exc:
            logger.warning("Failed to sync print profile: %s", exc.detail)
            result = OrcaSyncResult(
                external_id=getattr(item, "external_id", None),
                fhub_id=getattr(item, "fhub_id", None),
                status="error",
                message=exc.detail,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Unexpected error while syncing print profile")
            result = OrcaSyncResult(
                external_id=getattr(item, "external_id", None),
                fhub_id=getattr(item, "fhub_id", None),
                status="error",
                # Подробности уже в логе строкой выше: текст исключения
                # называет таблицы, ограничения и куски SQL — наружу ему нельзя.
                message=ERR_SYNC_ITEM_FAILED,
            )
        results.append(result)

    await db.commit()
    return PrintProfileSyncResponse(results=results)


async def _ensure_user_materials_brand(
    *,
    db: AsyncSession,
) -> int:
    """
    Найти или создать служебный бренд "User Materials" для черновиков.

    Возвращает ID бренда. Ищет по названию, чтобы не перезаписывать существующие бренды.
    """
    from app.services.slug_service import generate_unique_slug

    USER_MATERIALS_NAME = "User Materials"
    USER_MATERIALS_SLUG = "user-materials"
    USER_MATERIALS_DESCRIPTION = (
        "User-imported materials from OrcaSlicer (drafts). "
        "These materials are imported as inactive drafts and can be activated and assigned to your brand via the UI."
    )

    # Ищем бренд по названию (безопаснее, чем по ID)
    result = await db.execute(
        select(Brand).where(Brand.name == USER_MATERIALS_NAME)
    )
    brand = result.scalar_one_or_none()

    if brand:
        logger.debug(f"Found User Materials brand (id={brand.id}, name='{brand.name}')")
        return brand.id

    # Если не найден - создаём новый
    logger.info("User Materials brand not found, creating new one...")

    # Генерируем уникальный slug (на случай если slug "user-materials" уже занят)
    unique_slug = await generate_unique_slug(
        db=db,
        model=Brand,
        source=USER_MATERIALS_SLUG,
        fallback="user-materials-drafts",
    )

    brand = Brand(
        name=USER_MATERIALS_NAME,
        slug=unique_slug,
        description=USER_MATERIALS_DESCRIPTION,
        verified=False,
        active=True,
    )
    db.add(brand)
    try:
        await db.flush()  # Получаем ID бренда
    except IntegrityError:
        await db.rollback()
        # Race condition: другой запрос создал бренд параллельно
        result = await db.execute(
            select(Brand).where(Brand.slug == USER_MATERIALS_SLUG)
        )
        existing = result.scalar_one_or_none()
        if existing:
            logger.info(f"Race condition resolved: found brand {existing.id}")
            return existing.id
        raise

    logger.info(f"Created User Materials brand (id={brand.id}, name='{brand.name}', slug='{brand.slug}')")
    return brand.id


async def _find_existing_filament(
    *,
    filament_name: str,
    material_type: str,
    db: AsyncSession,
    brand_id: int | None = None,
) -> Filament | None:
    """
    Найти существующий филамент в базе по имени и типу материала.

    Ищет ВО ВСЕХ брендах, приоритет:
    1. Точное совпадение имени + material_type (активные)
    2. Нормализованное совпадение (без учёта регистра и лишних пробелов)

    Возвращает существующий филамент или None, если не найден.
    """
    if not filament_name:
        return None

    material_type = material_type or "PLA"

    # 1. Точное совпадение имени + material_type (активные филаменты)
    exact_query = select(Filament).where(
            Filament.name == filament_name,
            Filament.material_type == material_type,
            Filament.active == True,  # Только активные (в каталоге)
        )
    if brand_id is not None:
        exact_query = exact_query.where(Filament.brand_id == brand_id)
    result = await db.execute(exact_query.order_by(Filament.id.asc()))
    filament = result.scalar_one_or_none()

    if filament:
        logger.debug(
            f"Found existing active Filament (id={filament.id}, name='{filament_name}', "
            f"material_type='{material_type}', brand_id={filament.brand_id})"
        )
        return filament

    # 2. Нормализованное совпадение (без учёта регистра, убираем лишние пробелы)
    filament_name_normalized = _normalize_for_match(filament_name)
    material_type_normalized = _normalize_for_match(material_type)

    # Получаем все активные филаменты и проверяем нормализованные значения
    normalized_query = select(Filament).where(Filament.active == True)
    if brand_id is not None:
        normalized_query = normalized_query.where(Filament.brand_id == brand_id)
    result = await db.execute(normalized_query)
    all_filaments = result.scalars().all()

    for f in all_filaments:
        f_name_normalized = _normalize_for_match(f.name)
        f_material_normalized = _normalize_for_match(f.material_type or "")

        if f_name_normalized == filament_name_normalized and f_material_normalized == material_type_normalized:
            logger.debug(
                f"Found existing active Filament by normalized match (id={f.id}, name='{f.name}', "
                f"material_type='{f.material_type}', brand_id={f.brand_id})"
            )
            return f

    return None


def _extract_values_from_orcaslicer_settings(settings: dict) -> dict:
    """Extract and validate FH's structured projection of raw Orca settings."""
    return extract_structured_filament_values(settings)


_PRESET_IDENTITY_KEYS = frozenset(
    {
        "bundle_id",
        "fhub_draft_id",
        "fhub_id",
        "fhub_source",
        "filament_settings_id",
        "setting_id",
        "updated_at",
    }
)


def _normalized_preset_settings(settings: dict | None) -> str:
    cleaned = {
        key: value
        for key, value in (settings or {}).items()
        if value is not None and key not in _PRESET_IDENTITY_KEYS
    }
    return json.dumps(cleaned, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _payload_matches_shared_preset(preset: Preset, payload) -> bool:
    """Return True only when an Organization preset came back unchanged."""
    from app.services.preset_publication import public_orca_settings

    settings_match = _normalized_preset_settings(
        public_orca_settings(payload.orcaslicer_settings)
    ) == _normalized_preset_settings(public_orca_settings(preset.orcaslicer_settings))
    clean_name = payload.name or ""
    for suffix in (" [fh]", " @fh", "[fh]", "@fh", " @FilamentHub", "@FilamentHub"):
        clean_name = clean_name.replace(suffix, "")
    basic_match = (
        clean_name.strip() == preset.name
        and (payload.extruder_temp is None or payload.extruder_temp == preset.extruder_temp)
        and (payload.bed_temp is None or payload.bed_temp == preset.bed_temp)
    )
    return settings_match and basic_match


async def _upsert_filament_preset(
    *,
    payload,
    current_user: User,
    db: AsyncSession,
) -> OrcaSyncResult:
    """Создать или обновить Filament Preset из OrcaSlicer."""
    from app.schemas.orca_sync import OrcaFilamentPresetPayload

    if not isinstance(payload, OrcaFilamentPresetPayload):
        raise ValueError("Invalid payload type for filament preset import")

    # Validate the raw Orca values before any ORM object is mutated. The batch
    # endpoint handles one invalid item as an error without committing partial
    # changes made while processing that item.
    extracted = _extract_values_from_orcaslicer_settings(payload.orcaslicer_settings or {})
    from app.services.preset_demand import preset_demand_signature
    from app.services.preset_import_evidence import (
        new_import_evidence,
        refresh_import_evidence,
    )

    # Логика определения типа пресета:
    # 1. [fh] или @fh в названии - наши пресеты (активные)
    # 2. Остальные - пользовательские пресеты из OrcaSlicer (черновики)
    #
    # Примечание: системные пресеты OrcaSlicer не отправляются (фильтруются в OrcaSlicer по preset.is_system)

    preset_name = payload.name or ""
    recovery_only = payload.capture_mode in {"recovered_live_json", "recovered_backup_json"}
    is_our_preset = not recovery_only and ("[fh]" in preset_name or "@fh" in preset_name)
    catalog_brand_id: int | None = None

    # [fh] означает активный пользовательский пресет FilamentHub, а не
    # «официальный пресет производителя». Он доступен любому пользователю.
    # Активный workspace нужен только чтобы однозначно выбрать бренд при
    # поиске/создании материала по имени.
    if is_our_preset:
        from app.services.organization_access import can_select_active_brand

        candidate_brand_id = current_user.brand_id
        if (
            candidate_brand_id
            and await can_select_active_brand(db, current_user, candidate_brand_id)
        ):
            catalog_brand_id = candidate_brand_id

    if is_our_preset:
        logger.info(f"Importing our FilamentHub preset '{preset_name}' (will be active)")
    else:
        logger.info(f"Importing user filament preset '{preset_name}' as draft template")

    # Names and notes synced from OrcaSlicer are the owner's private drafts:
    # their words are not moderated here (RFC_TEXT_MODERATION_BY_LANGUAGE_AND_AUDIENCE).
    # A preset is checked by moderate_preset once it is offered to others.

    # =====================================================================
    # 1. НАЙТИ ПРЕСЕТ (ПЕРЕД филаментом — чтобы переиспользовать filament_id)
    # =====================================================================
    preset: Preset | None = None
    shared_source_preset: Preset | None = None

    # Читаем .info файл (если есть в payload) — САМЫЙ ПРИОРИТЕТНЫЙ источник
    fhub_id_from_info = None
    if payload.info_content:
        for line in payload.info_content.split('\n'):
            line = line.strip()
            if line.startswith('sync_info = '):
                sync_info = line.split(' = ', 1)[1].strip()
                fhub_id_from_info = _preset_id_from_sync_info(sync_info)
                if fhub_id_from_info is not None:
                    logger.info(f"Extracted fhub_id from .info file: {fhub_id_from_info}")
                else:
                    logger.warning(f"Failed to parse fhub_id from sync_info: {sync_info}")
                break

    # Метки из orcaslicer_settings
    orcaslicer_settings = payload.orcaslicer_settings or {}
    fhub_id_from_metadata = orcaslicer_settings.get("fhub_id")
    fhub_source = orcaslicer_settings.get("fhub_source")
    fhub_draft_id = orcaslicer_settings.get("fhub_draft_id")

    # Приоритет 1: fhub_id из .info файла (самый надежный)
    if fhub_id_from_info:
        preset = await db.get(Preset, fhub_id_from_info)
        if preset:
            if preset.is_official:
                shared_source_preset = preset
                preset = None
            elif (
                preset.user_id != current_user.id
                and (recovery_only or current_user.role != UserRole.ADMIN)
            ):
                if _is_shareable_preset_source(preset):
                    shared_source_preset = preset
                    logger.info(
                        f"Preset fhub_id={fhub_id_from_info} (from .info) belongs to user_id={preset.user_id}, "
                        f"current user_id={current_user.id} — will create a personal fork"
                    )
                else:
                    logger.warning(
                        "Ignoring inaccessible foreign preset fhub_id=%s from .info",
                        fhub_id_from_info,
                    )
                preset = None
            else:
                logger.info(f"Found preset by fhub_id from .info file: {fhub_id_from_info} (preset.name='{preset.name}')")

    # Приоритет 2: fhub_id из payload (явное указание)
    if not preset and payload.fhub_id:
        preset = await db.get(Preset, payload.fhub_id)
        if preset:
            if preset.is_official:
                shared_source_preset = preset
                preset = None
            elif (
                preset.user_id != current_user.id
                and (recovery_only or current_user.role != UserRole.ADMIN)
            ):
                if _is_shareable_preset_source(preset):
                    shared_source_preset = preset
                    logger.info(
                        f"Preset fhub_id={payload.fhub_id} belongs to user_id={preset.user_id}, "
                        f"current user_id={current_user.id} — will create a personal fork"
                    )
                else:
                    logger.warning(
                        "Ignoring inaccessible foreign preset fhub_id=%s from payload",
                        payload.fhub_id,
                    )
                preset = None
            else:
                logger.info(f"Found preset by fhub_id from payload: {payload.fhub_id}")

    # Приоритет 3: fhub_id из orcaslicer_settings metadata
    if preset is None:
        if fhub_id_from_metadata and fhub_source == "filamenthub":
            try:
                # Parse FHUB-prefix format: "FHUB000013" → 13, or plain int "13" → 13
                fhub_id_str = str(fhub_id_from_metadata)
                if fhub_id_str.upper().startswith("FHUB"):
                    fhub_id_int = int(fhub_id_str[4:])
                else:
                    fhub_id_int = int(fhub_id_str)
                preset = await db.get(Preset, fhub_id_int)
                if preset:
                    if preset.is_official:
                        shared_source_preset = preset
                        preset = None
                    elif (
                        preset.user_id != current_user.id
                        and (recovery_only or current_user.role != UserRole.ADMIN)
                    ):
                        if _is_shareable_preset_source(preset):
                            shared_source_preset = preset
                            logger.info(
                                f"Preset fhub_id={fhub_id_int} (from metadata) belongs to user_id={preset.user_id}, "
                                f"current user_id={current_user.id} — will create a personal fork"
                            )
                        else:
                            logger.warning(
                                "Ignoring inaccessible foreign preset fhub_id=%s from metadata",
                                fhub_id_int,
                            )
                        preset = None
                    else:
                        logger.info(f"Found preset by fhub_id from metadata: {fhub_id_int}")
            except (ValueError, TypeError):
                logger.warning(f"Invalid fhub_id in metadata: {fhub_id_from_metadata}")

        elif fhub_draft_id:
            result = await db.execute(
                select(Preset).where(
                    Preset.orcaslicer_settings['fhub_draft_id'].as_string() == fhub_draft_id,
                    Preset.user_id == current_user.id,
                )
            )
            preset = result.scalars().first()
            if preset:
                logger.info(
                    f"Found draft preset by fhub_draft_id: {fhub_draft_id} "
                    f"(preset_id={preset.id}, name='{preset.name}')"
                )

    # Приоритет 4: external_id (OrcaSlicer's preset.setting_id)
    # Ищем БЕЗ привязки к filament_id — пресет мог поменять филамент
    if preset is None and payload.external_id:
        result = await db.execute(
            select(Preset).where(
                Preset.external_id == payload.external_id,
                Preset.user_id == current_user.id,
            )
        )
        preset = result.scalars().first()

        # Если найден промоутированный черновик — не пересоздавать
        if preset and preset.active and preset.filament_id and not is_our_preset:
            logger.info(
                f"Template '{payload.name}' external_id='{payload.external_id}' "
                f"already promoted to preset id={preset.id} name='{preset.name}' — skipping"
            )
            return OrcaSyncResult(
                external_id=payload.external_id,
                fhub_id=preset.id,
                status="skipped",
                message="Template already promoted to FilamentHub preset",
            )

        if preset:
            logger.info(
                f"Found preset by external_id '{payload.external_id}' "
                f"(id={preset.id}, name='{preset.name}', active={preset.active})"
            )

    # Приоритет 5: Fallback — имя + user_id
    if preset is None and payload.name:
        result = await db.execute(
            select(Preset).where(
                Preset.name == payload.name,
                Preset.user_id == current_user.id,
            )
        )
        preset = result.scalars().first()

        if preset is None:
            clean_name = payload.name
            for suffix in (' [fh]', ' @fh', '[fh]', '@fh', ' @FilamentHub', '@FilamentHub'):
                clean_name = clean_name.replace(suffix, '')
            clean_name = clean_name.strip()
            if clean_name != payload.name:
                result = await db.execute(
                    select(Preset).where(
                        Preset.name == clean_name,
                        Preset.user_id == current_user.id,
                    )
                )
                preset = result.scalars().first()

        # Reverse match: DB name has "[fh]" suffix, payload.name doesn't
        if preset is None:
            suffixed_name = f"{payload.name} [fh]"
            result = await db.execute(
                select(Preset).where(
                    Preset.name == suffixed_name,
                    Preset.user_id == current_user.id,
                )
            )
            preset = result.scalars().first()
            if preset:
                logger.info(
                    f"Found preset by reverse [fh] name match: "
                    f"'{payload.name}' → '{preset.name}' (id={preset.id})"
                )

    # =====================================================================
    # 2. ОПРЕДЕЛИТЬ FILAMENT
    # Если пресет уже существует и привязан к филаменту — переиспользуем его
    # =====================================================================
    if not is_allowed_orca_preset_name(
        payload.name,
        (
            preset.name
            if preset is not None
            else shared_source_preset.name
            if shared_source_preset is not None
            else None
        ),
    ):
        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=preset.id if preset is not None else payload.fhub_id,
            status="error",
            message=ERR_INVALID_FILENAME,
        )

    if recovery_only and preset is not None:
        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=preset.id,
            status="skipped",
            message="Preset already exists; recovery leaves it unchanged",
        )

    filament: Filament | None = None

    source_preset = preset or shared_source_preset
    if source_preset and source_preset.filament_id:
        # Пресет найден и привязан к филаменту — проверяем что филамент ещё жив
        filament = await db.get(Filament, source_preset.filament_id)
        if filament:
            logger.info(
                f"Reusing existing filament from preset (filament_id={filament.id}, "
                f"name='{filament.name}') — skipping filament search"
            )
        else:
            logger.warning(
                f"Preset {source_preset.id} had "
                f"filament_id={source_preset.filament_id} but filament was deleted. "
                f"Will search for a replacement."
            )

    # Если филамент ещё не определён — ищем/создаём
    if not filament:
        if payload.filament_id:
            # Явное указание filament_id в payload
            filament = await db.get(Filament, payload.filament_id)
            if filament is None:
                return OrcaSyncResult(
                    external_id=payload.external_id,
                    fhub_id=payload.fhub_id,
                    status="error",
                    message="Filament not found in FilamentHub",
                )
        elif payload.filament_name:
            material_type = _declared_material_type(payload)

            if is_our_preset:
                clean_filament_name = payload.filament_name.replace(' [fh]', '').replace('[fh]', '').strip()

                existing_filament = await _find_existing_filament(
                    filament_name=clean_filament_name,
                    material_type=material_type,
                    db=db,
                    brand_id=catalog_brand_id,
                )

                if existing_filament:
                    filament = existing_filament
                    logger.info(
                        f"Found existing Filament (id={filament.id}, name='{filament.name}') "
                        f"for preset '{payload.name}' (searched as '{clean_filament_name}')"
                    )
                else:
                    logger.warning(
                        f"Existing Filament not found for preset '{payload.name}' "
                        f"(searched: name='{clean_filament_name}', material_type='{material_type}'). "
                        f"Will try dedup guard or create new."
                    )
            else:
                # Черновики — НЕ создаем Filament
                filament = None
                logger.info(f"Preset '{payload.name}' is a draft - will create Preset without Filament")

    # Dedup guard: если филамент не найден, но is_our_preset — попробуем найти по brand + name
    if is_our_preset and not filament:
        active_brand_id = catalog_brand_id
        if not active_brand_id:
            logger.warning(
                f"[fh] preset '{payload.name}' has no matching catalog filament "
                f"and user has no authorized active brand. Storing as draft."
            )
            is_our_preset = False
        else:
            filament_name = payload.filament_name or "Imported from OrcaSlicer"
            material_type = _declared_material_type(payload)

            # Dedup: проверяем нет ли уже такого филамента у бренда
            clean_name = filament_name.replace(' [fh]', '').replace('[fh]', '').strip()
            result = await db.execute(
                select(Filament).where(
                    Filament.name == clean_name,
                    Filament.brand_id == active_brand_id,
                ).order_by(Filament.id.asc())
            )
            existing_brand_filament = result.scalars().first()

            if existing_brand_filament:
                filament = existing_brand_filament
                logger.info(
                    f"Dedup guard: found existing filament (id={filament.id}, name='{filament.name}') "
                    f"for brand_id={active_brand_id} — reusing instead of creating duplicate"
                )
            else:
                filament_slug = await choose_filament_slug(
                    db=db,
                    brand_id=active_brand_id,
                    name=clean_name,
                    color_name=None,
                )
                if filament_slug is None:
                    logger.warning(
                        "Preset '%s' has an ambiguous public filament slug; storing it as a draft",
                        payload.name,
                    )
                    is_our_preset = False
                else:
                    filament = Filament(
                        contributed_by_organization_id=current_user.active_organization_id,
                        name=clean_name,
                        slug=filament_slug,
                        material_type=material_type,
                        brand_id=active_brand_id,
                        diameter=1.75,
                        active=True,
                    )
                    db.add(filament)
                    await db.flush()

                    logger.info(
                        f"Created Filament (id={filament.id}, name='{clean_name}') "
                        f"for preset '{payload.name}'"
                    )

    # Обновляем external_id если его нет
    if preset and not preset.external_id and payload.external_id:
        preset.external_id = payload.external_id
        logger.info(f"Updated preset {preset.id} external_id to {payload.external_id}")

    # Приоритет 6: Проверка derived-меток (anti-cycle)
    # Если пресет не найден — возможно, черновик уже был промоутирован в FH-пресет.
    # Проверяем, есть ли активный пресет, созданный из шаблона с таким же external_id или draft_id.
    if preset is None and not is_our_preset:
        derived_preset = None

        # 5a. Новые публикации держат account-local identity в приватном
        # import_evidence. Legacy public markers remain a read-only fallback so
        # an old promoted draft does not resurrect after this privacy fix.
        if payload.external_id:
            result = await db.execute(
                select(Preset).where(
                    or_(
                        Preset.import_evidence["promotion_identity"]["external_id"].as_string()
                        == payload.external_id,
                        Preset.orcaslicer_settings["derived_from_external_id"].as_string()
                        == payload.external_id,
                    ),
                    Preset.user_id == current_user.id,
                    Preset.active == True,
                )
            )
            derived_preset = result.scalars().first()

        # 5b. Проверяем по derived_from_draft_id (для шаблонов без external_id)
        if derived_preset is None:
            # Генерируем draft_id так же, как при создании черновика
            if fhub_draft_id:
                check_draft_id = fhub_draft_id
            elif payload.external_id:
                check_draft_id = f"draft_{current_user.id}_{payload.external_id}"
            else:
                name_hash = hashlib.md5((payload.name or "").encode()).hexdigest()[:8]
                check_draft_id = f"draft_{current_user.id}_{name_hash}"

            result = await db.execute(
                select(Preset).where(
                    or_(
                        Preset.import_evidence["promotion_identity"]["draft_id"].as_string()
                        == check_draft_id,
                        Preset.orcaslicer_settings["derived_from_draft_id"].as_string()
                        == check_draft_id,
                    ),
                    Preset.user_id == current_user.id,
                    Preset.active == True,
                )
            )
            derived_preset = result.scalars().first()

        if derived_preset:
            logger.info(
                f"Skipping template '{payload.name}' — already promoted to "
                f"FH preset id={derived_preset.id} name='{derived_preset.name}'"
            )
            return OrcaSyncResult(
                external_id=payload.external_id,
                fhub_id=derived_preset.id,
                status="skipped",
                message="Template already promoted to FilamentHub preset",
            )

    shared_source_version_id = None
    if shared_source_preset is not None:
        from app.services import preset_version_service

        if payload.base_version_id is not None:
            source_version = await preset_version_service.get_version(
                db, shared_source_preset.id, payload.base_version_id
            )
            if source_version is None:
                return OrcaSyncResult(
                    external_id=payload.external_id,
                    fhub_id=shared_source_preset.id,
                    status="error",
                    message=ERR_PRESET_VERSION_NOT_FOUND,
                )
        else:
            source_version = await preset_version_service.get_latest_version(
                db, shared_source_preset.id
            )
        if source_version is not None:
            shared_source_version_id = source_version.id

    if shared_source_preset is not None and _payload_matches_shared_preset(
        shared_source_preset, payload
    ):
        logger.debug(
            "Official preset %s returned unchanged; keeping the Organization asset immutable",
            shared_source_preset.id,
        )
        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=shared_source_preset.id,
            status="skipped",
            message="Official preset unchanged",
        )

    if preset:
        # Обновляем существующий пресет
        # Проверяем конфликты (timestamp-based resolution)
        # Сравниваем версии: обновляем только если версия из OrcaSlicer новее
        should_update = True

        # Получаем timestamp из FilamentHub (preset.updated_at)
        preset_db_updated_at = preset.updated_at

        # Получаем timestamp из OrcaSlicer (из payload или orcaslicer_settings)
        payload_updated_at = None

        # 1. Проверяем updated_at в orcaslicer_settings
        if payload.orcaslicer_settings:
            payload_updated_at = payload.orcaslicer_settings.get("updated_at")

        # 2. Если нет updated_at в orcaslicer_settings - сравниваем содержимое пресета
        # OrcaSlicer НЕ отправляет updated_at в JSON (только в .info файле)
        # Сравниваем весь orcaslicer_settings целиком (включая start_gcode, end_gcode и все параметры)
        if not payload_updated_at:
            # Нормализуем JSON для сравнения (сортируем ключи, убираем None)
            def normalize_for_hash(data: dict | None) -> str:
                if not data:
                    return ""
                # Убираем None значения, сортируем ключи
                cleaned = {k: v for k, v in data.items() if v is not None}
                return json.dumps(cleaned, sort_keys=True, ensure_ascii=False)

            # Сравниваем orcaslicer_settings целиком
            payload_settings_hash = hashlib.md5(
                normalize_for_hash(payload.orcaslicer_settings).encode('utf-8')
            ).hexdigest()

            preset_settings_hash = hashlib.md5(
                normalize_for_hash(preset.orcaslicer_settings).encode('utf-8')
            ).hexdigest()

            settings_changed = payload_settings_hash != preset_settings_hash

            # Также проверяем базовые параметры (на случай если они не в orcaslicer_settings)
            basic_params_changed = (
                (payload.extruder_temp is not None and preset.extruder_temp != payload.extruder_temp) or
                (payload.bed_temp is not None and preset.bed_temp != payload.bed_temp) or
                (payload.name and preset.name != payload.name.replace(' @fh', '').replace('@fh', '').replace(' @FilamentHub', '').replace('@FilamentHub', '').strip())
            )

            if settings_changed or basic_params_changed:
                should_update = True
                logger.info(
                    f"Preset {preset.id} will update: content changed "
                    f"(settings_changed={settings_changed}, basic_params_changed={basic_params_changed})"
                )
            else:
                should_update = False
                logger.debug(
                    f"Preset {preset.id} not updated: no changes detected "
                    f"(name='{preset.name}', external_id={preset.external_id})"
                )
        else:
            # Есть updated_at в payload - сравниваем
            try:
                payload_dt = datetime.fromisoformat(payload_updated_at.replace("Z", "+00:00"))

                # Сравниваем с preset.updated_at
                if preset_db_updated_at:
                    # Убеждаемся что оба datetime с timezone
                    preset_dt = preset_db_updated_at
                    if preset_dt.tzinfo is None:
                        preset_dt = preset_dt.replace(tzinfo=timezone.utc)
                    if payload_dt.tzinfo is None:
                        payload_dt = payload_dt.replace(tzinfo=timezone.utc)

                    if payload_dt > preset_dt:
                        # OrcaSlicer версия новее - обновляем
                        should_update = True
                        logger.debug(
                            f"Preset {preset.id} will update: OrcaSlicer is newer "
                            f"(OrcaSlicer: {payload_dt}, FilamentHub: {preset_db_updated_at})"
                        )
                    else:
                        # FilamentHub версия новее или равна - не обновляем
                        should_update = False
                        logger.info(
                            f"Preset {preset.id} not updated: FilamentHub version is newer or equal "
                            f"(FilamentHub: {preset_db_updated_at}, OrcaSlicer: {payload_dt})"
                        )
                else:
                    # Нет preset.updated_at - обновляем
                    should_update = True
            except (ValueError, AttributeError) as e:
                logger.warning(f"Failed to parse updated_at timestamp '{payload_updated_at}': {e}")
                # Если не удалось распарсить, не обновляем (для безопасности)
                should_update = False

        # КРИТИЧНО: Убеждаемся, что запись в user_saved_presets существует (даже если пресет не обновляется)
        # Это важно для пресетов, импортированных до добавления логики user_saved_presets
        from app.models.user_saved_preset import UserSavedPreset
        saved_preset_check = await db.execute(
            select(UserSavedPreset).where(
                UserSavedPreset.user_id == current_user.id,
                UserSavedPreset.preset_id == preset.id,
            )
        )
        existing_saved_preset = saved_preset_check.scalar_one_or_none()

        if not existing_saved_preset:
            # Создаём запись в user_saved_presets если её нет
            saved_preset = UserSavedPreset(
                user_id=current_user.id,
                preset_id=preset.id,
                # A draft came from the user's own slicer and must not be sent
                # back: the original file is already there. Synchronisation turns
                # on when the draft is bound to a filament and the user asks for
                # it, not by the mere fact of import.
                sync=bool(preset.active and preset.filament_id),
            )
            db.add(saved_preset)
            try:
                await db.flush()
            except IntegrityError:
                await db.rollback()
                logger.debug(f"user_saved_preset already exists (race condition) for preset {preset.id}")
            else:
                logger.info(f"Created user_saved_preset record for existing preset {preset.id}")
        else:
            logger.debug(f"user_saved_preset record already exists for preset {preset.id}")

        if should_update:
            # Убираем постфиксы FilamentHub из названия для отображения на сайте
            clean_name = payload.name if payload.name else preset.name
            for suffix in (' [fh]', ' @fh', '[fh]', '@fh', ' @FilamentHub', '@FilamentHub'):
                clean_name = clean_name.replace(suffix, '')
            preset.name = clean_name
            # Обновляем filament_id только для наших пресетов (не для черновиков)
            # КРИТИЧНО: Для черновиков filament_id остается None до активации пользователем
            if is_our_preset and filament and preset.filament_id != filament.id:
                logger.info(
                    f"Updating preset {preset.id} filament_id from {preset.filament_id} to {filament.id} "
                    f"(filament: '{filament.name}')"
                )
                preset.filament_id = filament.id
            if payload.description is not None:
                preset.description = payload.description
            # Используем проверенные реальные значения из orcaslicer_settings для fallback
            if payload.extruder_temp is not None:
                preset.extruder_temp = payload.extruder_temp
            elif extracted.get("extruder_temp") is not None:
                preset.extruder_temp = extracted["extruder_temp"]
            if payload.bed_temp is not None:
                preset.bed_temp = payload.bed_temp
            elif extracted.get("bed_temp") is not None:
                preset.bed_temp = extracted["bed_temp"]
            if payload.flow_rate is not None:
                preset.flow_rate = payload.flow_rate
            elif "flow_rate" in extracted:
                preset.flow_rate = extracted["flow_rate"]
            if payload.fan_speed is not None:
                preset.fan_speed = payload.fan_speed
            elif "fan_speed" in extracted:
                preset.fan_speed = extracted["fan_speed"]
            if payload.retraction_length is not None:
                preset.retraction_length = payload.retraction_length
            elif "retraction_length" in extracted:
                preset.retraction_length = extracted["retraction_length"]
            if payload.retraction_speed is not None:
                preset.retraction_speed = payload.retraction_speed
            elif "retraction_speed" in extracted:
                preset.retraction_speed = extracted["retraction_speed"]
            if payload.orcaslicer_settings:
                # Сохраняем метки FilamentHub при обновлении
                # Если это черновик - сохраняем fhub_draft_id
                # Если это наш пресет - сохраняем fhub_id и fhub_source
                updated_settings = merge_orca_roundtrip_settings(
                    preset.orcaslicer_settings,
                    payload.orcaslicer_settings,
                    "filament",
                )

                # Сохраняем существующие метки, если они есть
                if preset.orcaslicer_settings:
                    existing_fhub_draft_id = preset.orcaslicer_settings.get("fhub_draft_id")
                    existing_fhub_id = preset.orcaslicer_settings.get("fhub_id")
                    existing_fhub_source = preset.orcaslicer_settings.get("fhub_source")

                    # Если это черновик - сохраняем fhub_draft_id
                    if existing_fhub_draft_id and not preset.active:
                        updated_settings["fhub_draft_id"] = existing_fhub_draft_id
                    # Если это наш пресет - сохраняем метки
                    elif existing_fhub_id and existing_fhub_source == "filamenthub":
                        updated_settings["fhub_id"] = existing_fhub_id
                        updated_settings["fhub_source"] = existing_fhub_source
                    # Если это наш пресет, но меток еще нет - добавляем их
                    elif is_our_preset and not existing_fhub_id:
                        updated_settings["fhub_id"] = str(preset.id)
                        updated_settings["fhub_source"] = "filamenthub"
                        logger.info(f"Added fhub_id and fhub_source to preset {preset.id} (found by cleaned name)")

                preset.orcaslicer_settings = updated_settings
            if inherited_temperatures(preset.orcaslicer_settings):
                preset.orcaslicer_settings = forget_inherited_temperatures(
                    preset.orcaslicer_settings,
                    _sent_temperatures(payload, extracted),
                )
            if not is_our_preset:
                preset.import_evidence = refresh_import_evidence(
                    preset.import_evidence,
                    settings=payload.orcaslicer_settings,
                    source=payload.source,
                    external_id=payload.external_id,
                    name=payload.name,
                    source_version=payload.source_version,
                    capture_mode=payload.capture_mode,
                )
                if not is_our_preset and not preset.demand_signature:
                    preset.demand_signature = preset_demand_signature(
                        payload.orcaslicer_settings, payload.name
                    )
            # Примечание: Preset НЕ имеет поля notes, сохраняем в orcaslicer_settings если нужно
            if payload.notes is not None:
                if preset.orcaslicer_settings is None:
                    preset.orcaslicer_settings = {}
                preset.orcaslicer_settings["notes"] = payload.notes
            if payload.source:
                preset.source = payload.source
            if payload.external_id:
                preset.external_id = payload.external_id
            # Для наших пресетов всегда active=True (это пресеты из каталога)
            if is_our_preset and not preset.active:
                preset.active = True
                logger.info(f"Activated preset {preset.id} (found by cleaned name for [fh] preset)")
            # Обновляем updated_at вручную, чтобы отметить, что пресет был изменен
            preset.updated_at = datetime.now(timezone.utc)
            await _apply_orca_import_moderation(preset, filament, db)

            return OrcaSyncResult(
                external_id=payload.external_id,
                fhub_id=preset.id,
                status="updated",
                message="Preset updated",
            )
        else:
            return OrcaSyncResult(
                external_id=payload.external_id,
                fhub_id=preset.id,
                status="skipped",
                message="Preset not updated: FilamentHub version is newer",
            )
    else:
        # Перед созданием нового пресета проверим, нет ли уже существующего с таким же именем
        # Для пресетов с Filament - ищем по filament_id
        # Для черновиков - ищем по filament_id IS NULL

        if filament:
            result = await db.execute(
                select(Preset).where(
                    Preset.filament_id == filament.id,
                    Preset.name == payload.name,
                    Preset.user_id == current_user.id,
                )
            )
        else:
            # Для черновиков ищем по filament_id IS NULL
            result = await db.execute(
                select(Preset).where(
                    Preset.filament_id.is_(None),
                    Preset.name == payload.name,
                    Preset.user_id == current_user.id,
                )
            )
        existing_preset = result.scalar_one_or_none()

        if existing_preset:
            if recovery_only:
                return OrcaSyncResult(
                    external_id=payload.external_id,
                    fhub_id=existing_preset.id,
                    status="skipped",
                    message="Preset already exists; recovery leaves it unchanged",
                )
            # Обновляем существующий preset вместо создания нового
            logger.info(f"Found existing preset {existing_preset.id} for filament {filament.id} and name '{payload.name}', updating instead of creating")
            preset = existing_preset

            # Обновляем поля (аналогично выше)
            # Стрипаем постфиксы FilamentHub из имени
            update_name = payload.name or preset.name
            for suffix in (' [fh]', ' @fh', '[fh]', '@fh', ' @FilamentHub', '@FilamentHub'):
                update_name = update_name.replace(suffix, '')
            preset.name = update_name
            if payload.description is not None:
                preset.description = payload.description
            # Используем проверенные реальные значения из orcaslicer_settings для fallback
            if payload.extruder_temp is not None:
                preset.extruder_temp = payload.extruder_temp
            elif extracted.get("extruder_temp") is not None:
                preset.extruder_temp = extracted["extruder_temp"]
            if payload.bed_temp is not None:
                preset.bed_temp = payload.bed_temp
            elif extracted.get("bed_temp") is not None:
                preset.bed_temp = extracted["bed_temp"]
            if payload.flow_rate is not None:
                preset.flow_rate = payload.flow_rate
            elif "flow_rate" in extracted:
                preset.flow_rate = extracted["flow_rate"]
            if payload.fan_speed is not None:
                preset.fan_speed = payload.fan_speed
            elif "fan_speed" in extracted:
                preset.fan_speed = extracted["fan_speed"]
            if payload.retraction_length is not None:
                preset.retraction_length = payload.retraction_length
            elif "retraction_length" in extracted:
                preset.retraction_length = extracted["retraction_length"]
            if payload.retraction_speed is not None:
                preset.retraction_speed = payload.retraction_speed
            elif "retraction_speed" in extracted:
                preset.retraction_speed = extracted["retraction_speed"]
            if payload.orcaslicer_settings:
                # Сохраняем метки FilamentHub при обновлении
                updated_settings = merge_orca_roundtrip_settings(
                    preset.orcaslicer_settings,
                    payload.orcaslicer_settings,
                    "filament",
                )

                # Сохраняем существующие метки, если они есть
                if preset.orcaslicer_settings:
                    existing_fhub_draft_id = preset.orcaslicer_settings.get("fhub_draft_id")
                    existing_fhub_id = preset.orcaslicer_settings.get("fhub_id")
                    existing_fhub_source = preset.orcaslicer_settings.get("fhub_source")

                    # Если это черновик - сохраняем fhub_draft_id
                    if existing_fhub_draft_id and not preset.active:
                        updated_settings["fhub_draft_id"] = existing_fhub_draft_id
                    # Если это наш пресет - сохраняем метки
                    elif existing_fhub_id and existing_fhub_source == "filamenthub":
                        updated_settings["fhub_id"] = existing_fhub_id
                        updated_settings["fhub_source"] = existing_fhub_source

                preset.orcaslicer_settings = updated_settings
            if inherited_temperatures(preset.orcaslicer_settings):
                preset.orcaslicer_settings = forget_inherited_temperatures(
                    preset.orcaslicer_settings,
                    _sent_temperatures(payload, extracted),
                )
            if not is_our_preset:
                preset.import_evidence = refresh_import_evidence(
                    preset.import_evidence,
                    settings=payload.orcaslicer_settings,
                    source=payload.source,
                    external_id=payload.external_id,
                    name=payload.name,
                    source_version=payload.source_version,
                    capture_mode=payload.capture_mode,
                )
                if not is_our_preset and not preset.demand_signature:
                    preset.demand_signature = preset_demand_signature(
                        payload.orcaslicer_settings, payload.name
                    )
            if payload.external_id:
                preset.external_id = payload.external_id
            # КРИТИЧНО: НЕ меняем sync_enabled автоматически! Это исключительно пользовательский выбор.
            await _apply_orca_import_moderation(preset, filament, db)

            # Flush, not commit: the whole batch is one transaction, so a failure
            # on a later preset cannot leave half of the sync applied — and the
            # account lock lives until that transaction ends.
            await db.flush()

            return OrcaSyncResult(
                external_id=payload.external_id,
                fhub_id=preset.id,
                status="updated",
                message="Preset updated (existing found by name)",
            )

        # Создаем новый пресет (черновик)
        # Примечание: Preset не имеет поля slug (только Filament имеет slug)

        # Используем проверенные реальные значения из orcaslicer_settings
        extruder_temp = payload.extruder_temp if payload.extruder_temp is not None else extracted.get("extruder_temp")
        bed_temp = payload.bed_temp if payload.bed_temp is not None else extracted.get("bed_temp")
        # The columns are required, so a temperature the profile leaves to its
        # Orca parent gets a stand-in that is recorded and never exported.
        sent_temperatures = _sent_temperatures(payload, extracted)
        stand_ins = {
            field: placeholder
            for field, placeholder in TEMPERATURE_PLACEHOLDERS.items()
            if field not in sent_temperatures
        }
        if extruder_temp is None:
            extruder_temp = TEMPERATURE_PLACEHOLDERS["extruder_temp"]
        if bed_temp is None:
            bed_temp = TEMPERATURE_PLACEHOLDERS["bed_temp"]

        # Убираем постфиксы FilamentHub из названия для отображения на сайте
        clean_name = payload.name if payload.name else 'Unnamed Preset'
        for suffix in (' [fh]', ' @fh', '[fh]', '@fh', ' @FilamentHub', '@FilamentHub'):
            clean_name = clean_name.replace(suffix, '')

        # Подготавливаем orcaslicer_settings с метками
        preset_orcaslicer_settings = with_inherited_temperatures(
            payload.orcaslicer_settings, stand_ins
        )

        # Если это не наш пресет (черновик) - добавляем fhub_draft_id для предотвращения дубликатов
        if not is_our_preset:
            # Генерируем уникальный ID черновика
            # Используем хеш имени вместо 'new' для уникальности при null external_id
            if fhub_draft_id:
                draft_id = fhub_draft_id
            elif payload.external_id:
                draft_id = f"draft_{current_user.id}_{payload.external_id}"
            else:
                name_hash = hashlib.md5((payload.name or "").encode()).hexdigest()[:8]
                draft_id = f"draft_{current_user.id}_{name_hash}"
            preset_orcaslicer_settings["fhub_draft_id"] = draft_id
            logger.debug(f"Adding fhub_draft_id={draft_id} to new draft preset")

            # Store orphaned preset metadata if present
            if payload.orphaned:
                preset_orcaslicer_settings["orphaned"] = True
                preset_orcaslicer_settings["orphaned_reason"] = payload.orphaned_reason or "parent_not_found"
                if payload.original_inherits:
                    preset_orcaslicer_settings["original_inherits"] = payload.original_inherits
        else:
            # Для наших пресетов добавляем fhub_id и fhub_source
            preset_orcaslicer_settings["fhub_id"] = None  # Будет установлен после flush
            preset_orcaslicer_settings["fhub_source"] = "filamenthub"

        preset = Preset(
            name=clean_name,
            description=payload.description,
            filament_id=filament.id if filament else None,  # КРИТИЧНО: Для черновиков filament_id=None
            user_id=current_user.id,
            created_by_user_id=current_user.id,
            derived_from_preset_id=(
                shared_source_preset.id if shared_source_preset is not None else None
            ),
            derived_from_version_id=(
                shared_source_version_id
            ),
            extruder_temp=extruder_temp,
            bed_temp=bed_temp,
            flow_rate=payload.flow_rate if payload.flow_rate is not None else extracted.get("flow_rate"),
            fan_speed=payload.fan_speed if payload.fan_speed is not None else extracted.get("fan_speed"),
            retraction_length=(
                payload.retraction_length
                if payload.retraction_length is not None
                else extracted.get("retraction_length")
            ),
            retraction_speed=(
                payload.retraction_speed
                if payload.retraction_speed is not None
                else extracted.get("retraction_speed")
            ),
            orcaslicer_settings=preset_orcaslicer_settings,
            import_evidence=(
                None
                if is_our_preset
                else new_import_evidence(
                    settings=payload.orcaslicer_settings,
                    source=payload.source,
                    external_id=payload.external_id,
                    name=payload.name,
                    source_version=payload.source_version,
                    capture_mode=payload.capture_mode,
                )
            ),
            demand_signature=(
                None
                if is_our_preset
                else preset_demand_signature(payload.orcaslicer_settings, payload.name)
            ),
            is_official=False,
            # ВАЖНО: Для пресетов с @FilamentHub всегда active=True (это наши пресеты из каталога)
            # Для остальных - active=False (черновики пользователя)
            active=not recovery_only and (
                True
                if is_our_preset or shared_source_preset is not None
                else (payload.active if payload.active is not None else False)
            ),
            moderation_status=PresetModerationStatus.PENDING,
            source=payload.source or "orcaslicer",
            external_id=payload.external_id,
            # КРИТИЧНО: Этого поля больше НЕТ в модели Preset!
            # sync теперь управляется через user_saved_presets
            # Запись в user_saved_presets создаётся автоматически при создании пресета (см. presets.py:249)
            # Примечание: Preset НЕ имеет поля notes, сохраняем в orcaslicer_settings если нужно
        )
        db.add(preset)
        await db.flush()  # Получаем ID пресета

        # КРИТИЧНО: Создаём запись в user_saved_presets (аналогично presets.py:249)
        # Это нужно для единой логики синхронизации - все пресеты в "Профили филамента" хранят sync в user_saved_presets
        from app.models.user_saved_preset import UserSavedPreset
        saved_preset = UserSavedPreset(
            user_id=current_user.id,
            preset_id=preset.id,
            # A finished preset the user exported keeps synchronising; a draft
            # does not, because its original already lives in that slicer and a
            # managed copy beside it is a duplicate nobody asked for.
            sync=bool(preset.active and preset.filament_id),
        )
        db.add(saved_preset)

        # Обновляем fhub_id для наших пресетов после получения ID
        if is_our_preset:
            if preset.orcaslicer_settings is None:
                preset.orcaslicer_settings = {}
            # ВАЖНО: Сохраняем как строку для консистентности с JSON
            preset.orcaslicer_settings["fhub_id"] = str(preset.id)
            preset.orcaslicer_settings["fhub_source"] = "filamenthub"

        await _apply_orca_import_moderation(preset, filament, db)

        if not is_our_preset:
            from app.services.preset_funnel_metrics import record_preset_funnel_event

            record_preset_funnel_event(db, "imported")

        if filament:
            logger.info(
                f"🆕 Created new Preset (id={preset.id}, name='{payload.name}') "
                f"for Filament '{filament.name}' (id={filament.id}) from OrcaSlicer. "
                f"This is a {'active' if is_our_preset else 'draft'} preset."
            )
        else:
            logger.info(
                f"🆕 Created new draft Preset (id={preset.id}, name='{payload.name}') "
                f"from OrcaSlicer without Filament. "
                f"User can activate it by selecting/creating a Filament in UI."
            )

        return OrcaSyncResult(
            external_id=payload.external_id,
            fhub_id=preset.id,
            status="created",
            message=(
                "Personal fork created"
                if shared_source_preset is not None
                else "Preset created as draft"
            ),
        )


@router.post(
    "/filaments/import",
    response_model=FilamentPresetSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def import_filament_presets(
    payload: FilamentPresetSyncRequest,
    current_user: Annotated[User, Depends(require_preset_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FilamentPresetSyncResponse:
    """Import or update filament presets submitted by OrcaSlicer.

    The plugin filters out system/vendor presets before this endpoint. Managed
    FilamentHub profiles update their catalogue preset; other user profiles are
    preserved as private drafts until the user reviews and publishes them.
    """
    try:
        logger.info(f"Import filament presets request: user_id={current_user.id}, profiles_count={len(payload.profiles)}")

        # Проверяем разрешение на импорт filament presets
        if not current_user.allow_filament_presets_import:
            raise_error(status.HTTP_403_FORBIDDEN, ERR_IMPORT_FILAMENT_DISABLED)

        # Лимит на количество профилей (50 для MVP)
        MAX_PROFILES_PER_REQUEST = 50
        if len(payload.profiles) > MAX_PROFILES_PER_REQUEST:
            raise_error(
                status.HTTP_400_BAD_REQUEST,
                ERR_TOO_MANY_PROFILES,
                {"count": len(payload.profiles), "max": MAX_PROFILES_PER_REQUEST},
            )

        await hold_account_import_lock(db, current_user.id)

        results: list[OrcaSyncResult] = []

        for idx, item in enumerate(payload.profiles):
            try:
                logger.debug(f"Processing filament preset {idx+1}/{len(payload.profiles)}: name='{item.name}', external_id='{item.external_id}'")
                result = await _upsert_filament_preset(
                    payload=item,
                    current_user=current_user,
                    db=db,
                )
                if result.status != "error":
                    await observe_orca_schema_fields(
                        db=db,
                        settings=item.orcaslicer_settings,
                        scope="filament",
                    )
                logger.debug(f"Filament preset {idx+1} processed: status={result.status}, fhub_id={result.fhub_id}")

                # Record a version for the synced preset (best-effort: never
                # let version bookkeeping break the sync). Squash logic folds
                # rapid consecutive orca_sync edits into one timeline entry.
                if result.status in ("created", "updated") and result.fhub_id:
                    try:
                        from app.models.preset_version import PresetVersionSource
                        from app.services import preset_version_service

                        synced_preset = await db.get(Preset, result.fhub_id)
                        if synced_preset is not None:
                            parent_version_id = None
                            if item.base_version_id is not None:
                                base_version = await preset_version_service.get_version(
                                    db, synced_preset.id, item.base_version_id
                                )
                                if base_version is not None:
                                    parent_version_id = base_version.id
                            recorded_version = await preset_version_service.record_version(
                                db,
                                synced_preset,
                                source=PresetVersionSource.ORCA_SYNC,
                                user_id=current_user.id,
                                parent_version_id=parent_version_id,
                            )
                            selected_version = (
                                recorded_version
                                or await preset_version_service.get_latest_version(
                                    db, synced_preset.id
                                )
                            )
                            if selected_version is not None:
                                from app.models.user_saved_preset import UserSavedPreset

                                saved_result = await db.execute(
                                    select(UserSavedPreset).where(
                                        UserSavedPreset.user_id == current_user.id,
                                        UserSavedPreset.preset_id == synced_preset.id,
                                    )
                                )
                                saved_row = saved_result.scalar_one_or_none()
                                if saved_row is not None:
                                    saved_row.selected_version_id = selected_version.id
                                    saved_row.seen_version_id = selected_version.id
                                result = result.model_copy(
                                    update={"version_id": selected_version.id}
                                )

                            if not synced_preset.active:
                                from app.services.preset_draft_analysis import (
                                    analyze_preset_draft,
                                )

                                analysis = await analyze_preset_draft(db, synced_preset)
                                if result.status == "created" and analysis.confirmed_fields:
                                    from app.services.preset_funnel_metrics import (
                                        record_preset_funnel_event,
                                    )

                                    record_preset_funnel_event(db, "recognized")
                                result = result.model_copy(update={
                                    "review_state": analysis.review_state,
                                    "important_decisions": len(analysis.preset_decisions)
                                    + len(analysis.catalog_decisions),
                                    "preset_readiness_percent": analysis.preset_readiness_percent,
                                    "catalog_readiness_percent": analysis.catalog_readiness_percent,
                                })
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            f"Failed to record version or draft review for preset {result.fhub_id}",
                            exc_info=True,
                        )
            except HTTPException as exc:
                logger.warning(f"Failed to sync filament preset {idx+1} (name='{item.name}'): {exc.detail}")
                result = OrcaSyncResult(
                    external_id=getattr(item, "external_id", None),
                    fhub_id=getattr(item, "fhub_id", None),
                    status="error",
                    message=exc.detail,
                )
            except Exception:  # noqa: BLE001
                logger.exception(f"Unexpected error while syncing filament preset {idx+1} (name='{getattr(item, 'name', 'unknown')}')")
                result = OrcaSyncResult(
                    external_id=getattr(item, "external_id", None),
                    fhub_id=getattr(item, "fhub_id", None),
                    status="error",
                    # Подробности уже в логе строкой выше: текст исключения
                # называет таблицы, ограничения и куски SQL — наружу ему нельзя.
                message=ERR_SYNC_ITEM_FAILED,
                )
            results.append(result)

        await db.commit()
        return FilamentPresetSyncResponse(results=results)
    except HTTPException:
        # Пробрасываем HTTPException как есть
        raise
    except Exception:  # noqa: BLE001
        # Ловим все остальные исключения и возвращаем 500 с деталями
        logger.exception("Critical error in import_filament_presets endpoint")
        await db.rollback()
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_INTERNAL_ERROR)


@router.get("/sync-prefs")
async def get_sync_prefs(
    current_user: Annotated[User, Depends(require_preset_read)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Sync preferences the plugin reads with its preset-scoped token (it never
    holds a full account session, so /auth/me is out of reach)."""
    from app.services.printer_identity_service import discovery_key, workshop_discovery_key

    return {
        "printer_discovery_key": await discovery_key(db, current_user.id),
        # Only inside a workshop; a client that has it also sends each device
        # signed with it, so members' setups find the workshop's card.
        "shared_discovery_key": await workshop_discovery_key(db, current_user.id),
        "manual_filament_recovery": True,
        "auto_import_local_presets": bool(current_user.auto_import_local_presets),
        "sync_printer_endpoints": bool(current_user.sync_printer_endpoints),
        "allow_filament_presets_import": bool(
            current_user.allow_filament_presets_import
        ),
        "allow_filament_presets_export": bool(
            current_user.allow_filament_presets_export
        ),
        "allow_printer_profiles_import": bool(
            current_user.allow_printer_profiles_import
        ),
        "allow_printer_profiles_export": bool(
            current_user.allow_printer_profiles_export
        ),
        "allow_print_profiles_import": bool(
            current_user.allow_print_profiles_import
        ),
        "allow_print_profiles_export": bool(
            current_user.allow_print_profiles_export
        ),
    }


async def _deleted_preset_summary(
    db: AsyncSession, notification_id: int
) -> dict[str, int]:
    """Return bounded compatibility metadata for unresolved decision rows."""
    remaining_count, created_count, saved_count = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(DeletedPresetDecisionItem.is_created.is_(True)),
                func.count().filter(DeletedPresetDecisionItem.is_saved.is_(True)),
            ).where(
                DeletedPresetDecisionItem.notification_id == notification_id,
                DeletedPresetDecisionItem.resolved_at.is_(None),
            )
        )
    ).one()
    return {
        "remaining_count": int(remaining_count or 0),
        "created_count": int(created_count or 0),
        "saved_count": int(saved_count or 0),
    }


@router.post(
    "/deleted-presets", response_model=DeletedPresetsResponse, status_code=status.HTTP_200_OK
)
async def report_deleted_presets(
    request: DeletedPresetsRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> DeletedPresetsResponse:
    """Append Orca-local deletions to the user's durable decision queue."""
    if not request.deleted_presets:
        return DeletedPresetsResponse(message="No deleted presets to report")

    incoming = {preset.preset_id: preset for preset in request.deleted_presets}
    # Actions and reports lock the same user row first, including saved-rule handling.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    created_ids = set(
        (
            await db.scalars(
                select(Preset.id).where(
                    Preset.id.in_(incoming),
                    Preset.user_id == current_user.id,
                )
            )
        ).all()
    )
    saved_ids = set(
        (
            await db.scalars(
                select(UserSavedPreset.preset_id).where(
                    UserSavedPreset.user_id == current_user.id,
                    UserSavedPreset.preset_id.in_(incoming),
                )
            )
        ).all()
    ) - created_ids

    user_rule = locked_user.deleted_preset_rule if locked_user else None
    user_rule = user_rule or "always_ask"
    if user_rule == "always_restore":
        return DeletedPresetsResponse(
            message="All presets will be restored automatically",
            rule=user_rule,
            preset_count=len(incoming),
            created_count=len(created_ids),
            saved_count=len(saved_ids),
        )
    if user_rule == "always_delete":
        if saved_ids:
            await db.execute(
                delete(UserSavedPreset).where(
                    UserSavedPreset.user_id == current_user.id,
                    UserSavedPreset.preset_id.in_(saved_ids),
                )
            )
        await db.commit()
        return DeletedPresetsResponse(
            message="Saved presets removed automatically",
            rule=user_rule,
            preset_count=len(incoming),
            created_count=len(created_ids),
            saved_count=len(saved_ids),
        )

    # Every writer takes the same per-user row lock before notification/item locks.
    # This serializes creation and mutation of the user's one unread decision queue.
    notification = await db.scalar(
        select(Notification)
        .where(
            Notification.user_id == current_user.id,
            Notification.type == NotificationType.PRESET_LOCALLY_DELETED,
            Notification.read.is_(False),
        )
        .order_by(Notification.id.desc())
        .with_for_update()
    )
    if notification is None:
        notification = Notification(
            user_id=current_user.id,
            type=NotificationType.PRESET_LOCALLY_DELETED,
            title="deleted_presets_detected",
            message="deleted_presets_detected_message",
            link=None,
            extra_data={"remaining_count": 0, "created_count": 0, "saved_count": 0},
            read=False,
        )
        db.add(notification)
        await db.flush()

    existing_rows = {
        row.preset_id: row
        for row in (
            await db.scalars(
                select(DeletedPresetDecisionItem).where(
                    DeletedPresetDecisionItem.notification_id == notification.id,
                    DeletedPresetDecisionItem.preset_id.in_(incoming),
                )
            )
        ).all()
    }
    reported_at = datetime.now(timezone.utc)
    for preset_id, preset in incoming.items():
        snapshot = {
            "preset_id": preset_id,
            "preset_name": preset.preset_name,
            "bundle_preset_name": preset.bundle_preset_name,
            "is_created": preset_id in created_ids,
            "is_saved": preset_id in saved_ids,
        }
        row = existing_rows.get(preset_id)
        if row is None:
            db.add(
                DeletedPresetDecisionItem(
                    notification_id=notification.id,
                    reported_at=reported_at,
                    **snapshot,
                )
            )
        else:
            row.preset_name = preset.preset_name
            row.bundle_preset_name = preset.bundle_preset_name
            row.is_created = preset_id in created_ids
            row.is_saved = preset_id in saved_ids

    await db.flush()
    notification.extra_data = await _deleted_preset_summary(db, notification.id)
    notification.title = "deleted_presets_detected"
    notification.message = "deleted_presets_detected_message"
    await db.commit()

    return DeletedPresetsResponse(
        message="Notification created",
        notification_id=notification.id,
        preset_count=len(incoming),
        created_count=len(created_ids),
        saved_count=len(saved_ids),
    )


@router.post(
    "/deleted-presets/{notification_id}/action",
    response_model=DeletedPresetActionResponse,
    status_code=status.HTTP_200_OK,
)
async def handle_deleted_preset_action(
    notification_id: int,
    action: DeletedPresetAction,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> DeletedPresetActionResponse:
    """Atomically resolve selected or all pending decisions in one owned queue."""
    if not action.apply_to_all and not action.preset_ids:
        raise_error(400, ERR_PRESET_IDS_REQUIRED)

    locked_user = await db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    notification = await db.scalar(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id,
            Notification.type == NotificationType.PRESET_LOCALLY_DELETED,
        )
        .with_for_update()
    )
    if notification is None:
        raise_error(404, ERR_NOTIFICATION_NOT_FOUND)

    rows_query = select(DeletedPresetDecisionItem).where(
        DeletedPresetDecisionItem.notification_id == notification_id,
        DeletedPresetDecisionItem.resolved_at.is_(None),
    )
    if not action.apply_to_all:
        rows_query = rows_query.where(
            DeletedPresetDecisionItem.preset_id.in_(action.preset_ids or [])
        )
    rows = list((await db.scalars(rows_query.order_by(DeletedPresetDecisionItem.id))).all())
    selected_ids = {row.preset_id for row in rows}
    if not action.apply_to_all and selected_ids != set(action.preset_ids or []):
        raise_error(400, ERR_PRESET_IDS_REQUIRED)

    saved_to_remove = {
        row.preset_id
        for row in rows
        if action.action == "delete" and row.is_saved and not row.is_created
    }
    if saved_to_remove:
        await db.execute(
            delete(UserSavedPreset).where(
                UserSavedPreset.user_id == current_user.id,
                UserSavedPreset.preset_id.in_(saved_to_remove),
            )
        )
    resolved_at = datetime.now(timezone.utc)
    for row in rows:
        row.resolved_at = resolved_at

    if action.save_rule and locked_user is not None:
        locked_user.deleted_preset_rule = {
            "restore": "always_restore",
            "delete": "always_delete",
            "skip": "always_ask",
        }[action.action]

    await db.flush()
    summary = await _deleted_preset_summary(db, notification_id)
    notification.extra_data = summary
    if summary["remaining_count"] == 0:
        notification.read = True
        notification.read_at = datetime.now(timezone.utc)
    await db.commit()

    return DeletedPresetActionResponse(
        message="Action processed",
        action=action.action,
        processed_count=len(saved_to_remove) if action.action == "delete" else len(rows),
        total_count=len(rows),
    )


@router.post("/deleted-presets/auto-process", status_code=status.HTTP_200_OK)
async def auto_process_deleted_presets(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Resolve saved-preset decisions in old queues without loading a UI page."""
    from datetime import timedelta

    await db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    notifications = list(
        (
            await db.scalars(
                select(Notification)
                .where(
                    Notification.user_id == current_user.id,
                    Notification.type == NotificationType.PRESET_LOCALLY_DELETED,
                    Notification.read.is_(False),
                )
                .with_for_update()
            )
        ).all()
    )
    processed_count = 0
    notifications_processed = 0
    for notification in notifications:
        rows = list(
            (
                await db.scalars(
                    select(DeletedPresetDecisionItem).where(
                        DeletedPresetDecisionItem.notification_id == notification.id,
                        DeletedPresetDecisionItem.resolved_at.is_(None),
                        DeletedPresetDecisionItem.reported_at < cutoff,
                    )
                )
            ).all()
        )
        if not rows:
            continue
        saved_ids = {row.preset_id for row in rows if row.is_saved and not row.is_created}
        if saved_ids:
            result = await db.execute(
                delete(UserSavedPreset).where(
                    UserSavedPreset.user_id == current_user.id,
                    UserSavedPreset.preset_id.in_(saved_ids),
                )
            )
            processed_count += result.rowcount or 0
        resolved_at = datetime.now(timezone.utc)
        for row in rows:
            row.resolved_at = resolved_at
        await db.flush()
        summary = await _deleted_preset_summary(db, notification.id)
        notification.extra_data = summary
        if summary["remaining_count"] == 0:
            notification.read = True
            notification.read_at = datetime.now(timezone.utc)
        notifications_processed += 1

    await db.commit()
    return {
        "message": "Auto-processed deleted presets",
        "processed_count": processed_count,
        "notifications_processed": notifications_processed,
    }


# ══════════════════════════════════════════════════════════════
# SyncPlan & Validation endpoints (Phase 1 Refactoring)
# ══════════════════════════════════════════════════════════════

from app.schemas.preset_validation import (
    ParentPresetValidationRequest,
    ParentPresetValidationResponse,
    PresetBatchValidationRequest,
    PresetBatchValidationResponse,
)
from app.schemas.sync_plan import (
    DeletedPresetsRequest as SyncDeletedPresetsRequest,
)
from app.schemas.sync_plan import (
    DeletedPresetsResponse as SyncDeletedPresetsResponse,
)
from app.schemas.sync_plan import (
    SyncCompleteRequest,
    SyncCompleteResponse,
    SyncHistoryResponse,
    SyncPlanRequest,
    SyncPlanResponse,
    SyncReportChunkRequest,
    SyncReportChunkResponse,
    SyncStatusResponse,
)
from app.services.orcaslicer_validator import (
    validate_parent_preset,
    validate_preset_batch,
)
from app.services.sync_orchestrator import SyncOrchestrator, SyncReportConflictError
from app.services.workshop_scope import visible_spool_clause


@router.post("/sync-plan", response_model=SyncPlanResponse)
async def create_sync_plan(
    request: SyncPlanRequest,
    current_user: Annotated[User, Depends(require_sync_report)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Генерирует план синхронизации для устройства."""
    orchestrator = SyncOrchestrator(db)
    plan = await orchestrator.create_sync_plan(
        user_id=current_user.id,
        device_fingerprint=request.device_fingerprint,
        preset_type=request.preset_type,
        force_full_sync=request.force_full_sync,
        orcaslicer_version=request.orcaslicer_version,
        include_changes=request.include_changes,
        chunked_report=request.chunked_report,
    )
    await db.commit()
    return SyncPlanResponse(**plan)


@router.post("/sync-complete", response_model=SyncCompleteResponse)
async def complete_sync(
    request: SyncCompleteRequest,
    current_user: Annotated[User, Depends(require_sync_report)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Идемпотентно принять фактический результат конкретного устройства."""
    orchestrator = SyncOrchestrator(db)
    try:
        device, duplicate = await orchestrator.complete_sync(
            user_id=current_user.id,
            device_fingerprint=request.device_fingerprint,
            sync_version=request.sync_version,
            results=[item.model_dump() for item in request.results],
        )
    except SyncReportConflictError:
        raise_error(status.HTTP_409_CONFLICT, ERR_SYNC_ITEM_FAILED)
    await db.commit()
    return SyncCompleteResponse(
        sync_version=device.sync_version,
        last_sync_at=device.last_sync_at.isoformat(),
        duplicate=duplicate,
    )


@router.post("/sync-complete/chunk", response_model=SyncReportChunkResponse)
async def complete_sync_chunk(
    request: SyncReportChunkRequest,
    current_user: Annotated[User, Depends(require_sync_report)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Durably accept one chunk and publish only when the report is complete."""
    orchestrator = SyncOrchestrator(db)
    try:
        receipt = await orchestrator.accept_sync_report_chunk(
            user_id=current_user.id,
            device_fingerprint=request.device_fingerprint,
            sync_version=request.sync_version,
            report_id=str(request.report_id),
            chunk_index=request.chunk_index,
            chunk_count=request.chunk_count,
            results=[item.model_dump() for item in request.results],
        )
    except SyncReportConflictError:
        raise_error(status.HTTP_409_CONFLICT, ERR_SYNC_ITEM_FAILED)
    await db.commit()
    return SyncReportChunkResponse(**receipt)


@router.get("/sync-status", response_model=SyncStatusResponse)
async def get_sync_status(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    device_fingerprint: Annotated[
        str | None, Query(min_length=1, max_length=255)
    ] = None,
    device_limit: Annotated[int, Query(ge=1, le=100)] = 50,
    device_cursor: Annotated[int | None, Query(ge=1)] = None,
    preset_limit: Annotated[int, Query(ge=1, le=100)] = 100,
    preset_cursor: Annotated[int | None, Query(ge=1)] = None,
):
    """Получить статус последней синхронизации устройства."""
    orchestrator = SyncOrchestrator(db)
    try:
        sync_status = await orchestrator.get_sync_status(
            user_id=current_user.id,
            device_fingerprint=device_fingerprint,
            device_limit=device_limit,
            device_cursor=device_cursor,
            preset_limit=preset_limit,
            preset_cursor=preset_cursor,
        )
    except LookupError:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_DEVICE_NOT_FOUND)
    return SyncStatusResponse(**sync_status)


@router.get("/sync-history", response_model=SyncHistoryResponse)
async def get_sync_history(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    device_fingerprint: Annotated[
        str | None, Query(min_length=1, max_length=255)
    ] = None,
    preset_type: Annotated[
        str | None, Query(pattern="^(filament|printer|print)$")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    cursor: Annotated[int | None, Query(ge=1)] = None,
):
    """Return a bounded cursor page of raw device sync outcomes."""
    orchestrator = SyncOrchestrator(db)
    history = await orchestrator.get_sync_history(
        user_id=current_user.id,
        device_fingerprint=device_fingerprint,
        preset_type=preset_type,
        limit=limit,
        cursor=cursor,
    )
    return SyncHistoryResponse(**history)


@router.post("/orcaslicer/validate-parent", response_model=ParentPresetValidationResponse)
async def validate_parent(
    request: ParentPresetValidationRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Валидация родительского пресета OrcaSlicer."""
    result = await validate_parent_preset(
        inherits=request.inherits,
        orcaslicer_version=request.orcaslicer_version,
        db=db,
    )
    return ParentPresetValidationResponse(**result.to_dict())


@router.post("/orcaslicer/validate-batch", response_model=PresetBatchValidationResponse)
async def validate_batch(
    request: PresetBatchValidationRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Валидация нескольких пресетов за один запрос."""
    presets_data = [p.model_dump() for p in request.presets]
    results = await validate_preset_batch(presets_data, db)

    result_items = [r.to_dict() for r in results]
    valid_count = sum(1 for r in results if r.is_valid)

    return PresetBatchValidationResponse(
        results=result_items,
        total=len(results),
        valid_count=valid_count,
        error_count=len(results) - valid_count,
    )


@router.post("/orcaslicer/deleted-presets", response_model=SyncDeletedPresetsResponse)
async def get_deleted_presets(
    request: SyncDeletedPresetsRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Получить список пресетов удалённых на сервере."""
    orchestrator = SyncOrchestrator(db)
    deleted = await orchestrator.get_deleted_presets(
        user_id=current_user.id,
        device_fingerprint=request.device_fingerprint,
        preset_type=request.preset_type,
    )
    return SyncDeletedPresetsResponse(deleted=deleted)


@router.get("/orcaslicer/spool-preset-mapping")
async def spool_preset_mapping(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    spool_ids: str = Query(..., description="Comma-separated spool IDs"),
):
    """Resolve spool IDs to OrcaSlicer preset setting_ids.

    Used by MoonrakerPrinterAgent to map HH gate spool assignments
    to the correct installed filament preset during AMS sync.
    """
    id_list = [int(x) for x in spool_ids.split(",") if x.strip().isdigit()]
    if not id_list:
        return {"mapping": {}}

    spool_result = await db.execute(
        select(UserSpool.id, UserSpool.filament_id)
        .where(UserSpool.id.in_(id_list), await visible_spool_clause(db, current_user.id))
    )
    spool_to_filament: dict[int, int] = {}
    filament_ids: set[int] = set()
    for spool_id, filament_id in spool_result.all():
        if filament_id is not None:
            spool_to_filament[spool_id] = filament_id
            filament_ids.add(filament_id)

    filament_to_preset: dict[int, int] = {}
    if filament_ids:
        preset_result = await db.execute(
            select(Preset.id, Preset.filament_id)
            .where(
                Preset.filament_id.in_(filament_ids),
                Preset.active == True,
                Preset.moderation_status.in_(PUBLIC_PRESET_STATUSES),
            )
            .order_by(Preset.is_official.desc(), Preset.usage_count.desc())
        )
        for preset_id, filament_id in preset_result.all():
            if filament_id not in filament_to_preset:
                filament_to_preset[filament_id] = preset_id

    mapping: dict[str, dict | None] = {}
    for sid in id_list:
        fil_id = spool_to_filament.get(sid)
        preset_id = filament_to_preset.get(fil_id) if fil_id else None
        if preset_id is not None:
            mapping[str(sid)] = {
                "setting_id": f"FHUB{preset_id:06d}",
                "preset_id": preset_id,
            }
        else:
            mapping[str(sid)] = None

    return {"mapping": mapping}


# ---------------------------------------------------------------------------
# Batch export (OrcaSlicer sync performance: N downloads → 1)
# ---------------------------------------------------------------------------


@router.post(
    "/presets/batch-export",
    response_model=BatchExportResponse,
    status_code=status.HTTP_200_OK,
)
async def batch_export_presets(
    request: BatchExportRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BatchExportResponse:
    """
    Batch-export multiple presets as OrcaSlicer JSON + .info in one request.

    Replaces N individual ``download_profile`` + ``download_profile_info``
    calls with a single POST, eliminating per-preset HTTP overhead during
    OrcaSlicer sync.
    """
    from app.services.orcaslicer_exporter import (
        preset_to_orcaslicer_info,
        preset_to_orcaslicer_json,
    )

    # Load all requested presets in one query (with filament + brand eager-loaded)
    result = await db.execute(
        select(Preset)
        .options(selectinload(Preset.filament).selectinload(Filament.brand))
        .where(Preset.id.in_(request.preset_ids))
    )
    presets_by_id: dict[int, Preset] = {p.id: p for p in result.scalars().all()}

    from app.services.spool_service import latest_price_per_kg_by_filament

    own_prices = await latest_price_per_kg_by_filament(
        db,
        current_user.id,
        [p.filament_id for p in presets_by_id.values() if p.filament_id is not None],
    )

    from app.services.workshop_scope import shared_printer_preset_ids

    # Presets in the slots of printers shared with the person's workshop
    # come with the printer, private or not.
    shared_preset_ids = await shared_printer_preset_ids(db, current_user.id)

    items: list[BatchExportItem] = []

    for preset_id in request.preset_ids:
        preset = presets_by_id.get(preset_id)

        # --- Not found ---
        if preset is None:
            items.append(BatchExportItem(
                preset_id=preset_id,
                status="error",
                error="Preset not found",
            ))
            continue

        # Batch export is a managed-profile path: a private draft never returns
        # to Orca, and another user's non-public moderation state stays hidden.
        is_owner_or_admin = (
            preset.user_id == current_user.id
            or current_user.role == UserRole.ADMIN
            or preset.id in shared_preset_ids
        )
        if not preset.active or (
            not is_owner_or_admin
            and preset.moderation_status not in PUBLIC_PRESET_STATUSES
            and not preset.is_official
        ):
            items.append(BatchExportItem(
                preset_id=preset_id,
                status="error",
                error="Access denied",
            ))
            continue

        # --- Filament must be linked ---
        if not preset.filament:
            items.append(BatchExportItem(
                preset_id=preset_id,
                status="error",
                error="Filament not linked",
            ))
            continue

        # --- Generate OrcaSlicer JSON + .info ---
        try:
            settings_override = None
            if not is_owner_or_admin:
                from app.services.preset_publication import public_orca_settings

                settings_override = public_orca_settings(preset.orcaslicer_settings)
            config = await preset_to_orcaslicer_json(
                preset,
                preset.filament,
                settings_override=settings_override,
                filament_cost_per_kg=own_prices.get(preset.filament_id),
            )
            info = preset_to_orcaslicer_info(preset)
            items.append(BatchExportItem(
                preset_id=preset_id,
                config=config,
                info=info,
                status="ok",
            ))
        except Exception as exc:
            logger.warning(
                "Batch export: failed to export preset %d: %s",
                preset_id,
                exc,
                exc_info=True,
            )
            items.append(BatchExportItem(
                preset_id=preset_id,
                status="error",
                error="Export failed",
            ))

    return BatchExportResponse(profiles=items)
