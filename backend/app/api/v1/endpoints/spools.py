"""Endpoints for user spool (filament inventory) management."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_active_user
from app.core.errors import (
    ERR_SPOOL_FEED_FILTER_INVALID,
    ERR_SPOOL_IMPORT_FILE_TOO_LARGE,
    ERR_SPOOL_IMPORT_INVALID_CSV,
    raise_error,
)
from app.db.session import get_db
from app.models.user import User
from app.models.user_spool import UserSpool, UserSpoolState
from app.schemas.spool import (
    SpoolBatchCreateRequest,
    SpoolBatchResponse,
    SpoolCreateRequest,
    SpoolFeedResponse,
    SpoolFromTagCreateRequest,
    SpoolImportColumnMapping,
    SpoolImportPreviewResponse,
    SpoolImportResponse,
    SpoolManagerImportResponse,
    SpoolManagerPreviewResponse,
    SpoolResponse,
    SpoolUpdateRequest,
    SpoolUsageEventResponse,
    SpoolUseRequest,
)
from app.schemas.spool_spending import SpoolSpendingResponse
from app.services.spool_batch_service import (
    create_spool_batch,
    create_spool_from_tag,
    effective_spool_batch_limit,
)
from app.services.spool_import_service import import_spool_file, preview_spool_import
from app.services.spool_service import (
    create_spool,
    delete_spool,
    get_spool,
    list_spool_feed,
    list_spools,
    update_spool,
    use_spool,
)
from app.services.spool_spending_service import spool_spending
from app.services.spool_usage_service import list_spool_usage, revert_spool_usage
from app.services.spoolmanager_import_service import (
    import_spoolmanager_csv,
    preview_spoolmanager_import,
)

from .spool_import_resolution import router as import_resolution_router

router = APIRouter(prefix="/spools", tags=["spools"])


async def _announce(db: AsyncSession, user_id: int, spool_id: int, event_type: str = "updated") -> None:
    # Printers linked through the Spoolman-compatible API follow spool changes
    # on a socket; an edit made on the site must reach them the same way.
    from .spool_compat import announce_spool_changes

    await announce_spool_changes(db, user_id=user_id, spool_ids=[spool_id], event_type=event_type)
router.include_router(import_resolution_router)
MAX_SPOOLMANAGER_CSV_BYTES = 2 * 1024 * 1024


async def _read_spoolmanager_csv(file: UploadFile) -> bytes:
    data = await file.read(MAX_SPOOLMANAGER_CSV_BYTES + 1)
    if len(data) > MAX_SPOOLMANAGER_CSV_BYTES:
        raise_error(413, ERR_SPOOL_IMPORT_FILE_TOO_LARGE)
    return data


def _parse_import_mapping(value: str | None) -> SpoolImportColumnMapping | None:
    if value is None or not value.strip():
        return None
    try:
        return SpoolImportColumnMapping.model_validate_json(value)
    except ValidationError:
        raise_error(400, ERR_SPOOL_IMPORT_INVALID_CSV)


@router.get("", response_model=list[SpoolResponse])
async def get_spools(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    filament_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[SpoolResponse]:
    """List the current user's spools, optionally for one exact catalog variant."""
    return await list_spools(db, current_user.id, filament_id=filament_id)


@router.get("/feed", response_model=SpoolFeedResponse)
async def get_spool_feed(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    state: Annotated[UserSpoolState | None, Query()] = None,
    state_group: Annotated[str | None, Query(pattern="^(available|archived)$")] = None,
    filament_id: Annotated[int | None, Query(ge=1)] = None,
    group_key: Annotated[str | None, Query(max_length=64)] = None,
    collection_id: Annotated[int | None, Query(ge=1)] = None,
    no_collection: bool = False,
) -> SpoolFeedResponse:
    if state is not None and state_group is not None:
        raise_error(422, ERR_SPOOL_FEED_FILTER_INVALID)
    return await list_spool_feed(
        db,
        current_user.id,
        limit=limit,
        cursor=cursor,
        state=state,
        state_group=state_group,
        filament_id=filament_id,
        group_key=group_key,
        collection_id=collection_id,
        no_collection=no_collection,
    )


@router.get("/batch-limit")
async def get_spool_batch_limit(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict[str, int]:
    return {"limit": await effective_spool_batch_limit(db, current_user.id)}


@router.get("/spending", response_model=SpoolSpendingResponse)
async def get_spool_spending(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    months: Annotated[int, Query(ge=1, le=24)] = 12,
) -> SpoolSpendingResponse:
    """What the current user bought, used and has on the shelf, per currency."""
    return await spool_spending(db, current_user.id, months)


@router.get("/{spool_id}", response_model=SpoolResponse)
async def get_owned_spool(
    spool_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolResponse:
    return await get_spool(db, current_user.id, spool_id)


@router.post("", response_model=SpoolResponse, status_code=status.HTTP_201_CREATED)
async def add_spool(
    payload: SpoolCreateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolResponse:
    """Add a new spool to the user's inventory."""
    created = await create_spool(db, current_user, payload)
    await _announce(db, current_user.id, created.id, "added")
    return created


@router.post("/from-tag", response_model=SpoolResponse, status_code=status.HTTP_201_CREATED)
async def add_spool_from_tag(
    payload: SpoolFromTagCreateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolResponse:
    """Save one spool with its physical tag, reusing an existing tagged spool."""
    return await create_spool_from_tag(db, current_user, payload)


@router.post("/batch", response_model=SpoolBatchResponse, status_code=status.HTTP_201_CREATED)
async def add_spool_batch(
    payload: SpoolBatchCreateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolBatchResponse:
    """Add several identical spools in one idempotent operation."""
    return await create_spool_batch(db, current_user, payload)


@router.post("/import/preview", response_model=SpoolImportPreviewResponse)
async def preview_import_file(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    mapping: Annotated[str | None, Form()] = None,
) -> SpoolImportPreviewResponse:
    """Detect a supported spool export or prepare a safe manual CSV mapping."""
    data = await _read_spoolmanager_csv(file)
    return await preview_spool_import(
        db,
        user_id=current_user.id,
        file_name=file.filename or "spools.csv",
        data=data,
        mapping=_parse_import_mapping(mapping),
    )


@router.post(
    "/import",
    response_model=SpoolImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_file(
    file: Annotated[UploadFile, File(...)],
    selected_fingerprints: Annotated[str, Form(...)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    mapping: Annotated[str | None, Form()] = None,
) -> SpoolImportResponse:
    """Import selected rows after source detection or user-confirmed mapping."""
    try:
        selected = json.loads(selected_fingerprints)
    except json.JSONDecodeError:
        raise_error(400, ERR_SPOOL_IMPORT_INVALID_CSV)
    if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
        raise_error(400, ERR_SPOOL_IMPORT_INVALID_CSV)
    data = await _read_spoolmanager_csv(file)
    return await import_spool_file(
        db,
        user=current_user,
        file_name=file.filename or "spools.csv",
        data=data,
        selected_fingerprints=set(selected),
        mapping=_parse_import_mapping(mapping),
    )


@router.post(
    "/import/spoolmanager/preview",
    response_model=SpoolManagerPreviewResponse,
)
async def preview_spoolmanager_csv(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolManagerPreviewResponse:
    """Validate a SpoolManager CSV and show conservative catalog matches."""
    data = await _read_spoolmanager_csv(file)
    return await preview_spoolmanager_import(
        db,
        user_id=current_user.id,
        file_name=file.filename or "spools.csv",
        data=data,
    )


@router.post(
    "/import/spoolmanager",
    response_model=SpoolManagerImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_spoolmanager_file(
    file: Annotated[UploadFile, File(...)],
    selected_fingerprints: Annotated[str, Form(...)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolManagerImportResponse:
    """Import explicitly selected rows from a previously previewed CSV."""
    try:
        selected = json.loads(selected_fingerprints)
    except json.JSONDecodeError:
        raise_error(400, ERR_SPOOL_IMPORT_INVALID_CSV)
    if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
        raise_error(400, ERR_SPOOL_IMPORT_INVALID_CSV)
    data = await _read_spoolmanager_csv(file)
    return await import_spoolmanager_csv(
        db,
        user=current_user,
        file_name=file.filename or "spools.csv",
        data=data,
        selected_fingerprints=set(selected),
    )


@router.patch("/{spool_id}", response_model=SpoolResponse)
async def edit_spool(
    spool_id: int,
    payload: SpoolUpdateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolResponse:
    """Update spool details."""
    updated = await update_spool(db, current_user, spool_id, payload)
    await _announce(db, updated.user_id, spool_id)
    return updated


@router.post("/{spool_id}/use", response_model=SpoolResponse)
async def record_usage(
    spool_id: int,
    payload: SpoolUseRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolResponse:
    """Record filament consumption from a spool."""
    used = await use_spool(db, current_user, spool_id, payload.delta_weight_g)
    await _announce(db, used.user_id, spool_id)
    return used


@router.delete("/{spool_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def remove_spool(
    spool_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> None:
    """Delete a spool from inventory."""
    owner_id = await db.scalar(select(UserSpool.user_id).where(UserSpool.id == spool_id))
    await delete_spool(db, current_user, spool_id)
    await _announce(db, owner_id or current_user.id, spool_id, "deleted")


@router.get("/{spool_id}/usage", response_model=list[SpoolUsageEventResponse])
async def get_spool_usage(
    spool_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[SpoolUsageEventResponse]:
    """Consumption history of one spool."""
    return await list_spool_usage(db, user_id=current_user.id, spool_id=spool_id)


@router.post("/{spool_id}/usage/{event_id}/revert", response_model=SpoolUsageEventResponse)
async def revert_spool_usage_event(
    spool_id: int,
    event_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolUsageEventResponse:
    """Give back what one consumption record took."""
    reverted = await revert_spool_usage(
        db, user_id=current_user.id, spool_id=spool_id, event_id=event_id
    )
    owner_id = await db.scalar(select(UserSpool.user_id).where(UserSpool.id == spool_id))
    await _announce(db, owner_id or current_user.id, spool_id)
    return reverted
