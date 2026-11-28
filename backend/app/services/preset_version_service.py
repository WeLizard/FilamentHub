"""Service layer for preset version history.

Single entry point ``record_version`` decides whether a preset change
becomes a new timeline entry, folds into the latest one (squash), or is
skipped entirely (dedup). All version creation goes through here so the
``version_number`` counter stays dense and race-free.

Concurrency: ``record_version`` and ``restore_version`` take a row lock on
the parent ``Preset`` (``SELECT ... FOR UPDATE``) before reading the latest
version number, so two concurrent saves can't allocate the same number or
both create a "new" row when one should have squashed.
"""

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.preset import Preset
from app.models.preset_version import PresetVersion, PresetVersionSource
from app.services.orca_field_labels import resolve_field
from app.services.orca_transport import (
    ORCA_SCALAR_FIELDS,
    ORCA_VECTOR_FIELDS,
    project_orca_setting,
)

logger = logging.getLogger(__name__)

# Structured Preset fields captured in each snapshot and restored on
# rollback. Intentionally excludes computed metrics (rating, success_rate,
# usage_count), moderation state, and ownership — restoring print settings
# must not reset a preset's reputation or moderation status.
_SNAPSHOT_FIELDS = (
    "name",
    "description",
    "extruder_temp",
    "bed_temp",
    "flow_rate",
    "fan_speed",
    "retraction_length",
    "retraction_speed",
)

_MISSING_DIFF_VALUE = object()
_NO_TRANSPORT_TOKEN = object()
_FILAMENT_TRANSPORT_FIELDS = ORCA_VECTOR_FIELDS["filament"] | ORCA_SCALAR_FIELDS[
    "filament"
]


def _canonical_hash(structured: dict, orcaslicer_settings: dict | None) -> str:
    """sha256 of a canonical JSON encoding of the effective preset payload.

    Covers BOTH the structured print fields and the orcaslicer_settings blob so
    a change to any restorable field (e.g. extruder_temp) is detected. Hashing
    only the settings blob missed structured-field edits — dedup treated them as
    no-ops and no version was recorded.
    """
    payload = json.dumps(
        {"structured": structured, "settings": orcaslicer_settings or {}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _snapshot_structured(preset: Preset) -> dict:
    """Capture the restorable structured fields of a preset."""
    return {field: getattr(preset, field, None) for field in _SNAPSHOT_FIELDS}


async def _lock_preset(db: AsyncSession, preset_id: int) -> None:
    """Take a row lock on the parent preset to serialize version writes."""
    await db.execute(
        select(Preset.id).where(Preset.id == preset_id).with_for_update()
    )


async def get_latest_version(db: AsyncSession, preset_id: int) -> PresetVersion | None:
    """Return the most recent version for a preset, or None."""
    result = await db.execute(
        select(PresetVersion)
        .where(PresetVersion.preset_id == preset_id)
        .order_by(PresetVersion.version_number.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def stage_created_preset(
    db: AsyncSession,
    *,
    preset: Preset,
    user_id: int,
    printer_ids: Sequence[int] = (),
    sync: bool = True,
) -> None:
    """Save the preset, its library entry and first version in the caller's transaction."""
    from app.models.preset_printer import PresetPrinter
    from app.models.printer import Printer
    from app.models.user_saved_preset import UserSavedPreset
    from app.services.preset_publication import apply_managed_orca_identity

    db.add(preset)
    await db.flush()
    apply_managed_orca_identity(preset)
    db.add(UserSavedPreset(user_id=user_id, preset_id=preset.id, sync=sync))
    for index, printer_id in enumerate(printer_ids):
        if await db.get(Printer, printer_id) is not None:
            db.add(PresetPrinter(preset_id=preset.id, printer_id=printer_id, is_primary=index == 0))
    await record_version(db, preset, source=PresetVersionSource.WEB_EDIT, user_id=user_id)


async def _select_version_for_author(
    db: AsyncSession,
    *,
    preset_id: int,
    user_id: int | None,
    version_id: int,
) -> None:
    """Move only the writer's installation; other users remain pinned."""
    if user_id is None:
        return
    from app.models.user_saved_preset import UserSavedPreset

    result = await db.execute(
        select(UserSavedPreset).where(
            UserSavedPreset.user_id == user_id,
            UserSavedPreset.preset_id == preset_id,
        )
    )
    saved = result.scalar_one_or_none()
    if saved is not None:
        saved.selected_version_id = version_id
        saved.seen_version_id = version_id


async def _is_selected_by_another_user(
    db: AsyncSession,
    *,
    version_id: int,
    user_id: int | None,
) -> bool:
    """A selected snapshot must never be changed underneath another user."""
    from app.models.user_saved_preset import UserSavedPreset

    query = select(UserSavedPreset.id).where(
        UserSavedPreset.selected_version_id == version_id
    )
    if user_id is not None:
        query = query.where(UserSavedPreset.user_id != user_id)
    return (await db.execute(query.limit(1))).scalar_one_or_none() is not None


async def record_version(
    db: AsyncSession,
    preset: Preset,
    source: str,
    user_id: int | None = None,
    restored_from_version_id: int | None = None,
    parent_version_id: int | None = None,
) -> PresetVersion | None:
    """Record a version for the current state of ``preset``.

    Returns the created or updated ``PresetVersion``, or ``None`` if the
    change was a no-op (settings identical to the latest version). Does NOT
    commit — the caller's transaction owns the commit.

    Behaviour:
      * dedup  — identical content_hash and material to latest -> return None
      * squash — same user, both orca_sync, same material, latest unlabeled
                 and within the squash window -> update latest in place
      * else   — create a new version

    A version belongs to one material: a material change is never folded
    into the previous version, so people pinned to it keep what they had.
    """
    await _lock_preset(db, preset.id)

    structured = _snapshot_structured(preset)
    new_hash = _canonical_hash(structured, preset.orcaslicer_settings)
    latest = await get_latest_version(db, preset.id)
    same_material = latest is not None and latest.filament_id == preset.filament_id

    # 1. Dedup — nothing actually changed.
    if latest is not None and same_material and latest.content_hash == new_hash:
        return None

    # 2. Squash — fold consecutive orca_sync edits by the same user.
    if (
        latest is not None
        and same_material
        and source == PresetVersionSource.ORCA_SYNC
        and latest.change_source == PresetVersionSource.ORCA_SYNC
        and latest.created_by_user_id == user_id
        and not latest.label
        and (parent_version_id is None or parent_version_id == latest.id)
        and not await _is_selected_by_another_user(
            db,
            version_id=latest.id,
            user_id=user_id,
        )
    ):
        window = timedelta(minutes=settings.PRESET_VERSION_SQUASH_WINDOW_MINUTES)
        latest_ts = latest.updated_at
        if latest_ts.tzinfo is None:
            latest_ts = latest_ts.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - latest_ts < window and await db.scalar(
            select(Preset.id).where(Preset.derived_from_version_id == latest.id).limit(1)
        ) is None:
            latest.snapshot_orcaslicer_settings = (
                dict(preset.orcaslicer_settings) if preset.orcaslicer_settings else None
            )
            latest.snapshot_structured = structured
            latest.content_hash = new_hash
            latest.squash_count += 1
            await db.flush()
            await _select_version_for_author(
                db,
                preset_id=preset.id,
                user_id=user_id,
                version_id=latest.id,
            )
            return latest

    # 3. New version.
    next_number = (latest.version_number + 1) if latest is not None else 1
    version = PresetVersion(
        preset_id=preset.id,
        version_number=next_number,
        filament_id=preset.filament_id,
        snapshot_orcaslicer_settings=(
            dict(preset.orcaslicer_settings) if preset.orcaslicer_settings else None
        ),
        snapshot_structured=structured,
        content_hash=new_hash,
        change_source=source,
        restored_from_version_id=restored_from_version_id,
        parent_version_id=(parent_version_id if parent_version_id is not None else (latest.id if latest else None)),
        created_by_user_id=user_id,
    )
    db.add(version)
    await db.flush()
    await _select_version_for_author(
        db,
        preset_id=preset.id,
        user_id=user_id,
        version_id=version.id,
    )
    return version


def is_public_version(version: PresetVersion, preset: Preset) -> bool:
    """Whether a snapshot belongs to the managed public projection."""
    snapshot = version.snapshot_orcaslicer_settings
    if not isinstance(snapshot, dict):
        return False
    return (
        snapshot.get("fhub_source") == "filamenthub"
        and str(snapshot.get("fhub_id")) == str(preset.id)
    )


async def list_versions(
    db: AsyncSession,
    preset_id: int,
    labeled_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PresetVersion], int]:
    """Return (versions desc by number, total count). Snapshots not loaded here."""
    from sqlalchemy import func as sa_func

    base = select(PresetVersion).where(PresetVersion.preset_id == preset_id)
    if labeled_only:
        base = base.where(PresetVersion.label != "")

    count_q = select(sa_func.count()).select_from(base.subquery())
    total = (await db.execute(count_q)).scalar_one()

    rows = (
        await db.execute(
            base.order_by(PresetVersion.version_number.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return list(rows), total


async def get_version(
    db: AsyncSession, preset_id: int, version_id: int
) -> PresetVersion | None:
    """Fetch a single version (with snapshots) scoped to its preset."""
    result = await db.execute(
        select(PresetVersion).where(
            PresetVersion.id == version_id,
            PresetVersion.preset_id == preset_id,
        )
    )
    return result.scalar_one_or_none()


async def version_material(
    db: AsyncSession, preset: Preset, version: PresetVersion | None
):
    """The material a version was saved for, with its brand loaded.

    Falls back to the preset's current material when the version has none
    recorded or that material has left the catalogue.
    """
    if version is None or version.filament_id in (None, preset.filament_id):
        return preset.filament
    from sqlalchemy.orm import selectinload

    from app.models.filament import Filament

    material = (
        await db.execute(
            select(Filament)
            .options(selectinload(Filament.brand))
            .where(Filament.id == version.filament_id)
        )
    ).scalar_one_or_none()
    return material if material is not None else preset.filament


async def set_label(
    db: AsyncSession,
    version: PresetVersion,
    label: str,
    description: str | None,
) -> PresetVersion:
    """Set or clear a version's label. Caller validates text + ownership."""
    version.label = label
    version.label_description = description
    await db.flush()
    return version


async def restore_version(
    db: AsyncSession,
    preset: Preset,
    version: PresetVersion,
    user_id: int | None = None,
) -> PresetVersion:
    """Apply a version's snapshot to the preset and record a new version.

    Restores print settings and the material they were saved for; metrics,
    moderation, and ownership are left untouched. A material that has left
    the catalogue since stays replaced. Does NOT commit. The caller is
    responsible for triggering any downstream re-sync.
    """
    await _lock_preset(db, preset.id)

    if version.filament_id is not None and version.filament_id != preset.filament_id:
        from app.models.filament import Filament

        material = await db.get(Filament, version.filament_id)
        if material is not None and material.active:
            preset.filament_id = material.id

    # Restore the full orcaslicer_settings blob.
    preset.orcaslicer_settings = (
        dict(version.snapshot_orcaslicer_settings)
        if version.snapshot_orcaslicer_settings
        else None
    )

    # Restore the structured print fields captured in the snapshot.
    structured = version.snapshot_structured or {}
    for field in _SNAPSHOT_FIELDS:
        if field in structured:
            setattr(preset, field, structured[field])

    await db.flush()

    new_version = await record_version(
        db,
        preset,
        source=PresetVersionSource.RESTORE,
        user_id=user_id,
        restored_from_version_id=version.id,
    )
    # record_version may dedup to None if the restore is a no-op (restoring
    # the current state). In that case the latest version already reflects it.
    if new_version is None:
        latest = await get_latest_version(db, preset.id)
        assert latest is not None  # there is always at least the restored-from version
        return latest
    return new_version


def compute_diff(
    from_version: PresetVersion,
    to_version: PresetVersion,
    *,
    from_settings: dict | None = None,
    to_settings: dict | None = None,
) -> dict:
    """Build a human-readable diff between two versions' orcaslicer_settings.

    Mapped keys land in ``changes`` with label/unit; unmapped keys land in
    ``unmapped_changes`` with raw key only.
    """
    old = (
        from_settings
        if from_settings is not None
        else from_version.snapshot_orcaslicer_settings or {}
    )
    new = (
        to_settings
        if to_settings is not None
        else to_version.snapshot_orcaslicer_settings or {}
    )
    keys = sorted(set(old) | set(new))

    changes: list[dict] = []
    unmapped: list[dict] = []

    for key in keys:
        old_val = old[key] if key in old else _MISSING_DIFF_VALUE
        new_val = new[key] if key in new else _MISSING_DIFF_VALUE
        meta = resolve_field(key)
        old_token = _diff_transport_token(key, old_val)
        new_token = _diff_transport_token(key, new_val)
        if _json_values_equal(old_val, new_val) or (
            old_token is not _NO_TRANSPORT_TOKEN
            and new_token is not _NO_TRANSPORT_TOKEN
            and old_token == new_token
        ):
            continue

        clean_mapped_display = meta is not None and key in _FILAMENT_TRANSPORT_FIELDS
        old_display = (
            old_token
            if clean_mapped_display and old_token is not _NO_TRANSPORT_TOKEN
            else old_val
        )
        new_display = (
            new_token
            if clean_mapped_display and new_token is not _NO_TRANSPORT_TOKEN
            else new_val
        )
        entry = {
            "key": key,
            "old": _render_diff_value(old_display),
            "new": _render_diff_value(new_display),
        }
        if meta is not None:
            changes.append({**entry, "label": meta["label"], "unit": meta["unit"]})
        else:
            unmapped.append(entry)

    return {
        "from_version": from_version.version_number,
        "to_version": to_version.version_number,
        "changes": changes,
        "unmapped_changes": unmapped,
    }


def _json_values_equal(left: object, right: object) -> bool:
    """Compare JSON values without Python's bool/number coercion."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _json_values_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _json_values_equal(left_item, right_item)
            for left_item, right_item in zip(left, right, strict=True)
        )
    return left == right


def _diff_transport_token(key: str, value: object) -> object:
    """Return Orca's exact token for one explicit effective value."""
    if key not in _FILAMENT_TRANSPORT_FIELDS or value is _MISSING_DIFF_VALUE:
        return _NO_TRANSPORT_TOKEN
    if value is None or (
        isinstance(value, list) and len(value) == 1 and value[0] is None
    ):
        return _NO_TRANSPORT_TOKEN

    accepted, projected = project_orca_setting(key, value, "filament")
    if not accepted:
        return _NO_TRANSPORT_TOKEN
    if isinstance(projected, list) and len(projected) == 1:
        return projected[0]
    if isinstance(projected, str):
        return projected
    return _NO_TRANSPORT_TOKEN


def _render_diff_value(value: object) -> str | None:
    if value is _MISSING_DIFF_VALUE:
        return None
    if value is _NO_TRANSPORT_TOKEN:
        return None
    if value is None:
        return "null"
    return str(value)
