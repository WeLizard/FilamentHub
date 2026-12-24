"""Imported spools whose filament has appeared in the catalogue since.

An import keeps what the person wrote when the catalogue does not have the
filament yet. The catalogue grows, so the same description is compared again
whenever the person opens their spools, and they confirm what fits.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.filament import Filament
from app.models.preset import Preset
from app.models.spool_compat_resource import SpoolCompatResource
from app.models.user_spool import UserSpool
from app.services.catalog_match_service import (
    CatalogMatch,
    CatalogMatcher,
    SpoolDescription,
    description_key,
    spool_title,
)
from app.services.spool_compat_resource_service import import_vendor_names, resolve_import
from app.services.spool_material_service import set_spool_filament_with_qr_guard


@dataclass(slots=True)
class CatalogOffer:
    """Equal spools of one person and the filament they are."""

    description: SpoolDescription
    names: list[str]
    spools: list[UserSpool]
    match: CatalogMatch


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _positive(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if 0 < number < 100 else None


def _open_import(spool: UserSpool) -> SpoolCompatResource | None:
    ref = spool.compat_filament_ref
    return ref if ref is not None and ref.source_kind == "import" else None


async def _described_spools(
    db: AsyncSession, user_id: int
) -> list[tuple[UserSpool, SpoolDescription]]:
    spools = (
        await db.scalars(
            select(UserSpool)
            .options(selectinload(UserSpool.compat_filament_ref))
            .where(UserSpool.user_id == user_id, UserSpool.filament_id.is_(None))
            .order_by(UserSpool.id)
        )
    ).all()
    # A spool taken from another program refers to a material kept there.
    spools = [
        spool for spool in spools
        if spool.compat_filament_ref_id is None or _open_import(spool) is not None
    ]
    payloads = {
        ref.id: ref.latest_payload or {}
        for spool in spools
        if (ref := _open_import(spool)) is not None
    }
    vendors = await import_vendor_names(db, user_id=user_id, payloads=payloads)
    described = []
    for spool in spools:
        extra = spool.extra if isinstance(spool.extra, dict) else {}
        ref = _open_import(spool)
        payload = payloads[ref.id] if ref is not None else {}
        vendor = _text(extra.get("vendor")) or (vendors.get(ref.id) if ref is not None else None)
        if vendor is None:
            continue
        described.append((spool, SpoolDescription(
            vendor=vendor,
            material=_text(extra.get("material")) or _text(payload.get("material")),
            name=_text(extra.get("display_name")) or _text(payload.get("name")),
            color_name=_text(extra.get("color_name")),
            color_hex=_text(extra.get("color_hex")) or _text(payload.get("color_hex")),
            diameter_mm=_positive(extra.get("diameter_mm")) or _positive(payload.get("diameter")),
        )))
    return described


async def catalog_offers(db: AsyncSession, user_id: int) -> list[CatalogOffer]:
    """What of the person's own unlinked spools the catalogue has now."""
    described = await _described_spools(db, user_id)
    if not described:
        return []
    matcher = await CatalogMatcher.load(db, (description.vendor for _, description in described))
    offers: dict[tuple, CatalogOffer] = {}
    for spool, description in described:
        match = matcher.find(description)
        if match is None:
            continue
        key = (match.filament.id, match.certain, description_key(description))
        offer = offers.get(key)
        if offer is None:
            offer = offers[key] = CatalogOffer(description, [], [], match)
        offer.spools.append(spool)
        title = spool_title(description)
        if title and title not in offer.names:
            offer.names.append(title)
    return sorted(
        offers.values(),
        key=lambda offer: (
            not offer.match.certain,
            (offer.description.vendor or "").casefold(),
            offer.names,
            offer.spools[0].id,
        ),
    )


async def link_offered_spools(
    db: AsyncSession, user_id: int, chosen: dict[int, int]
) -> list[int]:
    """Link the chosen spools to the filaments they were shown with.

    Only what is still offered is linked: a spool already linked elsewhere, or
    one whose match has changed since, is left alone. The caller commits, and
    treats a row held by another change as a conflict to retry.
    """
    if not chosen:
        return []
    # A catalogue merge moves the spools of a filament it closes. Holding the
    # filament keeps a spool from being linked behind its back.
    await db.execute(
        select(Filament.id)
        .where(Filament.id.in_(sorted(set(chosen.values()))))
        .order_by(Filament.id)
        .with_for_update(read=True, nowait=True)
    )
    await db.execute(
        select(UserSpool.id)
        .where(UserSpool.user_id == user_id, UserSpool.id.in_(sorted(chosen)))
        .order_by(UserSpool.id)
        .with_for_update(nowait=True)
    )
    targets = {
        spool.id: (spool, offer.match.filament.id)
        for offer in await catalog_offers(db, user_id)
        for spool in offer.spools
        if chosen.get(spool.id) == offer.match.filament.id
    }
    if not targets:
        return []
    await _settle_imports(db, user_id, targets)
    for spool, filament_id in targets.values():
        if spool.filament_id != filament_id:
            await set_spool_filament_with_qr_guard(
                db, spool=spool, filament_id=filament_id, compat_filament_ref_id=None
            )
    await _name_drafts(db, user_id, targets)
    await db.flush()
    return sorted(targets)


async def _settle_imports(
    db: AsyncSession, user_id: int, targets: dict[int, tuple[UserSpool, int]]
) -> None:
    """Answer the import itself when all of its spools go to one filament."""
    refs = {
        ref.id: ref for spool, _ in targets.values() if (ref := _open_import(spool)) is not None
    }
    if not refs:
        return
    filaments_of: dict[int, set[int | None]] = defaultdict(set)
    rows = await db.execute(
        select(UserSpool.compat_filament_ref_id, UserSpool.id)
        .where(UserSpool.user_id == user_id, UserSpool.compat_filament_ref_id.in_(refs))
    )
    for ref_id, spool_id in rows:
        target = targets.get(spool_id)
        filaments_of[ref_id].add(target[1] if target is not None else None)
    for ref_id, filament_ids in sorted(filaments_of.items()):
        filament_id = next(iter(filament_ids))
        if len(filament_ids) == 1 and filament_id is not None:
            await resolve_import(
                db, user_id=user_id, import_ref_id=ref_id, target_catalog_id=filament_id,
                expected_revision=refs[ref_id].revision, nowait=True,
            )


async def _name_drafts(
    db: AsyncSession, user_id: int, targets: dict[int, tuple[UserSpool, int]]
) -> None:
    """The settings imported with a spool wait for a filament too."""
    wanted: dict[int, int] = {}
    for spool, filament_id in targets.values():
        draft_id = (spool.extra or {}).get("import_draft_id")
        if isinstance(draft_id, str) and draft_id.isdecimal():
            wanted[int(draft_id)] = filament_id
    if not wanted:
        return
    drafts = await db.scalars(
        select(Preset)
        .where(
            Preset.id.in_(sorted(wanted)),
            Preset.user_id == user_id,
            Preset.active.is_(False),
            Preset.filament_id.is_(None),
        )
        .order_by(Preset.id)
        .with_for_update(nowait=True)
    )
    for draft in drafts:
        if (draft.orcaslicer_settings or {}).get("import_requires_review") is True:
            draft.filament_id = wanted[draft.id]
