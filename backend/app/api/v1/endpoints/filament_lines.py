"""Filament line endpoints (группировка вариантов-цвета бренда)."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.core.errors import (
    ERR_BRAND_NOT_FOUND,
    ERR_FILAMENT_LINE_NOT_FOUND,
    ERR_NO_PERMISSION_EDIT_FILAMENT,
    raise_error,
)
from app.db.session import get_db
from app.models.brand import Brand
from app.models.filament import Filament, FilamentAvailability
from app.models.filament_country_cell import FilamentCountryCell
from app.models.filament_line import FilamentLine
from app.models.user import User
from app.schemas.filament import (
    FilamentImportResult,
    FilamentImportRowResult,
    FilamentLineCreate,
    FilamentLineResponse,
    FilamentLineUpdate,
    FilamentPaletteCreate,
)
from app.services.catalog_color_groups import classify_color_group
from app.services.catalog_url_service import choose_filament_slug
from app.services.country_market import filament_cell_has_public_data
from app.services.territorial_access import (
    can_create_for_brand,
    can_edit_filament_common,
    can_manage_filament_country,
)
from app.services.text_moderation import PublicTextGuard

router = APIRouter(prefix="/filament-lines", tags=["filament-lines"])


async def _to_response(db: AsyncSession, line: FilamentLine) -> FilamentLineResponse:
    count = await db.scalar(
        select(func.count()).select_from(Filament).where(Filament.line_id == line.id)
    )
    return FilamentLineResponse(
        id=line.id,
        brand_id=line.brand_id,
        name=line.name,
        filaments_count=count or 0,
        created_at=line.created_at,
    )


@router.get("", response_model=list[FilamentLineResponse])
async def list_filament_lines(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    brand_id: int = Query(..., gt=0),
) -> list[FilamentLineResponse]:
    """Линейки бренда (публично, для группировки в каталоге)."""
    result = await db.execute(
        select(FilamentLine).where(FilamentLine.brand_id == brand_id).order_by(FilamentLine.name)
    )
    lines = result.scalars().all()
    return [await _to_response(db, line) for line in lines]


@router.post("", response_model=FilamentLineResponse, status_code=201)
async def create_filament_line(
    data: FilamentLineCreate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
    brand_id: int = Query(..., gt=0),
) -> FilamentLineResponse:
    """Создать линейку бренда."""
    brand = await db.scalar(select(Brand).where(Brand.id == brand_id))
    if brand is None:
        raise_error(404, ERR_BRAND_NOT_FOUND)
    if not await can_create_for_brand(db, current_user, brand_id):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    line = FilamentLine(brand_id=brand_id, name=data.name.strip())
    db.add(line)
    await db.commit()
    await db.refresh(line)
    return await _to_response(db, line)


@router.patch("/{line_id}", response_model=FilamentLineResponse)
async def update_filament_line(
    line_id: int,
    data: FilamentLineUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> FilamentLineResponse:
    """Переименовать линейку."""
    line = await db.scalar(select(FilamentLine).where(FilamentLine.id == line_id))
    if line is None:
        raise_error(404, ERR_FILAMENT_LINE_NOT_FOUND)
    if not await can_edit_filament_common(db, current_user, line.brand_id):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    line.name = data.name.strip()
    await db.commit()
    await db.refresh(line)
    return await _to_response(db, line)


@router.post("/{line_id}/variants", response_model=FilamentImportResult)
async def create_line_variants(
    line_id: int,
    data: FilamentPaletteCreate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> FilamentImportResult:
    """Создать набор цветов-вариантов в линейке: общие параметры + список цветов.

    Каждый цвет становится отдельным материалом (со своим QR у верифиц. бренда),
    но в одной линейке. Имя по умолчанию — «⟨Линейка⟩ ⟨Цвет⟩», можно переопределить.
    """
    from app.api.v1.endpoints.filaments import (
        _validate_handling_guidance,
        _validate_material_features,
    )

    line = await db.scalar(select(FilamentLine).where(FilamentLine.id == line_id))
    if line is None:
        raise_error(404, ERR_FILAMENT_LINE_NOT_FOUND)
    brand = await db.scalar(select(Brand).where(Brand.id == line.brand_id))
    if brand is None:
        raise_error(404, ERR_BRAND_NOT_FOUND)
    if not await can_create_for_brand(db, current_user, line.brand_id):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)
    if data.country_cell is not None:
        if not await can_manage_filament_country(
            db, current_user, line.brand_id, data.country_cell.country
        ):
            raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)
    elif not await can_edit_filament_common(db, current_user, line.brand_id):
        # A territorial bulk operation must say which market receives the
        # local values. Otherwise it would silently write the global layer.
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    # Custom material features are available only to a verified brand.
    await _validate_material_features(
        data.visual_settings,
        data.additives,
        data.property_claims,
        brand,
        current_user,
        db,
    )
    await _validate_handling_guidance(
        data.bed_adhesives,
        data.post_processing_chemicals,
        db,
    )

    material_type = data.material_type.strip()
    availability = FilamentAvailability(data.availability)

    result = FilamentImportResult()
    for index, variant in enumerate(data.variants, start=1):
        color_name = variant.color_name.strip()
        if not color_name:
            result.errors += 1
            result.rows.append(
                FilamentImportRowResult(
                    row=index,
                    status="error",
                    message="ERR_VALIDATION_REQUIRED",
                )
            )
            continue

        name = (variant.name or f"{line.name} {color_name}").strip()
        row_guard = PublicTextGuard(db, current_user)
        try:
            await row_guard.check(name, "filament_name")
        except HTTPException:
            result.errors += 1
            result.rows.append(
                FilamentImportRowResult(
                    row=index,
                    status="error",
                    name=name,
                    message="ERR_VALIDATION_TEXT",
                )
            )
            continue

        color_hex = variant.color_hex.strip().upper() if variant.color_hex else None

        duplicate = await db.scalar(
            select(Filament.id).where(
                Filament.brand_id == line.brand_id,
                Filament.active.is_(True),
                func.lower(func.trim(Filament.name)) == name.lower(),
                func.lower(func.trim(Filament.material_type)) == material_type.lower(),
                func.coalesce(func.lower(func.trim(Filament.color_name)), "") == color_name.lower(),
            )
        )
        if duplicate is not None:
            result.skipped += 1
            result.rows.append(
                FilamentImportRowResult(
                    row=index,
                    status="skipped",
                    name=name,
                    filament_id=duplicate,
                    message="ERR_FILAMENT_ALREADY_EXISTS",
                )
            )
            continue

        # visual_settings — общие, но первый цвет = цвет варианта.
        visual = None
        if data.visual_settings is not None:
            visual = data.visual_settings.model_dump()
            if color_hex:
                visual["colors"] = [color_hex]

        slug = await choose_filament_slug(
            db=db,
            brand_id=line.brand_id,
            name=name,
            color_name=color_name,
            ral_code=variant.ral_code,
        )
        if slug is None:
            result.errors += 1
            result.rows.append(
                FilamentImportRowResult(
                    row=index,
                    status="error",
                    name=name,
                    message="ERR_FILAMENT_ALREADY_EXISTS",
                )
            )
            continue
        filament = Filament(
            brand_id=line.brand_id,
            contributed_by_organization_id=current_user.active_organization_id,
            line_id=line_id,
            name=name,
            material_type=material_type,
            color_name=color_name,
            color_hex=color_hex if color_hex and color_hex.startswith("#") else None,
            color_group=classify_color_group(
                color_hex if color_hex and color_hex.startswith("#") else None,
                visual,
            ),
            color_group_source="auto",
            ral_code=variant.ral_code,
            visual_settings=visual,
            additives=[item.model_dump() for item in data.additives],
            property_claims=[item.model_dump() for item in data.property_claims],
            diameter=data.diameter,
            density=data.density,
            drying_required=data.drying_required,
            drying_temperature_c=data.drying_temperature_c,
            drying_duration_hours=data.drying_duration_hours,
            enclosure_requirement=data.enclosure_requirement,
            chamber_temperature_c=data.chamber_temperature_c,
            bed_adhesives=data.bed_adhesives,
            post_processing_chemicals=[
                item.model_dump() for item in data.post_processing_chemicals
            ],
            price_per_kg=None if data.country_cell is not None else data.price_per_kg,
            spool_weight=data.spool_weight,
            empty_spool_weight_g=data.empty_spool_weight_g,
            recommended_nozzle_temp_min=data.recommended_nozzle_temp_min,
            recommended_nozzle_temp_max=data.recommended_nozzle_temp_max,
            recommended_bed_temp_min=data.recommended_bed_temp_min,
            recommended_bed_temp_max=data.recommended_bed_temp_max,
            required_nozzle_hrc=data.required_nozzle_hrc,
            description=data.description,
            availability=availability,
            price_display_unit=data.price_display_unit,
            slug=slug,
            active=True,
        )
        db.add(filament)
        await db.flush()
        await row_guard.flag("filament", filament.id)

        if data.country_cell is not None:
            market_payload = data.country_cell.model_dump()
            # Each palette entry is the local colour name for its own product.
            market_payload["market_color_name"] = color_name
            cell = FilamentCountryCell(filament_id=filament.id, **market_payload)
            cell.published = filament_cell_has_public_data(cell)
            if cell.price is not None:
                cell.price_updated_at = datetime.now(timezone.utc)
                cell.price_updated_by_id = current_user.id
            db.add(cell)

        if brand.verified:
            from app.services.qr_service import ensure_filament_qr_code

            await ensure_filament_qr_code(filament, db)

        result.created += 1
        result.rows.append(
            FilamentImportRowResult(
                row=index,
                status="created",
                name=name,
                filament_id=filament.id,
            )
        )

    await db.commit()
    return result


@router.delete("/{line_id}", status_code=204)
async def delete_filament_line(
    line_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> None:
    """Удалить линейку (филаменты остаются, line_id у них становится NULL)."""
    line = await db.scalar(select(FilamentLine).where(FilamentLine.id == line_id))
    if line is None:
        raise_error(404, ERR_FILAMENT_LINE_NOT_FOUND)
    if not await can_edit_filament_common(db, current_user, line.brand_id):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    await db.delete(line)
    await db.commit()
