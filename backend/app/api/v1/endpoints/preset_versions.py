"""Preset version history endpoints.

Mounted under ``/presets/{preset_id}/versions``. Read access follows preset
visibility (owner/admin always, others only if the preset is public);
labelling and restore require owner/admin.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.dependencies import get_current_active_user, get_current_active_user_optional
from app.core.errors import (
    ERR_PRESET_COLOR_LOCKED,
    ERR_PRESET_NOT_FOUND,
    ERR_PRESET_VERSION_FORBIDDEN,
    ERR_PRESET_VERSION_NOT_FOUND,
    raise_error,
)
from app.db.session import get_db
from app.models.preset import PUBLIC_PRESET_STATUSES, Preset
from app.models.preset_version import PresetVersion
from app.models.user import User
from app.schemas.preset_version import (
    PresetVersionDetail,
    PresetVersionDiffMaterial,
    PresetVersionDiffResponse,
    PresetVersionLabelUpdate,
    PresetVersionListItem,
    PresetVersionListResponse,
    PresetVersionRestoreResponse,
)
from app.services import preset_version_service
from app.services.text_moderation import PublicTextGuard

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/presets", tags=["preset-versions"])


def _is_preset_public(preset: Preset) -> bool:
    """A preset is publicly viewable if official or approved."""
    return bool(preset.active) and (
        bool(preset.is_official)
        or preset.moderation_status in PUBLIC_PRESET_STATUSES
    )


async def _can_view_private_history(
    db: AsyncSession, preset: Preset, user: User | None
) -> bool:
    if user is None:
        return False
    from app.services.preset_access import can_manage_preset

    filament = None
    if preset.filament_id is not None:
        from app.models.filament import Filament

        filament = await db.get(Filament, preset.filament_id)
    return await can_manage_preset(db, user, preset, filament)


def _is_public_version(version: PresetVersion, preset: Preset) -> bool:
    """Only versions created from the managed public projection are shareable."""
    return preset_version_service.is_public_version(version, preset)


async def _load_preset_for_view(
    db: AsyncSession, preset_id: int, user: User | None
) -> Preset:
    """Load a preset, enforcing read visibility. Raises 404/403."""
    preset = await db.get(Preset, preset_id)
    if preset is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_NOT_FOUND, params={"preset_id": preset_id})

    if _is_preset_public(preset):
        return preset
    if await _can_view_private_history(db, preset, user):
        return preset
    raise_error(status.HTTP_403_FORBIDDEN, ERR_PRESET_VERSION_FORBIDDEN, params={"preset_id": preset_id})


async def _load_preset_for_mutate(
    db: AsyncSession, preset_id: int, user: User, *, lock: bool = False,
) -> Preset:
    """Load a preset, enforcing owner/admin. Raises 404/403."""
    preset = await db.get(Preset, preset_id, with_for_update=lock)
    if preset is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_NOT_FOUND, params={"preset_id": preset_id})
    if not await _can_view_private_history(db, preset, user):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_PRESET_VERSION_FORBIDDEN, params={"preset_id": preset_id})
    return preset


def _to_list_item(v: PresetVersion) -> PresetVersionListItem:
    """Build a list item, flattening the author relationship."""
    author = None
    if v.created_by is not None:
        author = {"id": v.created_by.id, "username": getattr(v.created_by, "username", None)}
    return PresetVersionListItem(
        id=v.id,
        version_number=v.version_number,
        label=v.label,
        label_description=v.label_description,
        change_source=v.change_source,
        restored_from_version_id=v.restored_from_version_id,
        parent_version_id=v.parent_version_id,
        squash_count=v.squash_count,
        created_at=v.created_at,
        updated_at=v.updated_at,
        created_by=author,
    )


@router.get("/{preset_id}/versions", response_model=PresetVersionListResponse)
async def list_preset_versions(
    preset_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
    labeled_only: bool = Query(False),
    limit: int = Query(settings.DEFAULT_PAGE_SIZE, ge=1, le=settings.MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
) -> PresetVersionListResponse:
    """List versions of a preset, newest first."""
    preset = await _load_preset_for_view(db, preset_id, current_user)
    can_view_private = await _can_view_private_history(db, preset, current_user)

    # Re-query with author eager-loaded for display.
    base = (
        select(PresetVersion)
        .where(PresetVersion.preset_id == preset_id)
        .options(selectinload(PresetVersion.created_by))
    )
    if labeled_only:
        base = base.where(PresetVersion.label != "")

    if can_view_private:
        from sqlalchemy import func as sa_func

        total = (
            await db.execute(select(sa_func.count()).select_from(base.subquery()))
        ).scalar_one()
        rows = (
            await db.execute(
                base.order_by(PresetVersion.version_number.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars().all()
    else:
        public_rows = [
            version
            for version in (
                await db.execute(base.order_by(PresetVersion.version_number.desc()))
            ).scalars().all()
            if _is_public_version(version, preset)
        ]
        total = len(public_rows)
        rows = public_rows[offset : offset + limit]

    return PresetVersionListResponse(items=[_to_list_item(v) for v in rows], total=total)


@router.get("/{preset_id}/versions/{version_id}", response_model=PresetVersionDetail)
async def get_preset_version(
    preset_id: int,
    version_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
) -> PresetVersionDetail:
    """Fetch a single version with its full snapshot."""
    preset = await _load_preset_for_view(db, preset_id, current_user)
    can_view_private = await _can_view_private_history(db, preset, current_user)

    result = await db.execute(
        select(PresetVersion)
        .where(PresetVersion.id == version_id, PresetVersion.preset_id == preset_id)
        .options(selectinload(PresetVersion.created_by))
    )
    v = result.scalar_one_or_none()
    if v is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_VERSION_NOT_FOUND, params={"version_id": version_id})
    if not can_view_private and not _is_public_version(v, preset):
        raise_error(
            status.HTTP_404_NOT_FOUND,
            ERR_PRESET_VERSION_NOT_FOUND,
            params={"version_id": version_id},
        )

    item = _to_list_item(v)
    snapshot_settings = v.snapshot_orcaslicer_settings
    if not can_view_private:
        from app.services.preset_publication import public_orca_settings

        snapshot_settings = public_orca_settings(snapshot_settings)
    return PresetVersionDetail(
        **item.model_dump(),
        snapshot_orcaslicer_settings=snapshot_settings,
        snapshot_structured=v.snapshot_structured,
    )


@router.get(
    "/{preset_id}/versions/{a_id}/diff/{b_id}",
    response_model=PresetVersionDiffResponse,
)
async def diff_preset_versions(
    preset_id: int,
    a_id: int,
    b_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User | None, Depends(get_current_active_user_optional)],
) -> PresetVersionDiffResponse:
    """Human-readable diff from version a_id to version b_id."""
    preset = await _load_preset_for_view(db, preset_id, current_user)
    can_view_private = await _can_view_private_history(db, preset, current_user)

    version_a = await preset_version_service.get_version(db, preset_id, a_id)
    version_b = await preset_version_service.get_version(db, preset_id, b_id)
    if version_a is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_VERSION_NOT_FOUND, params={"version_id": a_id})
    if version_b is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_VERSION_NOT_FOUND, params={"version_id": b_id})
    if not can_view_private and (
        not _is_public_version(version_a, preset)
        or not _is_public_version(version_b, preset)
    ):
        raise_error(
            status.HTTP_404_NOT_FOUND,
            ERR_PRESET_VERSION_NOT_FOUND,
        )

    if can_view_private:
        diff = preset_version_service.compute_diff(version_a, version_b)
    else:
        from app.services.preset_publication import public_orca_settings

        diff = preset_version_service.compute_diff(
            version_a,
            version_b,
            from_settings=public_orca_settings(
                version_a.snapshot_orcaslicer_settings
            ),
            to_settings=public_orca_settings(
                version_b.snapshot_orcaslicer_settings
            ),
        )
    if version_a.filament_id != version_b.filament_id:
        diff["material"] = PresetVersionDiffMaterial(
            old=await _material_label(db, version_a.filament_id),
            new=await _material_label(db, version_b.filament_id),
        )
    return PresetVersionDiffResponse(**diff)


async def _material_label(db: AsyncSession, filament_id: int | None) -> str | None:
    """Brand, product and colour of a material, as people pick it in the catalogue."""
    if filament_id is None:
        return None
    from app.models.filament import Filament

    material = (
        await db.execute(
            select(Filament)
            .options(selectinload(Filament.brand))
            .where(Filament.id == filament_id)
        )
    ).scalar_one_or_none()
    if material is None:
        return None
    parts = (
        material.brand.name if material.brand else None,
        material.name,
        material.color_name or material.color_hex,
    )
    return " ".join(part.strip() for part in parts if part and part.strip()) or None


@router.patch("/{preset_id}/versions/{version_id}", response_model=PresetVersionListItem)
async def update_preset_version_label(
    preset_id: int,
    version_id: int,
    payload: PresetVersionLabelUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> PresetVersionListItem:
    """Set or clear a version's label (owner/admin)."""
    preset = await _load_preset_for_mutate(db, preset_id, current_user)

    # A label is someone else's business only once the preset itself is public.
    text_guard = PublicTextGuard(db, current_user)
    if payload.label and _is_preset_public(preset):
        await text_guard.check(payload.label, "label")

    version = await preset_version_service.get_version(db, preset_id, version_id)
    if version is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_VERSION_NOT_FOUND, params={"version_id": version_id})

    await preset_version_service.set_label(db, version, payload.label, payload.label_description)
    await text_guard.flag("preset_version", version.id)
    await db.commit()
    # The database stamps updated_at itself, so the row is read back as a whole.
    await db.refresh(version)
    await db.refresh(version, attribute_names=["created_by"])
    return _to_list_item(version)


@router.post(
    "/{preset_id}/versions/{version_id}/restore",
    response_model=PresetVersionRestoreResponse,
)
async def restore_preset_version(
    preset_id: int,
    version_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> PresetVersionRestoreResponse:
    """Restore a previous version (owner/admin). Creates a new version."""
    preset = await _load_preset_for_mutate(db, preset_id, current_user, lock=True)

    version = await preset_version_service.get_version(db, preset_id, version_id)
    if version is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PRESET_VERSION_NOT_FOUND, params={"version_id": version_id})

    # Restoring brings back the version's material. Another colour of a
    # preset people use gets a copy instead, as in the editor.
    if version.filament_id is not None:
        from app.services.preset_copy import switches_locked_colour

        if await switches_locked_colour(db, preset, version.filament_id):
            raise_error(status.HTTP_409_CONFLICT, ERR_PRESET_COLOR_LOCKED)

    new_version = await preset_version_service.restore_version(
        db, preset, version, user_id=current_user.id
    )
    await db.commit()

    return PresetVersionRestoreResponse(
        restored_into_version_id=new_version.id,
        restored_into_version_number=new_version.version_number,
        restored_from_version_id=version_id,
    )
