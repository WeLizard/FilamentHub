"""Account-owned review and resolution of compatibility imports."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.dependencies import get_current_active_user
from app.db.session import get_db
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.spool_compat_resource import SpoolCompatResource
from app.models.user import User
from app.models.user_spool import UserSpool
from app.schemas.spool import (
    SpoolCatalogAnswerRequest,
    SpoolCatalogAnswerResponse,
    SpoolCatalogLinkRequest,
    SpoolCatalogLinkResponse,
    SpoolCatalogOffer,
    SpoolCatalogOffersResponse,
    SpoolCatalogQuestion,
)
from app.services.catalog_match_service import catalog_filament_info
from app.services.spool_catalog_link_service import (
    EqualSpools,
    answer_question,
    catalog_offers,
    catalog_questions,
    link_offered_spools,
)
from app.services.spool_compat_resource_service import (
    CompatResourceForbidden,
    CompatResourceNotFound,
    CompatRevisionConflict,
    import_vendor_names,
    resolve_import,
)

router = APIRouter()


class ImportTarget(BaseModel):
    filament_id: int = Field(gt=0)


class ImportResolution(ImportTarget):
    expected_revision: int = Field(ge=1)
    preview_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


async def _owned_import(
    db: AsyncSession, user_id: int, import_id: int, *, for_update: bool = False
) -> SpoolCompatResource:
    query = select(SpoolCompatResource).where(
            SpoolCompatResource.id == import_id,
            SpoolCompatResource.user_id == user_id,
            SpoolCompatResource.kind == "filament",
            SpoolCompatResource.source_kind == "import",
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    resource = await db.scalar(query)
    if resource is None:
        raise HTTPException(status_code=404, detail="ERR_NOT_FOUND")
    return resource


def _target_facts(target: Filament) -> dict:
    return {
        "id": target.id, "name": target.name,
        "brand_name": target.brand.name if target.brand else None,
        "material_type": target.material_type, "color_hex": target.color_hex,
        "diameter": target.diameter, "density": target.density,
        "weight": target.spool_weight, "spool_weight": target.empty_spool_weight_g,
    }


def _preview_token(detail: dict, target: Filament) -> str:
    snapshot = {
        "import_id": detail["id"], "revision": detail["revision"],
        "imported": detail["material"],
        "spool_ids": sorted(spool["id"] for spool in detail["spools"]),
        "target": _target_facts(target),
    }
    return hashlib.sha256(json.dumps(
        snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


async def _detail(db: AsyncSession, user_id: int, resource: SpoolCompatResource) -> dict:
    payload = resource.latest_payload or {}
    vendor_names = await import_vendor_names(
        db, user_id=user_id, payloads={resource.id: payload}
    )
    spools = (
        await db.scalars(
            select(UserSpool)
            .where(
                UserSpool.user_id == user_id,
                UserSpool.compat_filament_ref_id == resource.id,
            )
            .order_by(UserSpool.id)
        )
    ).all()
    return {
        "id": resource.id,
        "revision": resource.revision,
        "source": resource.source_namespace or "spoolman",
        "material": {
            "name": payload.get("name"),
            "brand_name": vendor_names.get(resource.id),
            "material_type": payload.get("material"),
            "color_hex": payload.get("color_hex"),
            **{
                key: payload.get(key)
                for key in (
                    "diameter", "density", "weight", "spool_weight",
                    "settings_extruder_temp", "settings_bed_temp",
                )
            },
        },
        "spools": [
            {
                "id": spool.id,
                "name": (spool.extra or {}).get("display_name")
                or payload.get("name")
                or f"#{spool.id}",
            }
            for spool in spools
        ],
        "resolved_filament_id": resource.filament_id,
    }


def _described(equal: EqualSpools) -> dict:
    return {
        "spool_ids": [spool.id for spool in equal.spools],
        "names": equal.names,
        "vendor": equal.description.vendor,
        "material": equal.description.material,
        "color_name": equal.description.color_name,
        "color_hex": equal.description.color_hex,
    }


@router.get("/catalog-offers", response_model=SpoolCatalogOffersResponse)
async def get_catalog_offers(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolCatalogOffersResponse:
    """Imported spools the catalogue has now, and links of the import to check."""
    offers = await catalog_offers(db, current_user.id)
    questions = await catalog_questions(db, current_user.id)
    return SpoolCatalogOffersResponse(
        items=[
            SpoolCatalogOffer(
                **_described(offer),
                filament=catalog_filament_info(offer.match.filament),
                certain=offer.match.certain,
            )
            for offer in offers
        ],
        spool_count=sum(len(offer.spools) for offer in offers),
        questions=[
            SpoolCatalogQuestion(
                **_described(question),
                filament=catalog_filament_info(question.doubt.linked),
                better=(
                    catalog_filament_info(question.doubt.better)
                    if question.doubt.better is not None
                    else None
                ),
            )
            for question in questions
        ],
    )


async def _committed(db: AsyncSession, change: Awaitable[list[int]]) -> list[int]:
    """The spools a change reached; rows held by another change are a conflict."""
    try:
        spool_ids = await change
        await db.commit()
    except CompatRevisionConflict as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="ERR_CONFLICT") from exc
    except DBAPIError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            raise HTTPException(status_code=409, detail="ERR_CONFLICT") from exc
        raise
    except HTTPException:
        await db.rollback()
        raise
    return spool_ids


@router.post("/catalog-links", response_model=SpoolCatalogLinkResponse)
async def link_catalog_offers(
    body: SpoolCatalogLinkRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolCatalogLinkResponse:
    """Link the confirmed offers; what is no longer offered is left as it is."""
    user_id = current_user.id
    chosen = {spool_id: item.filament_id for item in body.items for spool_id in item.spool_ids}
    linked = await _committed(db, link_offered_spools(db, user_id, chosen))
    from .spool_compat import announce_spool_changes

    await announce_spool_changes(db, user_id=user_id, spool_ids=linked)
    return SpoolCatalogLinkResponse(linked_spool_ids=linked)


@router.post("/catalog-answers", response_model=SpoolCatalogAnswerResponse)
async def answer_catalog_question(
    body: SpoolCatalogAnswerRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> SpoolCatalogAnswerResponse:
    """Keep, correct or remove a link the person was asked about."""
    user_id = current_user.id
    answered = await _committed(db, answer_question(
        db, user_id, spool_ids=body.spool_ids, linked_id=body.linked_filament_id,
        filament_id=body.filament_id,
    ))
    if body.filament_id != body.linked_filament_id:
        from .spool_compat import announce_spool_changes

        await announce_spool_changes(db, user_id=user_id, spool_ids=answered)
    return SpoolCatalogAnswerResponse(spool_ids=answered)


@router.get("/imports/{import_id}")
async def get_import(
    import_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    resource = await _owned_import(db, current_user.id, import_id)
    return await _detail(db, current_user.id, resource)


@router.post("/imports/{import_id}/preview")
async def preview_resolution(
    import_id: int,
    body: ImportTarget,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    resource = await _owned_import(db, current_user.id, import_id)
    target = await db.scalar(
        select(Filament)
        .options(joinedload(Filament.brand))
        .where(Filament.id == body.filament_id)
    )
    if target is None:
        raise HTTPException(status_code=404, detail="ERR_NOT_FOUND")
    result = await _detail(db, current_user.id, resource)
    comparable = _target_facts(target)
    result["target_filament"] = {
        key: value for key, value in comparable.items() if key not in {"weight", "spool_weight"}
    }
    result["preview_token"] = _preview_token(result, target)
    result["differences"] = [
        {"field": key, "imported": value, "catalog": comparable[key]}
        for key, value in result["material"].items()
        if key in comparable and value != comparable[key]
    ]
    return result


@router.post("/imports/{import_id}/resolve")
async def apply_resolution(
    import_id: int,
    body: ImportResolution,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    try:
        resource = await _owned_import(db, current_user.id, import_id, for_update=True)
        # Catalog merges lock catalog rows before transport references. Never
        # wait in the reverse direction: return a retryable conflict instead.
        target = await db.scalar(select(Filament).where(Filament.id == body.filament_id)
            .options(joinedload(Filament.brand))
            .with_for_update(of=Filament, nowait=True)
            .execution_options(populate_existing=True))
        if target is None:
            raise HTTPException(status_code=404, detail="ERR_NOT_FOUND")
        if target.brand_id is not None:
            await db.scalar(select(Brand.id).where(Brand.id == target.brand_id)
                .with_for_update(nowait=True))
            await db.refresh(target.brand)
        await db.execute(select(UserSpool.id).where(
            UserSpool.user_id == current_user.id,
            UserSpool.compat_filament_ref_id == resource.id,
        ).order_by(UserSpool.id).with_for_update(nowait=True))
        if body.preview_token is not None:
            current = await _detail(db, current_user.id, resource)
            if body.preview_token != _preview_token(current, target):
                raise HTTPException(status_code=409, detail="ERR_CONFLICT")
        resource = await resolve_import(
            db,
            user_id=current_user.id,
            import_ref_id=import_id,
            target_catalog_id=body.filament_id,
            expected_revision=body.expected_revision,
        )
        result = await _detail(db, current_user.id, resource)
        await db.commit()
    except CompatResourceNotFound as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail="ERR_NOT_FOUND") from exc
    except CompatResourceForbidden as exc:
        await db.rollback()
        raise HTTPException(status_code=403, detail="ERR_FORBIDDEN") from exc
    except CompatRevisionConflict as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="ERR_CONFLICT") from exc
    except DBAPIError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            raise HTTPException(status_code=409, detail="ERR_CONFLICT") from exc
        raise
    except HTTPException:
        await db.rollback()
        raise
    from .spool_compat import announce_spool_changes

    spool_ids = [spool["id"] for spool in result["spools"]]
    await announce_spool_changes(db, user_id=current_user.id, spool_ids=spool_ids)
    return {
        "id": result["id"],
        "revision": result["revision"],
        "filament_id": body.filament_id,
        "spool_ids": spool_ids,
    }
