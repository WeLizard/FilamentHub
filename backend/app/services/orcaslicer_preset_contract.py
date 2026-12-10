"""Pure helpers for the FilamentHub/OrcaSlicer filament-preset contract."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from math import isfinite
from typing import Any

ORCA_INVALID_PRESET_NAME_CHARS = frozenset('<>[]:/\\|?*"')

# Settings a person explicitly set by hand for this preset over the filament card value.
MANUAL_OVERRIDES_KEY = "fhub_manual_overrides"
MANUALLY_OVERRIDABLE_KEYS = frozenset({"filament_density"})

# Temperatures the Orca profile left to its parent. The two temperature columns
# are required, so the sync stores a stand-in there and records it under this
# key ({column: stand-in}); the export leaves such a column out and Orca takes
# the parent's value. A column that no longer holds its recorded stand-in, or a
# temperature the settings carry themselves, is the preset's own value.
INHERITED_TEMPERATURES_KEY = "fhub_inherited_temperatures"
# What the sync stores in a required column when the profile has no temperature.
TEMPERATURE_PLACEHOLDERS = {"extruder_temp": 200.0, "bed_temp": 60.0}
# Orca keys that carry a temperature of the profile's own for each column.
ORCA_TEMPERATURE_KEYS = {
    "extruder_temp": ("nozzle_temperature", "nozzle_temperature_initial_layer"),
    "bed_temp": (
        "bed_temperature",
        "hot_plate_temp",
        "textured_plate_temp",
        "cool_plate_temp",
        "eng_plate_temp",
        "supertack_plate_temp",
        "textured_cool_plate_temp",
    ),
}

_ORCA_NUMERIC_RANGES = {
    "nozzle_temperature": (0, 1500),
    "nozzle_temperature_initial_layer": (0, 1500),
    "bed_temperature": (0, 300),
    "bed_temperature_initial_layer": (0, 300),
    "hot_plate_temp": (0, 300),
    "hot_plate_temp_initial_layer": (0, 300),
    "cool_plate_temp": (0, 300),
    "cool_plate_temp_initial_layer": (0, 300),
    "eng_plate_temp": (0, 300),
    "eng_plate_temp_initial_layer": (0, 300),
    "textured_plate_temp": (0, 300),
    "textured_plate_temp_initial_layer": (0, 300),
    "supertack_plate_temp": (0, 300),
    "supertack_plate_temp_initial_layer": (0, 300),
    "textured_cool_plate_temp": (0, 300),
    "textured_cool_plate_temp_initial_layer": (0, 300),
    "customized_plate_temp": (0, 300),
    "customized_plate_temp_initial_layer": (0, 300),
    "epoxy_resin_plate_temp": (0, 300),
    "epoxy_resin_plate_temp_initial_layer": (0, 300),
    "filament_dev_chamber_drying_bed_temperature": (0, 300),
    "fan_min_speed": (0, 100),
}

_ORCA_BOUNDED_NONNEGATIVE_RANGES = {
    "fan_max_speed": 1000,
    "filament_retraction_length": 20,
    "filament_retraction_speed": 200,
}

_ORCA_VARIANT_SENTINEL_KEYS = {
    key
    for key in _ORCA_NUMERIC_RANGES
    if "plate_temp" in key or key.startswith("bed_temperature")
}


def is_valid_orca_preset_name(name: str) -> bool:
    """Return whether OrcaSlicer's native save dialog accepts ``name``."""
    normalized = name.strip()
    return bool(normalized) and not any(
        char in ORCA_INVALID_PRESET_NAME_CHARS or ord(char) < 32
        for char in normalized
    )


def is_allowed_orca_preset_name(name: str, existing_name: str | None = None) -> bool:
    """Allow an unchanged legacy name while rejecting newly introduced ones."""
    return name == existing_name or is_valid_orca_preset_name(name)


def format_orca_number(value: int | float | Decimal) -> str:
    """Serialize a numeric option without discarding meaningful precision."""
    decimal_value = Decimal(str(value))
    rendered = format(decimal_value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def format_orca_flow_ratio(flow_rate_percent: int | float | Decimal) -> str:
    return format_orca_number(Decimal(str(flow_rate_percent)) / Decimal("100"))


def _numeric_values(settings: Mapping[str, Any], key: str) -> list[float]:
    raw = settings.get(key)
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    parsed: list[float] = []
    for item in values:
        items = item.split(",") if isinstance(item, str) and "," in item else [item]
        for value_item in items:
            _append_numeric_value(parsed, value_item, key)
    return parsed


def _append_numeric_value(parsed: list[float], item: Any, key: str) -> None:
    """Read one scalar while leaving the original Orca settings untouched."""
    if item is None:
        return
    if isinstance(item, str):
        normalized = item.strip().lower()
        if normalized in {"", "nil"} or (
            normalized == "v" and key in _ORCA_VARIANT_SENTINEL_KEYS
        ):
            return
    if isinstance(item, bool):
        raise ValueError(f"OrcaSlicer setting {key} contains a non-numeric value")
    try:
        value = float(item)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"OrcaSlicer setting {key} contains a non-numeric value") from exc
    if not isfinite(value):
        raise ValueError(f"OrcaSlicer setting {key} contains a non-finite value")
    parsed.append(value)


def manual_overrides(settings: Mapping[str, Any] | None) -> frozenset[str]:
    """Keys the preset deliberately sets over the filament card; tolerant of malformed data."""
    raw = settings.get(MANUAL_OVERRIDES_KEY) if isinstance(settings, Mapping) else None
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(key for key in raw if key in MANUALLY_OVERRIDABLE_KEYS)


def inherited_temperatures(settings: Mapping[str, Any] | None) -> dict[str, float]:
    """Recorded stand-ins by column; tolerant of malformed data."""
    raw = settings.get(INHERITED_TEMPERATURES_KEY) if isinstance(settings, Mapping) else None
    if not isinstance(raw, Mapping):
        return {}
    return {
        field: float(value)
        for field, value in raw.items()
        if field in TEMPERATURE_PLACEHOLDERS
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    }


def with_inherited_temperatures(
    settings: Mapping[str, Any] | None,
    stand_ins: Mapping[str, float],
) -> dict[str, Any]:
    """Copy of ``settings`` whose record holds exactly ``stand_ins``."""
    result = dict(settings or {})
    if stand_ins:
        result[INHERITED_TEMPERATURES_KEY] = {
            field: float(value) for field, value in sorted(stand_ins.items())
        }
    else:
        result.pop(INHERITED_TEMPERATURES_KEY, None)
    return result


def forget_inherited_temperatures(
    settings: Mapping[str, Any] | None,
    fields: Iterable[str],
) -> dict[str, Any]:
    """Copy of ``settings`` in which ``fields`` are the preset's own temperatures."""
    known = set(fields)
    return with_inherited_temperatures(
        settings,
        {
            field: value
            for field, value in inherited_temperatures(settings).items()
            if field not in known
        },
    )


def has_own_temperature(settings: Mapping[str, Any] | None, field: str) -> bool:
    """The Orca settings carry this temperature themselves."""
    if not isinstance(settings, Mapping):
        return False
    return any(settings.get(key) for key in ORCA_TEMPERATURE_KEYS.get(field, ()))


def came_from_orca(import_evidence: Any, settings: Mapping[str, Any] | None) -> bool:
    """The preset was imported from OrcaSlicer rather than made on the site."""
    return isinstance(import_evidence, Mapping) or bool(
        isinstance(settings, Mapping) and settings.get("fhub_draft_id")
    )


def is_inherited_temperature(
    field: str,
    value: float | None,
    settings: Mapping[str, Any] | None,
    *,
    imported: bool,
) -> bool:
    """The column holds a stand-in, not a temperature anyone set for this preset.

    ``imported`` says the preset came from OrcaSlicer: rows synced before the
    record existed are recognised by the bare sync placeholder or by the
    enrichment note that replaced it with a typical value, and only there,
    because a preset made on the site may well print at exactly 200 / 60 °C.
    """
    if value is None:
        return True
    if field not in TEMPERATURE_PLACEHOLDERS or has_own_temperature(settings, field):
        return False
    if isinstance(settings, Mapping) and INHERITED_TEMPERATURES_KEY in settings:
        return inherited_temperatures(settings).get(field) == float(value)
    if not imported:
        return False
    if float(value) == TEMPERATURE_PLACEHOLDERS[field]:
        return True
    enrichment = settings.get("enrichment") if isinstance(settings, Mapping) else None
    filled = enrichment.get("filled_fields") if isinstance(enrichment, Mapping) else None
    return isinstance(filled, list) and field in filled


def validate_orca_filament_settings(settings: Mapping[str, Any] | None) -> None:
    """Validate every numeric entry that FH maps into structured columns."""
    if settings is None:
        return
    if not isinstance(settings, Mapping):
        raise ValueError("OrcaSlicer settings must be an object")

    overrides = settings.get(MANUAL_OVERRIDES_KEY)
    if overrides is not None and (
        not isinstance(overrides, list)
        or any(key not in MANUALLY_OVERRIDABLE_KEYS for key in overrides)
    ):
        raise ValueError(f"OrcaSlicer setting {MANUAL_OVERRIDES_KEY} is malformed")

    for key, (minimum, maximum) in _ORCA_NUMERIC_RANGES.items():
        if key not in settings:
            continue
        for value in _numeric_values(settings, key):
            if not minimum <= value <= maximum:
                raise ValueError(
                    f"OrcaSlicer setting {key}={value} is outside {minimum}..{maximum}"
                )

    for key, maximum in _ORCA_BOUNDED_NONNEGATIVE_RANGES.items():
        if key not in settings:
            continue
        for value in _numeric_values(settings, key):
            if not 0 <= value <= maximum:
                raise ValueError(
                    f"OrcaSlicer setting {key}={value} is outside 0..{maximum}"
                )

    if "filament_flow_ratio" in settings:
        for value in _numeric_values(settings, "filament_flow_ratio"):
            if not 0 < value <= 2:
                raise ValueError(
                    f"OrcaSlicer setting filament_flow_ratio={value} must be greater than 0 and at most 2"
                )


def extract_structured_filament_values(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """Extract the structured FH projection after validating the complete raw vectors."""
    settings = settings or {}
    validate_orca_filament_settings(settings)

    def first(keys: tuple[str, ...]) -> float | None:
        for key in keys:
            values = _numeric_values(settings, key)
            if values:
                return values[0]
        return None

    result: dict[str, Any] = {}
    extruder_temp = first(("nozzle_temperature", "nozzle_temperature_initial_layer"))
    if extruder_temp is not None:
        result["extruder_temp"] = extruder_temp

    # Orca's own plates come before keys Orca no longer reads, and 0 marks a
    # plate the filament does not support, so it is never the main temperature.
    bed_candidates = [
        values[0]
        for key in (
            "hot_plate_temp",
            "textured_plate_temp",
            "cool_plate_temp",
            "eng_plate_temp",
            "supertack_plate_temp",
            "textured_cool_plate_temp",
            "bed_temperature",
            "customized_plate_temp",
            "epoxy_resin_plate_temp",
        )
        if (values := _numeric_values(settings, key))
    ]
    bed_temp = next((value for value in bed_candidates if value > 0), None)
    if bed_temp is None and bed_candidates:
        bed_temp = bed_candidates[0]
    if bed_temp is not None:
        result["bed_temp"] = bed_temp

    flow_ratio = first(("filament_flow_ratio",))
    if flow_ratio is not None:
        result["flow_rate"] = round(flow_ratio * 100, 6)
    elif "filament_flow_ratio" in settings:
        result["flow_rate"] = None

    # The FilamentHub fan speed is Orca's minimum fan speed and is exported
    # back as it. A profile that sets only the maximum leaves the minimum to
    # its parent; reading the maximum here would export it as the minimum.
    fan = first(("fan_min_speed",))
    if fan is not None:
        if not fan.is_integer():
            raise ValueError("OrcaSlicer fan speed must be an integer")
        # Some profiles shipped with Orca contain legacy fan_max_speed values
        # above the current 0..100 UI range. Preserve them in raw settings but
        # do not force them into FilamentHub's percentage projection.
        if fan <= 100:
            result["fan_speed"] = int(fan)
    elif "fan_min_speed" in settings:
        result["fan_speed"] = None

    retraction_length = first(("filament_retraction_length",))
    if retraction_length is not None:
        result["retraction_length"] = retraction_length
    elif "filament_retraction_length" in settings:
        result["retraction_length"] = None

    retraction_speed = first(("filament_retraction_speed",))
    if retraction_speed is not None:
        result["retraction_speed"] = retraction_speed
    elif "filament_retraction_speed" in settings:
        result["retraction_speed"] = None

    return result


def apply_structured_filament_updates(
    source: Mapping[str, Any] | None,
    changes: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply explicit structured PATCH fields to the raw Orca settings blob.

    The raw blob remains authoritative for untouched options. Explicit
    structured fields win over conflicting raw values in the same request.
    """
    settings = dict(source or {})

    if "extruder_temp" in changes and changes["extruder_temp"] is not None:
        value = [format_orca_number(changes["extruder_temp"])]
        settings["nozzle_temperature"] = value
        settings["nozzle_temperature_initial_layer"] = value.copy()

    if "bed_temp" in changes and changes["bed_temp"] is not None:
        value = [format_orca_number(changes["bed_temp"])]
        # The single bed temperature means the standard PEI plates; other
        # plates keep their own value or the parent's (0 = not printable there).
        for key in (
            "bed_temperature",
            "bed_temperature_initial_layer",
            "hot_plate_temp",
            "hot_plate_temp_initial_layer",
            "textured_plate_temp",
            "textured_plate_temp_initial_layer",
        ):
            settings[key] = value.copy()

    if "flow_rate" in changes:
        if changes["flow_rate"] is None:
            settings.pop("filament_flow_ratio", None)
        else:
            settings["filament_flow_ratio"] = [format_orca_flow_ratio(changes["flow_rate"])]

    if "fan_speed" in changes:
        if changes["fan_speed"] is None:
            settings.pop("fan_min_speed", None)
        else:
            settings["fan_min_speed"] = [format_orca_number(changes["fan_speed"])]

    if "retraction_length" in changes:
        if changes["retraction_length"] is None:
            settings.pop("filament_retraction_length", None)
        else:
            settings["filament_retraction_length"] = [format_orca_number(changes["retraction_length"])]

    if "retraction_speed" in changes:
        if changes["retraction_speed"] is None:
            settings.pop("filament_retraction_speed", None)
        else:
            settings["filament_retraction_speed"] = [format_orca_number(changes["retraction_speed"])]

    return forget_inherited_temperatures(
        settings,
        (
            field
            for field in TEMPERATURE_PLACEHOLDERS
            if changes.get(field) is not None
        ),
    )
