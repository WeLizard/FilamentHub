"""Remove settings the preset form wrote without the person typing them

Until 2026-12-09 the site's preset form saved its own defaults into every new
filament preset: a 5 mm / 45 mm/s retraction, a 100 % flow and fan, and a
per-material table (volumetric speed, fan range, first-layer and idle
temperatures). In OrcaSlicer a filament preset value overrides the printer and
the parent material profile, so a Bambu A1 printed with a 5 mm retraction
instead of its 0.8 mm and its prints failed (production feedback, 2026-12-08).

For presets created on the site (``source`` NULL or ``user``, not weighted) a value is
removed only when it equals exactly what the form would have written; a value
the person changed stays. Orca then takes it from the printer and the parent
profile again. Every changed preset gets a new version with
``change_source = 'service_fix'``; its author's installation moves to it, so
the plugin delivers the fix, while people pinned to an earlier version keep it.
``downgrade`` restores the previous version of each such preset.

Generated (weighted) presets lose their retraction, a printer property that a
median over everyone's machines cannot give.

Revision ID: preset_form_defaults_fix
Revises: text_review_and_substitutes
"""

import hashlib
import json

import sqlalchemy as sa

from alembic import op

revision = "preset_form_defaults_fix"
down_revision = "text_review_and_substitutes"
branch_labels = None
depends_on = None

SOURCE = "service_fix"

# app.services.preset_version_service._SNAPSHOT_FIELDS at this revision.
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

# The form's per-material table as it was (frontend/src/data/materialDefaults.ts
# before 2026-12-09), frozen here: the live table no longer has these values.
_FORM_TABLE = {
    "ABS": {"fan_speed": 10, "flow_rate": 100, "filament_max_volumetric_speed": 28.6, "fan_min_speed": 10, "fan_max_speed": 80, "overhang_fan_speed": 80, "close_fan_the_first_x_layers": 3, "idle_temperature": 170, "nozzle_temperature_initial_layer": 260},
    "PLA": {"fan_speed": 100, "flow_rate": 100, "filament_max_volumetric_speed": 15, "fan_min_speed": 20, "fan_max_speed": 100, "overhang_fan_speed": 100, "close_fan_the_first_x_layers": 1, "idle_temperature": 150, "nozzle_temperature_initial_layer": 205},
    "PETG": {"fan_speed": 50, "flow_rate": 100, "filament_max_volumetric_speed": 12, "fan_min_speed": 30, "fan_max_speed": 70, "overhang_fan_speed": 70, "close_fan_the_first_x_layers": 2, "idle_temperature": 200, "nozzle_temperature_initial_layer": 235},
    "TPU": {"fan_speed": 0, "flow_rate": 95, "filament_max_volumetric_speed": 5, "fan_min_speed": 0, "fan_max_speed": 0, "overhang_fan_speed": 0, "close_fan_the_first_x_layers": 0, "idle_temperature": 150, "nozzle_temperature_initial_layer": 225},
    "ASA": {"fan_speed": 10, "flow_rate": 100, "filament_max_volumetric_speed": 28.6, "fan_min_speed": 10, "fan_max_speed": 80, "overhang_fan_speed": 80, "close_fan_the_first_x_layers": 3, "idle_temperature": 170, "nozzle_temperature_initial_layer": 260},
    "PA": {"fan_speed": 20, "flow_rate": 95, "filament_max_volumetric_speed": 12, "fan_min_speed": 10, "fan_max_speed": 50, "overhang_fan_speed": 50, "close_fan_the_first_x_layers": 3, "idle_temperature": 200, "nozzle_temperature_initial_layer": 255},
    "PC": {"fan_speed": 0, "flow_rate": 100, "filament_max_volumetric_speed": 10, "fan_min_speed": 0, "fan_max_speed": 20, "overhang_fan_speed": 20, "close_fan_the_first_x_layers": 5, "idle_temperature": 220, "nozzle_temperature_initial_layer": 275},
    "PVA": {"fan_speed": 100, "flow_rate": 100, "filament_max_volumetric_speed": 8, "fan_min_speed": 50, "fan_max_speed": 100, "overhang_fan_speed": 100, "close_fan_the_first_x_layers": 1, "idle_temperature": 150, "nozzle_temperature_initial_layer": 205},
}
# Without a material the form started from these, whatever the material.
_FORM_START = {"flow_rate": 100, "fan_speed": 100}
_FORM_RETRACTION = (5.0, 45.0)
_TABLE_BLOB_KEYS = (
    "filament_max_volumetric_speed",
    "fan_max_speed",
    "overhang_fan_speed",
    "close_fan_the_first_x_layers",
    "idle_temperature",
)


def _number(value):
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).strip().rstrip("%"))
    except ValueError:
        return None


def _same(value, expected) -> bool:
    number = _number(value)
    return number is not None and expected is not None and abs(number - float(expected)) < 1e-9


def _canonical_hash(structured: dict, settings: dict | None) -> str:
    # app.services.preset_version_service._canonical_hash at this revision.
    payload = json.dumps(
        {"structured": structured, "settings": settings or {}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def clean_preset(row: dict, material: str | None) -> tuple[dict, dict | None] | None:
    """New ``(columns, settings)`` for a site-made preset, or None when untouched."""
    columns = {field: row[field] for field in ("flow_rate", "fan_speed", "retraction_length", "retraction_speed")}
    raw = row["orcaslicer_settings"]
    settings = dict(raw) if isinstance(raw, dict) else None
    blob = settings if settings is not None else {}
    table = _FORM_TABLE.get((material or "").strip().upper(), {})
    changed = False

    def drop(key: str) -> None:
        nonlocal changed
        if key in blob:
            del blob[key]
            changed = True

    def clear(column: str) -> None:
        nonlocal changed
        if columns[column] is not None:
            columns[column] = None
            changed = True

    # Retraction: the form's 5 / 45 pair, in the columns and the Orca keys.
    length = columns["retraction_length"]
    speed = columns["retraction_speed"]
    if length is None:
        length = _number(blob.get("filament_retraction_length"))
    if speed is None:
        speed = _number(blob.get("filament_retraction_speed"))
    if _same(length, _FORM_RETRACTION[0]) and _same(speed, _FORM_RETRACTION[1]):
        clear("retraction_length")
        clear("retraction_speed")
        drop("filament_retraction_length")
        drop("filament_retraction_speed")

    # Flow: the start value or the material's table value.
    flow_defaults = {_FORM_START["flow_rate"], table.get("flow_rate", _FORM_START["flow_rate"])}
    flow = columns["flow_rate"]
    if flow is None:
        ratio = _number(blob.get("filament_flow_ratio"))
        flow = None if ratio is None else (ratio * 100 if ratio <= 2 else ratio)
    if flow is not None and any(_same(flow, value) for value in flow_defaults):
        clear("flow_rate")
        drop("filament_flow_ratio")

    # Fan: the start value or the material's table values.
    fan_defaults = {_FORM_START["fan_speed"], table.get("fan_speed"), table.get("fan_min_speed")}
    fan_defaults.discard(None)
    if columns["fan_speed"] is not None and any(_same(columns["fan_speed"], v) for v in fan_defaults):
        clear("fan_speed")
    if "fan_min_speed" in blob and any(_same(blob["fan_min_speed"], v) for v in fan_defaults):
        drop("fan_min_speed")

    for key in _TABLE_BLOB_KEYS:
        if key in blob and _same(blob[key], table.get(key)):
            drop(key)

    # A first-layer temperature from the table that differs from the person's
    # nozzle temperature; without it the first layer prints at that temperature.
    first_layer = table.get("nozzle_temperature_initial_layer")
    nozzle = _number(blob.get("nozzle_temperature"))
    if nozzle is None and row["extruder_temp"] is not None:
        nozzle = float(row["extruder_temp"])
    if (
        "nozzle_temperature_initial_layer" in blob
        and _same(blob["nozzle_temperature_initial_layer"], first_layer)
        and not _same(nozzle, first_layer)
    ):
        drop("nozzle_temperature_initial_layer")

    if not changed:
        return None
    return columns, (blob if settings is not None else None)


def upgrade() -> None:
    bind = op.get_bind()
    # Generated presets no longer carry retraction (a printer property; see
    # weighted_preset_service). They are recomputed from the others, so the
    # downgrade does not bring the old median back.
    bind.execute(
        sa.text(
            "UPDATE presets SET retraction_length = NULL, retraction_speed = NULL, "
            "updated_at = now() WHERE is_weighted "
            "AND (retraction_length IS NOT NULL OR retraction_speed IS NOT NULL)"
        )
    )
    cols = ", ".join(f"p.{field}" for field in _SNAPSHOT_FIELDS)
    rows = bind.execute(
        sa.text(
            f"""
            SELECT p.id, p.user_id, p.filament_id, p.orcaslicer_settings, {cols},
                   f.material_type
            FROM presets p
            LEFT JOIN filaments f ON f.id = p.filament_id
            WHERE (p.source IS NULL OR p.source = 'user') AND NOT COALESCE(p.is_weighted, false)
            ORDER BY p.id
            """
        )
    ).mappings().all()

    for row in rows:
        cleaned = clean_preset(dict(row), row["material_type"])
        if cleaned is None:
            continue
        columns, settings = cleaned
        settings_json = json.dumps(settings) if settings is not None else None
        bind.execute(
            sa.text(
                """
                UPDATE presets
                SET flow_rate = :flow_rate, fan_speed = :fan_speed,
                    retraction_length = :retraction_length,
                    retraction_speed = :retraction_speed,
                    orcaslicer_settings = CAST(:settings AS json),
                    updated_at = now()
                WHERE id = :id
                """
            ),
            {**columns, "settings": settings_json, "id": row["id"]},
        )
        latest = bind.execute(
            sa.text(
                "SELECT id, version_number FROM preset_versions "
                "WHERE preset_id = :id ORDER BY version_number DESC LIMIT 1"
            ),
            {"id": row["id"]},
        ).first()
        structured = {field: row[field] for field in _SNAPSHOT_FIELDS}
        structured.update(columns)
        version_id = bind.execute(
            sa.text(
                """
                INSERT INTO preset_versions
                    (preset_id, version_number, filament_id,
                     snapshot_orcaslicer_settings, snapshot_structured,
                     content_hash, label, change_source, parent_version_id,
                     squash_count, created_at, updated_at)
                VALUES
                    (:preset_id, :number, :filament_id, CAST(:settings AS json),
                     CAST(:structured AS json), :hash, '', :source, :parent,
                     1, now(), now())
                RETURNING id
                """
            ),
            {
                "preset_id": row["id"],
                "number": (latest.version_number + 1) if latest else 1,
                "filament_id": row["filament_id"],
                "settings": settings_json,
                "structured": json.dumps(structured, default=str),
                "hash": _canonical_hash(structured, settings),
                "source": SOURCE,
                "parent": latest.id if latest else None,
            },
        ).scalar_one()
        if row["user_id"] is not None:
            bind.execute(
                sa.text(
                    """
                    UPDATE user_saved_presets
                    SET selected_version_id = :version, seen_version_id = :version
                    WHERE user_id = :user_id AND preset_id = :preset_id
                    """
                ),
                {"version": version_id, "user_id": row["user_id"], "preset_id": row["id"]},
            )


def downgrade() -> None:
    bind = op.get_bind()
    fixes = bind.execute(
        sa.text(
            """
            SELECT v.id, v.preset_id, v.parent_version_id,
                   parent.snapshot_orcaslicer_settings, parent.snapshot_structured
            FROM preset_versions v
            JOIN preset_versions parent ON parent.id = v.parent_version_id
            WHERE v.change_source = :source
            """
        ),
        {"source": SOURCE},
    ).mappings().all()
    for fix in fixes:
        structured = fix["snapshot_structured"] or {}
        if isinstance(structured, str):
            structured = json.loads(structured)
        settings = fix["snapshot_orcaslicer_settings"]
        if settings is not None and not isinstance(settings, str):
            settings = json.dumps(settings)
        bind.execute(
            sa.text(
                """
                UPDATE presets
                SET flow_rate = :flow_rate, fan_speed = :fan_speed,
                    retraction_length = :retraction_length,
                    retraction_speed = :retraction_speed,
                    orcaslicer_settings = CAST(:settings AS json),
                    updated_at = now()
                WHERE id = :id
                """
            ),
            {
                "flow_rate": structured.get("flow_rate"),
                "fan_speed": structured.get("fan_speed"),
                "retraction_length": structured.get("retraction_length"),
                "retraction_speed": structured.get("retraction_speed"),
                "settings": settings,
                "id": fix["preset_id"],
            },
        )
        bind.execute(
            sa.text(
                "UPDATE user_saved_presets SET selected_version_id = :parent, "
                "seen_version_id = :parent WHERE selected_version_id = :id"
            ),
            {"parent": fix["parent_version_id"], "id": fix["id"]},
        )
        bind.execute(sa.text("DELETE FROM preset_versions WHERE id = :id"), {"id": fix["id"]})
