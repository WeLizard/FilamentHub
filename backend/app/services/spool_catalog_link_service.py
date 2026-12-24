"""Imported spools and the catalogue: what to link, and which links to check.

An import keeps what the person wrote when the catalogue does not have the
filament yet. The catalogue grows, so the same description is compared again
whenever the person opens their spools, and they confirm what fits.

An import also links by itself, and it used to do so by a looser rule. A link
that contradicts the description is put to the person, once; one they made
themselves is theirs and is never questioned.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.filament import Filament
from app.models.preset import Preset
from app.models.qr_identity import QrManufacturerInstanceState, QrUserSpoolBinding
from app.models.spool_compat_resource import SpoolCompatResource
from app.models.user_spool import UserSpool, UserSpoolState
from app.services.catalog_match_service import (
    CatalogDoubt,
    CatalogMatch,
    CatalogMatcher,
    SpoolDescription,
    description_key,
    spool_title,
)
from app.services.spool_compat_resource_service import import_vendor_names, resolve_import
from app.services.spool_material_service import (
    IMPORT_SETTLED_KEY,
    set_spool_filament_with_qr_guard,
    settle_imported_filament,
)


@dataclass(slots=True)
class EqualSpools:
    """Spools of one person that are described alike."""

    description: SpoolDescription
    names: list[str]
    spools: list[UserSpool]

    def add(self, spool: UserSpool, description: SpoolDescription) -> None:
        self.spools.append(spool)
        title = spool_title(description)
        if title and title not in self.names:
            self.names.append(title)

    @property
    def order(self) -> tuple:
        return (self.description.vendor or "").casefold(), self.names, self.spools[0].id


@dataclass(slots=True)
class CatalogOffer(EqualSpools):
    match: CatalogMatch


@dataclass(slots=True)
class CatalogQuestion(EqualSpools):
    doubt: CatalogDoubt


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


async def _unlinked_spools(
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
        ref = _open_import(spool)
        description = _described(
            spool,
            payload=payloads[ref.id] if ref is not None else {},
            vendor=vendors.get(ref.id) if ref is not None else None,
        )
        if description is not None:
            described.append((spool, description))
    return described


def _described(
    spool: UserSpool, *, payload: dict, vendor: str | None = None
) -> SpoolDescription | None:
    extra = spool.extra if isinstance(spool.extra, dict) else {}
    vendor = _text(extra.get("vendor")) or vendor
    if vendor is None:
        return None
    return SpoolDescription(
        vendor=vendor,
        material=_text(extra.get("material")) or _text(payload.get("material")),
        name=_text(extra.get("display_name")) or _text(payload.get("name")),
        color_name=_text(extra.get("color_name")),
        color_hex=_text(extra.get("color_hex")) or _text(payload.get("color_hex")),
        diameter_mm=_positive(extra.get("diameter_mm")) or _positive(payload.get("diameter")),
    )


async def catalog_offers(db: AsyncSession, user_id: int) -> list[CatalogOffer]:
    """What of the person's own unlinked spools the catalogue has now."""
    described = await _unlinked_spools(db, user_id)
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
        offer.add(spool, description)
    return sorted(offers.values(), key=lambda offer: (not offer.match.certain, offer.order))


async def _guessed_spools(
    db: AsyncSession, user_id: int
) -> list[tuple[UserSpool, SpoolDescription]]:
    """Spools in use whose filament an import chose and nobody has confirmed."""
    spools = await db.scalars(
        select(UserSpool)
        .options(
            selectinload(UserSpool.compat_filament_ref),
            selectinload(UserSpool.filament).joinedload(Filament.brand),
        )
        .where(
            UserSpool.user_id == user_id,
            UserSpool.filament_id.is_not(None),
            UserSpool.state.in_((UserSpoolState.active, UserSpoolState.shelf)),
            UserSpool.extra["import_external_ref"].as_string().is_not(None),
            UserSpool.extra[IMPORT_SETTLED_KEY].as_string().is_(None),
            # A printed label names the material: its owner has decided too.
            ~select(QrUserSpoolBinding.id)
            .where(QrUserSpoolBinding.user_spool_id == UserSpool.id)
            .exists(),
            ~select(QrManufacturerInstanceState.id)
            .where(QrManufacturerInstanceState.user_spool_id == UserSpool.id)
            .exists(),
        )
        .order_by(UserSpool.id)
    )
    return [
        (spool, description)
        for spool in spools
        if _open_import(spool) is None
        and spool.filament is not None
        and spool.filament.brand is not None
        and (description := _described(spool, payload={})) is not None
    ]


async def catalog_questions(db: AsyncSession, user_id: int) -> list[CatalogQuestion]:
    """Links of an import that contradict what the person wrote in their file."""
    guessed = await _guessed_spools(db, user_id)
    if not guessed:
        return []
    matcher = await CatalogMatcher.load(db, (description.vendor for _, description in guessed))
    questions: dict[tuple, CatalogQuestion] = {}
    for spool, description in guessed:
        doubt = matcher.doubt(description, spool.filament)
        if doubt is None:
            continue
        key = (doubt.linked.id, description_key(description))
        question = questions.get(key)
        if question is None:
            question = questions[key] = CatalogQuestion(description, [], [], doubt)
        question.add(spool, description)
    return sorted(questions.values(), key=lambda question: question.order)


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
    await _hold(db, user_id, spool_ids=chosen, filament_ids=chosen.values())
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
    await _move_drafts(db, user_id, targets.values())
    await db.flush()
    return sorted(targets)


async def answer_question(
    db: AsyncSession,
    user_id: int,
    *,
    spool_ids: Iterable[int],
    linked_id: int,
    filament_id: int | None,
) -> list[int]:
    """Keep, correct or remove a questioned link, as its owner says.

    ``filament_id`` is the linked filament itself, the better one shown beside
    it, or None. A spool that is not questioned any more is left alone. The
    caller commits, and treats a row held by another change as a conflict.
    """
    wanted = set(spool_ids)
    await _hold(
        db, user_id, spool_ids=wanted,
        filament_ids={linked_id} if filament_id is None else {linked_id, filament_id},
    )
    targets = [
        spool
        for question in await catalog_questions(db, user_id)
        if question.doubt.linked.id == linked_id
        and (
            filament_id in (None, linked_id)
            or question.doubt.better is not None
            and question.doubt.better.id == filament_id
        )
        for spool in question.spools
        if spool.id in wanted
    ]
    for spool in targets:
        if filament_id == linked_id:
            settle_imported_filament(spool, filament_id)
        else:
            await set_spool_filament_with_qr_guard(
                db, spool=spool, filament_id=filament_id, compat_filament_ref_id=None
            )
    if filament_id != linked_id:
        await _move_drafts(
            db, user_id, [(spool, filament_id) for spool in targets], previous_id=linked_id
        )
    await db.flush()
    return sorted(spool.id for spool in targets)


async def _hold(
    db: AsyncSession, user_id: int, *, spool_ids: Iterable[int], filament_ids: Iterable[int]
) -> None:
    """Lock what is about to change, or fail at once.

    A catalogue merge moves the spools of a filament it closes. Holding the
    filament keeps a spool from being linked behind its back.
    """
    await db.execute(
        select(Filament.id)
        .where(Filament.id.in_(sorted(set(filament_ids))))
        .order_by(Filament.id)
        .with_for_update(read=True, nowait=True)
    )
    await db.execute(
        select(UserSpool.id)
        .where(UserSpool.user_id == user_id, UserSpool.id.in_(sorted(spool_ids)))
        .order_by(UserSpool.id)
        .with_for_update(nowait=True)
    )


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


async def _move_drafts(
    db: AsyncSession,
    user_id: int,
    targets: Iterable[tuple[UserSpool, int | None]],
    *,
    previous_id: int | None = None,
) -> None:
    """The unreviewed settings imported with a spool follow its filament."""
    wanted: dict[int, int | None] = {}
    for spool, filament_id in targets:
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
            Preset.filament_id.is_not_distinct_from(previous_id),
        )
        .order_by(Preset.id)
        .with_for_update(nowait=True)
    )
    for draft in drafts:
        if (draft.orcaslicer_settings or {}).get("import_requires_review") is True:
            draft.filament_id = wanted[draft.id]
