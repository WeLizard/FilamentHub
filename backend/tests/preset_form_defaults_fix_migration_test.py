"""The form-defaults repair removes only what the form wrote by itself.

A wrong removal deletes a setting a person tuned; a missed one leaves a value
that overrides the printer (a 5 mm retraction broke a Bambu A1's prints,
production 2026-12-08).
"""

import importlib.util
from pathlib import Path


def _migration():
    path = Path(__file__).parents[1] / "alembic" / "versions" / "preset_form_defaults_fix.py"
    spec = importlib.util.spec_from_file_location("preset_form_defaults_fix_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(settings: dict, **columns) -> dict:
    row = {
        "flow_rate": 100.0,
        "fan_speed": 50,
        "retraction_length": 5.0,
        "retraction_speed": 45.0,
        "extruder_temp": 260.0,
        "orcaslicer_settings": settings,
    }
    row.update(columns)
    return row


def test_form_values_go_and_the_persons_own_choices_stay():
    # Shape of a real production PETG preset made with the form.
    settings = {
        "nozzle_temperature": ["260"],
        "nozzle_temperature_initial_layer": ["235"],
        "hot_plate_temp": ["80"],
        "idle_temperature": ["200"],
        "filament_flow_ratio": ["1"],
        "filament_max_volumetric_speed": ["12"],
        "filament_retraction_length": ["5"],
        "filament_retraction_speed": ["45"],
        "pressure_advance": ["0.02"],
        "enable_pressure_advance": ["1"],
        "fan_min_speed": ["30"],
        "fan_max_speed": ["70"],
        "close_fan_the_first_x_layers": ["2"],
        "overhang_fan_speed": ["70"],
        "default_filament_colour": ["#FFD900"],
    }
    columns, blob = _migration().clean_preset(_row(settings), "PETG")

    assert columns == {
        "flow_rate": None, "fan_speed": None, "retraction_length": None, "retraction_speed": None,
    }
    assert blob == {
        "nozzle_temperature": ["260"],
        "hot_plate_temp": ["80"],
        # Pressure advance was switched on by the person, not by the form.
        "pressure_advance": ["0.02"],
        "enable_pressure_advance": ["1"],
        "default_filament_colour": ["#FFD900"],
    }


def test_values_a_person_changed_are_left_alone():
    settings = {
        "filament_retraction_length": ["0.6"],
        "filament_retraction_speed": ["45"],
        "filament_flow_ratio": ["0.97"],
        "filament_max_volumetric_speed": ["21"],
        "fan_min_speed": ["40"],
        "nozzle_temperature_initial_layer": ["235"],
        "nozzle_temperature": ["235"],
    }
    row = _row(settings, retraction_length=0.6, flow_rate=97.0, fan_speed=40)

    assert _migration().clean_preset(row, "PETG") is None


def test_tpu_keeps_its_zero_retraction():
    row = _row({}, retraction_length=0.0, retraction_speed=20.0, flow_rate=None, fan_speed=None)

    assert _migration().clean_preset(row, "TPU") is None


def test_retraction_pair_is_removed_for_any_material():
    columns, blob = _migration().clean_preset(
        _row({"filament_retraction_length": ["5"]}, flow_rate=None, fan_speed=None), "PP"
    )

    assert (columns["retraction_length"], columns["retraction_speed"]) == (None, None)
    assert blob == {}
