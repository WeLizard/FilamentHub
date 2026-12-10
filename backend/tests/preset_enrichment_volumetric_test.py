"""Draft enrichment replaces placeholders and never invents print settings.

A value an imported Orca profile left out is inherited by Orca from the parent
material and the printer. Enrichment used to write table values for retraction,
flow, fan and volumetric speed instead; a filament preset value overrides the
printer, and a 5 mm retraction broke a Bambu A1's prints (production,
2026-12-08).
"""

from app.models.preset import Preset
from app.services.preset_enrichment_service import enrich_preset
from tests.material_reference_helpers import catalog_says


def _preset(settings: dict, **columns) -> Preset:
    return Preset(id=1, name="Test PLA", active=False, orcaslicer_settings=settings, **columns)


def test_settings_the_profile_left_out_stay_inherited(monkeypatch):
    catalog_says(monkeypatch, PLA=(215.0, 60.0))
    preset = _preset({"filament_type": ["PLA"]}, extruder_temp=200.0, bed_temp=60.0)
    enrich_preset(preset)

    for column in ("retraction_length", "retraction_speed", "flow_rate", "fan_speed"):
        assert getattr(preset, column) is None
    assert "filament_max_volumetric_speed" not in preset.orcaslicer_settings
    # The sync placeholders are replaced by the material's typical temperatures.
    assert (preset.extruder_temp, preset.bed_temp) == (215.0, 60.0)


def test_real_zero_and_real_temperatures_are_kept():
    preset = _preset(
        {"filament_type": ["PLA"], "nozzle_temperature": ["200"], "hot_plate_temp": ["60"]},
        extruder_temp=200.0,
        bed_temp=60.0,
        fan_speed=0,
        retraction_length=0.0,
    )
    enrich_preset(preset)

    assert (preset.extruder_temp, preset.bed_temp) == (200.0, 60.0)
    assert (preset.fan_speed, preset.retraction_length) == (0, 0.0)


def test_unknown_material_is_not_treated_as_pla():
    preset = _preset({}, extruder_temp=200.0, bed_temp=60.0)
    preset.name = "Mystery spool"
    enrich_preset(preset)

    assert (preset.extruder_temp, preset.bed_temp) == (200.0, 60.0)


def test_placeholder_volumetric_is_removed_so_the_parent_applies():
    preset = _preset({"filament_type": ["PLA"], "filament_max_volumetric_speed": ["1"]})
    result = enrich_preset(preset)

    assert "filament_max_volumetric_speed" not in preset.orcaslicer_settings
    assert "filament_max_volumetric_speed" in result["filled_fields"]


def test_realistic_volumetric_preserved_and_enrichment_is_saved():
    original = {"filament_type": ["PLA"], "filament_max_volumetric_speed": ["18"]}
    preset = _preset(original)
    enrich_preset(preset)

    assert preset.orcaslicer_settings["filament_max_volumetric_speed"] == ["18"]
    # A new dict is assigned: the JSON column does not see in-place changes.
    assert preset.orcaslicer_settings is not original
    assert preset.orcaslicer_settings["enrichment"]["material_type"] == "PLA"
