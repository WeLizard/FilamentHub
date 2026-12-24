"""Admin queue for reviewing shared filament correction requests."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_admin_user
from app.core.errors import ERR_FILAMENT_CORRECTION_NOT_FOUND, ERR_REQUEST_NOT_PENDING, raise_error
from app.db.session import get_db
from app.models.filament import Filament
from app.models.filament_correction_request import FilamentCorrectionRequest
from app.models.user import User
from app.schemas.filament_correction import (
    FilamentCorrectionRequestList,
    FilamentCorrectionRequestResponse,
    FilamentCorrectionResolve,
)
from app.services import agent_proposal_service
from app.services.catalog_color_groups import resolve_color_group

router = APIRouter(prefix="/admin/filament-corrections", tags=["admin", "filaments"])


@router.get("", response_model=FilamentCorrectionRequestList)
async def list_filament_corrections(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _admin: Annotated[User, Depends(get_current_admin_user)],
    status: Literal["pending", "applied", "rejected"] = Query("pending"),
    offset: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
) -> FilamentCorrectionRequestList:
    filters = (FilamentCorrectionRequest.status == status,)
    total = await db.scalar(
        select(func.count()).select_from(FilamentCorrectionRequest).where(*filters)
    )
    rows = await db.scalars(
        select(FilamentCorrectionRequest)
        .where(*filters)
        .order_by(FilamentCorrectionRequest.created_at.desc(), FilamentCorrectionRequest.id.desc())
        .offset(offset)
        .limit(size)
    )
    return FilamentCorrectionRequestList(
        items=list(rows), total=total or 0, offset=offset, size=size
    )


@router.get("/{request_id}", response_model=FilamentCorrectionRequestResponse)
async def get_filament_correction(
    request_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _admin: Annotated[User, Depends(get_current_admin_user)],
) -> FilamentCorrectionRequestResponse:
    """One request, for an agent's draft that points past the first page."""
    request = await db.get(FilamentCorrectionRequest, request_id)
    if request is None:
        raise_error(404, ERR_FILAMENT_CORRECTION_NOT_FOUND)
    return FilamentCorrectionRequestResponse.model_validate(request)


@router.post("/{request_id}/resolve", response_model=FilamentCorrectionRequestResponse)
async def resolve_filament_correction(
    request_id: int,
    data: FilamentCorrectionResolve,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    admin: Annotated[User, Depends(get_current_admin_user)],
) -> FilamentCorrectionRequestResponse:
    request = await db.scalar(
        select(FilamentCorrectionRequest)
        .where(FilamentCorrectionRequest.id == request_id)
        .with_for_update()
    )
    if request is None:
        raise_error(404, ERR_FILAMENT_CORRECTION_NOT_FOUND)
    if request.status != "pending":
        raise_error(409, ERR_REQUEST_NOT_PENDING)

    if data.action == "apply":
        if data.color_hex is None and data.transparency is None:
            from app.core.errors import ERR_FILAMENT_CORRECTION_CHANGE_REQUIRED

            raise_error(400, ERR_FILAMENT_CORRECTION_CHANGE_REQUIRED)
        if request.filament_id is None:
            raise_error(404, ERR_FILAMENT_CORRECTION_NOT_FOUND)
        filament = await db.scalar(
            select(Filament)
            .where(Filament.id == request.filament_id)
            .with_for_update()
        )
        if filament is None:
            raise_error(404, ERR_FILAMENT_CORRECTION_NOT_FOUND)

        if data.color_hex is not None and filament.color_hex != request.original_color_hex:
            from app.core.errors import ERR_FILAMENT_CORRECTION_STALE

            raise_error(409, ERR_FILAMENT_CORRECTION_STALE)
        current_transparency = bool((filament.visual_settings or {}).get("transparency", False))
        if (
            data.transparency is not None
            and request.original_transparency is not None
            and current_transparency != request.original_transparency
        ):
            from app.core.errors import ERR_FILAMENT_CORRECTION_STALE

            raise_error(409, ERR_FILAMENT_CORRECTION_STALE)

        if data.color_hex is not None:
            filament.color_hex = data.color_hex.upper()
        if data.transparency is not None:
            settings = dict(filament.visual_settings or {})
            settings["transparency"] = data.transparency
            filament.visual_settings = settings
        color_group, color_group_source = resolve_color_group(
            color_hex=filament.color_hex,
            visual_settings=filament.visual_settings,
            requested_group=filament.color_group,
            requested_source=filament.color_group_source,
        )
        filament.color_group = color_group
        filament.color_group_source = color_group_source

    request.status = "applied" if data.action == "apply" else "rejected"
    request.resolution_reason = data.reason.strip() if data.reason else None
    request.resolved_by_user_id = admin.id
    request.resolved_at = datetime.now(timezone.utc)
    await agent_proposal_service.accept_for_action(
        db,
        data.agent_proposal_id,
        kind="correction_resolution",
        target_ref=str(request.id),
        admin=admin,
    )
    await db.commit()
    await db.refresh(request)
    return FilamentCorrectionRequestResponse.model_validate(request)
