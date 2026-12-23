"""Tests for preset version history service: dedup, squash, restore, diff."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.preset import Preset, PresetModerationStatus
from app.models.preset_version import PresetVersion, PresetVersionSource
from app.models.user import User
from app.services import preset_version_service as svc


async def _seed(db: AsyncSession) -> tuple[User, Preset]:
    user = User(
        email="pv-test@example.com",
        username="pv_test_user",
        password_hash="not-used",
        active=True,
    )
    db.add(user)
    await db.flush()

    preset = Preset(
        name="Test PLA",
        user_id=user.id,
        extruder_temp=210,
        bed_temp=60,
        orcaslicer_settings={"nozzle_temperature": "210", "filament_flow_ratio": "0.95"},
        moderation_status=PresetModerationStatus.APPROVED,
    )
    db.add(preset)
    await db.commit()
    await db.refresh(user)
    await db.refresh(preset)
    return user, preset


@pytest.mark.asyncio
async def test_first_version_is_v1(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    assert v is not None
    assert v.version_number == 1
    assert v.content_hash


@pytest.mark.asyncio
async def test_dedup_identical_settings_returns_none(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    # No change to orcaslicer_settings -> dedup.
    again = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    assert again is None


@pytest.mark.asyncio
async def test_changed_settings_create_new_version(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    preset.orcaslicer_settings = {"nozzle_temperature": "220", "filament_flow_ratio": "0.95"}
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    assert v2 is not None
    assert v2.version_number == 2


@pytest.mark.asyncio
async def test_structured_field_change_creates_new_version(db_session: AsyncSession):
    # A change to a structured field (extruder_temp) with the settings blob
    # unchanged must still be versioned — the hash covers the effective payload,
    # not just orcaslicer_settings. Previously this was deduped and lost.
    user, preset = await _seed(db_session)
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    preset.extruder_temp = 225  # structured only; orcaslicer_settings untouched
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    assert v2 is not None
    assert v2.version_number == 2


@pytest.mark.asyncio
async def test_orca_sync_squashes_within_window(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v1 = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await db_session.commit()
    assert v1.version_number == 1
    assert v1.squash_count == 1

    # Second orca_sync change within window -> in-place squash, same row.
    preset.orcaslicer_settings = {"nozzle_temperature": "215"}
    v_squashed = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await db_session.commit()
    assert v_squashed.id == v1.id
    assert v_squashed.version_number == 1
    assert v_squashed.squash_count == 2
    assert v_squashed.snapshot_orcaslicer_settings == {"nozzle_temperature": "215"}


@pytest.mark.asyncio
async def test_orca_sync_outside_window_creates_new(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v1 = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await db_session.commit()

    # Force v1 to be old (outside squash window).
    v1.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
    await db_session.commit()

    preset.orcaslicer_settings = {"nozzle_temperature": "215"}
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await db_session.commit()
    assert v2.id != v1.id
    assert v2.version_number == 2


@pytest.mark.asyncio
async def test_labeled_version_not_squashed(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v1 = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await svc.set_label(db_session, v1, "Stable", "good baseline")
    await db_session.commit()

    preset.orcaslicer_settings = {"nozzle_temperature": "215"}
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    await db_session.commit()
    # Labeled v1 is frozen -> new version, not squash.
    assert v2.id != v1.id
    assert v2.version_number == 2


@pytest.mark.asyncio
async def test_web_edit_never_squashes(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    preset.orcaslicer_settings = {"nozzle_temperature": "215"}
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    assert v2.version_number == 2  # explicit edits always separate


@pytest.mark.asyncio
async def test_restore_applies_snapshot_and_creates_version(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v1 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    # Edit to a different state (v2).
    preset.orcaslicer_settings = {"nozzle_temperature": "240"}
    preset.extruder_temp = 240
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    # Restore v1.
    new_v = await svc.restore_version(db_session, preset, v1, user.id)
    await db_session.commit()

    # Preset settings rolled back to v1's snapshot.
    assert preset.orcaslicer_settings == {"nozzle_temperature": "210", "filament_flow_ratio": "0.95"}
    assert preset.extruder_temp == 210
    # A new version recording the restore exists.
    assert new_v.version_number == 3
    assert new_v.change_source == PresetVersionSource.RESTORE
    assert new_v.restored_from_version_id == v1.id


@pytest.mark.asyncio
async def test_diff_is_human_readable(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    v1 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    preset.orcaslicer_settings = {
        "nozzle_temperature": "220",      # mapped, changed
        "filament_flow_ratio": "0.95",    # unchanged
        "some_raw_key": "x",              # unmapped, added
    }
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()

    diff = svc.compute_diff(v1, v2)
    assert diff["from_version"] == 1
    assert diff["to_version"] == 2

    mapped = {c["key"]: c for c in diff["changes"]}
    assert "nozzle_temperature" in mapped
    assert mapped["nozzle_temperature"]["label"] == "Nozzle temperature"
    assert mapped["nozzle_temperature"]["unit"] == "°C"
    assert mapped["nozzle_temperature"]["old"] == "210"
    assert mapped["nozzle_temperature"]["new"] == "220"
    # unchanged field absent
    assert "filament_flow_ratio" not in mapped

    unmapped = {c["key"] for c in diff["unmapped_changes"]}
    assert "some_raw_key" in unmapped


@pytest.mark.asyncio
async def test_diff_normalizes_known_singleton_vectors_without_hiding_shape_drift(
    db_session: AsyncSession,
):
    user, preset = await _seed(db_session)
    preset.orcaslicer_settings = {
        "chamber_temperature": ["35"],
        "filament_density": ["1.24"],
        "enable_pressure_advance": ["1"],
        "filament_end_gcode": ["; filament end gcode\n"],
        "pressure_advance": ["0", "0.02"],
        "chamber_minimal_temperature": ["0"],
        "future_orca_setting": ["same"],
    }
    v1 = await svc.record_version(
        db_session, preset, PresetVersionSource.WEB_EDIT, user.id
    )
    await db_session.commit()

    preset.orcaslicer_settings = {
        "chamber_temperature": 40,
        "filament_density": 1.24,
        "enable_pressure_advance": True,
        "filament_end_gcode": "; filament end gcode\n",
        "pressure_advance": "0",
        "chamber_minimal_temperature": "0",
        "future_orca_setting": "same",
    }
    v2 = await svc.record_version(
        db_session, preset, PresetVersionSource.WEB_EDIT, user.id
    )
    await db_session.commit()

    diff = svc.compute_diff(v1, v2)
    mapped = {change["key"]: change for change in diff["changes"]}
    assert "filament_density" not in mapped
    assert "enable_pressure_advance" not in mapped
    assert "filament_end_gcode" not in mapped
    assert mapped["chamber_temperature"]["old"] == "35"
    assert mapped["chamber_temperature"]["new"] == "40"
    assert mapped["pressure_advance"]["old"] == "['0', '0.02']"
    assert mapped["pressure_advance"]["new"] == "0"
    assert mapped["chamber_minimal_temperature"]["old"] == "['0']"
    assert mapped["chamber_minimal_temperature"]["new"] == "0"

    unmapped = {change["key"]: change for change in diff["unmapped_changes"]}
    assert unmapped["future_orca_setting"]["old"] == "['same']"
    assert unmapped["future_orca_setting"]["new"] == "same"


@pytest.mark.asyncio
async def test_diff_preserves_missing_null_and_nil_shape_drift(
    db_session: AsyncSession,
):
    user, preset = await _seed(db_session)
    preset.orcaslicer_settings = {
        "filament_density": None,
        "fan_min_speed": "nil",
        "cool_plate_temp": None,
    }
    v1 = await svc.record_version(
        db_session, preset, PresetVersionSource.WEB_EDIT, user.id
    )
    await db_session.commit()

    preset.orcaslicer_settings = {
        "chamber_temperature": [None],
        "cool_plate_temp": [None],
    }
    v2 = await svc.record_version(
        db_session, preset, PresetVersionSource.WEB_EDIT, user.id
    )
    await db_session.commit()

    diff = svc.compute_diff(v1, v2)
    mapped = {change["key"]: change for change in diff["changes"]}
    assert mapped["chamber_temperature"]["old"] is None
    assert mapped["chamber_temperature"]["new"] == "[None]"
    assert mapped["filament_density"]["old"] == "null"
    assert mapped["filament_density"]["new"] is None
    assert mapped["fan_min_speed"]["old"] == "nil"
    assert mapped["fan_min_speed"]["new"] is None
    assert mapped["cool_plate_temp"]["old"] == "null"
    assert mapped["cool_plate_temp"]["new"] == "[None]"


@pytest.mark.parametrize(
    ("old_value", "new_value"),
    [
        (True, 1),
        (
            {"nested": [True, {"enabled": False}]},
            {"nested": [1, {"enabled": 0}]},
        ),
        ([True, False], [1, 0]),
    ],
)
def test_diff_distinguishes_json_booleans_from_numbers(old_value, new_value):
    from_version = PresetVersion(
        version_number=1,
        snapshot_orcaslicer_settings={"future_orca_setting": old_value},
    )
    to_version = PresetVersion(
        version_number=2,
        snapshot_orcaslicer_settings={"future_orca_setting": new_value},
    )

    diff = svc.compute_diff(from_version, to_version)

    assert [change["key"] for change in diff["unmapped_changes"]] == [
        "future_orca_setting"
    ]


def test_diff_ignores_recursively_equal_json_values():
    from_version = PresetVersion(
        version_number=1,
        snapshot_orcaslicer_settings={
            "future_orca_setting": {
                "enabled": True,
                "values": [1, None, {"mode": "same"}],
            }
        },
    )
    to_version = PresetVersion(
        version_number=2,
        snapshot_orcaslicer_settings={
            "future_orca_setting": {
                "values": [1, None, {"mode": "same"}],
                "enabled": True,
            }
        },
    )

    diff = svc.compute_diff(from_version, to_version)

    assert diff["changes"] == []
    assert diff["unmapped_changes"] == []


@pytest.mark.asyncio
async def test_list_labeled_only_filter(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await db_session.commit()
    preset.orcaslicer_settings = {"nozzle_temperature": "220"}
    v2 = await svc.record_version(db_session, preset, PresetVersionSource.WEB_EDIT, user.id)
    await svc.set_label(db_session, v2, "Tuned", None)
    await db_session.commit()

    all_versions, total_all = await svc.list_versions(db_session, preset.id, labeled_only=False)
    assert total_all == 2

    labeled, total_labeled = await svc.list_versions(db_session, preset.id, labeled_only=True)
    assert total_labeled == 1
    assert labeled[0].id == v2.id


@pytest.mark.asyncio
async def test_orca_sync_keeps_a_version_used_as_a_colour_template(db_session: AsyncSession):
    user, preset = await _seed(db_session)
    snapshot = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    assert snapshot is not None
    old_settings = snapshot.snapshot_orcaslicer_settings
    db_session.add(Preset(
        user_id=user.id, name="Version stays frozen (Blue)", extruder_temp=215, bed_temp=60,
        derived_from_preset_id=preset.id, derived_from_version_id=snapshot.id,
    ))
    await db_session.flush()

    preset.orcaslicer_settings = {"nozzle_temperature": "227"}
    updated = await svc.record_version(db_session, preset, PresetVersionSource.ORCA_SYNC, user.id)
    assert updated is not None and updated.id != snapshot.id
    assert updated.snapshot_orcaslicer_settings == preset.orcaslicer_settings
    assert snapshot.snapshot_orcaslicer_settings == old_settings


@pytest.mark.asyncio
async def test_naming_a_version_answers_with_the_saved_name(
    auth_client: AsyncClient, auth_user: User, db_session: AsyncSession
):
    """The name was stored, but the person saw a server error and typed it again."""
    _author, preset = await _seed(db_session)
    preset.user_id = auth_user.id
    version = await svc.record_version(
        db_session, preset, PresetVersionSource.WEB_EDIT, auth_user.id
    )
    await db_session.commit()

    answer = await auth_client.patch(
        f"/api/v1/presets/{preset.id}/versions/{version.id}",
        json={"label": "Stable", "label_description": None},
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["label"] == "Stable"
    assert answer.json()["created_by"]["id"] == auth_user.id
