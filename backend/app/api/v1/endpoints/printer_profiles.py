"""Printer profile endpoints."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import (
    get_current_active_user,
    get_current_active_user_optional,
)
from app.core.errors import (
    ERR_AUTH_REQUIRED,
    ERR_CANNOT_ASSIGN_OTHER_OWNER,
    ERR_EXPORT_PRINTER_PROFILE_ERROR,
    ERR_EXTERNAL_ID_EXISTS,
    ERR_NO_PERMISSION,
    ERR_ONLY_ADMIN_OFFICIAL,
    ERR_ONLY_ADMIN_REASSIGN,
    ERR_PRINTER_PROFILE_NOT_FOUND,
    ERR_SLUG_EXISTS,
    raise_error,
)
from app.core.utils import like_pattern
from app.db.session import get_db
from app.models.physical_printer_profile import UserPrinterProfileLink
from app.models.printer_profile import PrinterProfile
from app.models.user import User, UserRole
from app.schemas.printer_profile import (
    PrinterProfileCreate,
    PrinterProfileListResponse,
    PrinterProfileResponse,
    PrinterProfileUpdate,
)
from app.services.download_filename import attachment_content_disposition, safe_download_stem
from app.services.orca_import_guard import profile_external_id_taken
from app.services.orca_settings_security import sanitize_orca_settings_for_storage
from app.services.orcaslicer_machine_exporter import export_printer_profile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/printer-profiles", tags=["printer-profiles"])


def _can_read_profile(profile: PrinterProfile, current_user: User | None) -> bool:
    if profile.is_official and profile.active:
        return True
    if current_user is None:
        return False
    return (
        current_user.role == UserRole.ADMIN
        or profile.owner_user_id == current_user.id
    )


@router.get("/", response_model=PrinterProfileListResponse)
async def list_printer_profiles(
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    active_only: bool = Query(True),
    is_official: bool | None = Query(None),
    printer_id: int | None = Query(None, ge=1),
    owner_user_id: int | None = Query(None, ge=1),
    search: str | None = Query(None, min_length=1),
) -> PrinterProfileListResponse:
    """List printer profiles with optional filtering."""

    query = select(PrinterProfile).options(selectinload(PrinterProfile.printer))

    if active_only:
        query = query.where(PrinterProfile.active.is_(True))
    if is_official is not None:
        query = query.where(PrinterProfile.is_official.is_(is_official))
    if printer_id is not None:
        query = query.where(PrinterProfile.printer_id == printer_id)
    if current_user is None:
        if owner_user_id is not None:
            raise_error(status.HTTP_401_UNAUTHORIZED, ERR_AUTH_REQUIRED)
        query = query.where(
            PrinterProfile.is_official.is_(True),
            PrinterProfile.active.is_(True),
        )
    elif current_user.role == UserRole.ADMIN:
        if owner_user_id is not None:
            query = query.where(PrinterProfile.owner_user_id == owner_user_id)
    else:
        if owner_user_id is not None and owner_user_id != current_user.id:
            raise_error(status.HTTP_403_FORBIDDEN, ERR_NO_PERMISSION)
        if owner_user_id == current_user.id:
            query = query.where(PrinterProfile.owner_user_id == current_user.id)
        else:
            query = query.where(
                or_(
                    PrinterProfile.owner_user_id == current_user.id,
                    (
                        PrinterProfile.is_official.is_(True)
                        & PrinterProfile.active.is_(True)
                    ),
                )
            )
    if search:
        like = like_pattern(search)
        query = query.where(
            or_(
                PrinterProfile.name.ilike(like),
                PrinterProfile.slug.ilike(like),
                PrinterProfile.description.ilike(like),
            )
        )

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    offset = (page - 1) * size
    query = query.order_by(PrinterProfile.created_at.desc()).offset(offset).limit(size)

    result = await db.execute(query.options(selectinload(PrinterProfile.printer)))
    profiles = result.scalars().all()

    pages = (total + size - 1) // size if total else 0

    return PrinterProfileListResponse(
        items=[PrinterProfileResponse.model_validate(profile) for profile in profiles],
        total=total,
        page=page,
        size=size,
        pages=pages,
    )


@router.get("/{profile_id}", response_model=PrinterProfileResponse)
async def get_printer_profile(
    profile_id: int,
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PrinterProfileResponse:
    """Get printer profile by ID."""

    result = await db.execute(
        select(PrinterProfile).options(selectinload(PrinterProfile.printer)).where(PrinterProfile.id == profile_id)
    )
    profile = result.scalar_one_or_none()

    linked_to_user_printer = False
    if profile is not None and current_user is not None:
        linked_to_user_printer = (
            await db.scalar(
                select(UserPrinterProfileLink.id)
                .where(
                    UserPrinterProfileLink.user_id == current_user.id,
                    UserPrinterProfileLink.printer_profile_id == profile.id,
                )
                .limit(1)
            )
        ) is not None

    if profile is None or (
        not _can_read_profile(profile, current_user) and not linked_to_user_printer
    ):
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRINTER_PROFILE_NOT_FOUND)

    return PrinterProfileResponse.model_validate(profile)


@router.post("/", response_model=PrinterProfileResponse, status_code=status.HTTP_201_CREATED)
async def create_printer_profile(
    data: PrinterProfileCreate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PrinterProfileResponse:
    """Create a printer profile."""

    owner_user_id = data.owner_user_id or current_user.id

    if data.is_official and current_user.role != UserRole.ADMIN:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ONLY_ADMIN_OFFICIAL)

    if current_user.role != UserRole.ADMIN and owner_user_id != current_user.id:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_CANNOT_ASSIGN_OTHER_OWNER)

    existing_slug = await db.execute(select(PrinterProfile).where(PrinterProfile.slug == data.slug))
    if existing_slug.scalar_one_or_none():
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_SLUG_EXISTS)

    if await profile_external_id_taken(
        db,
        PrinterProfile,
        owner_user_id=owner_user_id,
        external_id=data.external_id,
    ):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EXTERNAL_ID_EXISTS)

    from app.services.preset_moderation import validate_text_field

    is_valid, error_msg = await validate_text_field(data.name, db, "printer_profile_name")
    if not is_valid:
        raise HTTPException(status_code=400, detail=error_msg)  # bad words validation

    if data.description:
        is_valid, error_msg = await validate_text_field(data.description, db, "printer_profile_description")
        if not is_valid:
            raise HTTPException(status_code=400, detail=error_msg)  # bad words validation

    profile = PrinterProfile(
        name=data.name,
        slug=data.slug,
        description=data.description,
        printer_id=data.printer_id,
        owner_user_id=owner_user_id,
        is_official=data.is_official if current_user.role == UserRole.ADMIN else False,
        active=data.active,
        source=data.source,
        vendor=data.vendor,
        external_id=data.external_id,
        setting_id=data.setting_id,
        nozzle_diameters=data.nozzle_diameters,
        printable_area=data.printable_area,
        printable_height_mm=data.printable_height_mm,
        default_print_profile_slug=data.default_print_profile_slug,
        orcaslicer_settings=sanitize_orca_settings_for_storage(
            data.orcaslicer_settings,
            "machine",
        ),
        extra_metadata=data.extra_metadata,
        start_gcode=data.start_gcode,
        end_gcode=data.end_gcode,
        notes=data.notes,
    )

    db.add(profile)
    await db.commit()
    await db.refresh(profile)
    # The response reads the catalog model through the relationship.
    await db.refresh(profile, attribute_names=["printer"])

    return PrinterProfileResponse.model_validate(profile)


@router.patch("/{profile_id}", response_model=PrinterProfileResponse)
async def update_printer_profile(
    profile_id: int,
    data: PrinterProfileUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PrinterProfileResponse:
    """Update a printer profile."""

    result = await db.execute(select(PrinterProfile).where(PrinterProfile.id == profile_id))
    profile = result.scalar_one_or_none()

    if profile is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRINTER_PROFILE_NOT_FOUND)

    is_owner = profile.owner_user_id == current_user.id if profile.owner_user_id else False

    if current_user.role != UserRole.ADMIN and not is_owner:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_NO_PERMISSION)

    update_data = data.model_dump(exclude_unset=True)

    if "slug" in update_data:
        slug_result = await db.execute(select(PrinterProfile).where(PrinterProfile.slug == update_data["slug"], PrinterProfile.id != profile_id))
        if slug_result.scalar_one_or_none():
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_SLUG_EXISTS)

    if "external_id" in update_data or "owner_user_id" in update_data:
        if await profile_external_id_taken(
            db,
            PrinterProfile,
            owner_user_id=update_data.get("owner_user_id", profile.owner_user_id),
            external_id=update_data.get("external_id", profile.external_id),
            exclude_id=profile_id,
        ):
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_EXTERNAL_ID_EXISTS)

    if "is_official" in update_data and update_data["is_official"] and current_user.role != UserRole.ADMIN:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ONLY_ADMIN_OFFICIAL)

    from app.services.preset_moderation import validate_text_field

    if "name" in update_data:
        is_valid, error_msg = await validate_text_field(update_data["name"], db, "printer_profile_name")
        if not is_valid:
            raise HTTPException(status_code=400, detail=error_msg)  # bad words validation

    if "description" in update_data and update_data["description"]:
        is_valid, error_msg = await validate_text_field(update_data["description"], db, "printer_profile_description")
        if not is_valid:
            raise HTTPException(status_code=400, detail=error_msg)  # bad words validation

    if "owner_user_id" in update_data and current_user.role != UserRole.ADMIN:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ONLY_ADMIN_REASSIGN)

    if "orcaslicer_settings" in update_data:
        update_data["orcaslicer_settings"] = sanitize_orca_settings_for_storage(
            update_data["orcaslicer_settings"],
            "machine",
        )

    for field, value in update_data.items():
        setattr(profile, field, value)

    await db.commit()
    await db.refresh(profile)
    await db.refresh(profile, attribute_names=["printer"])

    return PrinterProfileResponse.model_validate(profile)


@router.delete("/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_printer_profile(
    profile_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Delete a printer profile."""

    result = await db.execute(select(PrinterProfile).where(PrinterProfile.id == profile_id))
    profile = result.scalar_one_or_none()

    if profile is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRINTER_PROFILE_NOT_FOUND)

    is_owner = profile.owner_user_id == current_user.id if profile.owner_user_id else False

    if current_user.role != UserRole.ADMIN and not is_owner:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_NO_PERMISSION)

    await db.delete(profile)
    await db.commit()


@router.get("/{profile_id}/export/orcaslicer.json")
async def export_printer_profile_json(
    profile_id: int,
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """
    Экспортировать профиль принтера в формате OrcaSlicer (.json).

    Returns:
        JSONResponse: JSON файл профиля принтера OrcaSlicer
    """
    # Получаем printer profile с printer
    result = await db.execute(
        select(PrinterProfile)
        .options(selectinload(PrinterProfile.printer))
        .where(PrinterProfile.id == profile_id)
    )
    profile = result.scalar_one_or_none()

    if not profile or not _can_read_profile(profile, current_user):
        raise_error(404, ERR_PRINTER_PROFILE_NOT_FOUND)

    # Экспортируем в JSON
    try:
        profile_json = await export_printer_profile(profile, db)
    except Exception as e:
        logger.error(f"Error exporting printer profile {profile_id}: {str(e)}", exc_info=True)
        raise_error(500, ERR_EXPORT_PRINTER_PROFILE_ERROR)

    filename = safe_download_stem(profile.name, f"printer-profile-{profile.id}") + ".json"

    # Возвращаем JSON файл
    return Response(
        content=profile_json,
        media_type="application/json",
        headers={
            "Content-Disposition": attachment_content_disposition(filename),
        },
    )
