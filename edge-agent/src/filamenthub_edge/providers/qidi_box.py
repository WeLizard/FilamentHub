"""QIDI Box slot reader for Moonraker.

Behaviour is pinned to OrcaSlicer's QidiPrinterAgent
(OrcaSlicer/OrcaSlicer a65ae5fe, src/slic3r/Utils/QidiPrinterAgent.cpp:86-216
for slot variables and presence, 218-330 for the filament dictionary,
390-412 for type normalisation). The variable names and the dictionary file
are undocumented firmware details; this module only reads them.

Which slot is loaded into the extruder comes from ``last_load_slot``, kept by
the Box's own macros (qidi-community/Plus4-Wiki,
``customisable_qidibox_firmware/box_macros.cfg``): ``"slotN"``, or
``"slot-1"`` when nothing is loaded.
"""

from __future__ import annotations

import re
from typing import Any

BOX_STEPPER_PREFIX = "box_stepper slot"
SLOTS_PER_BOX = 4
MAX_SLOTS = 16
DICT_PATH = "/server/files/config/officiall_filas_list.cfg"
COLOR_PATTERN = re.compile(r"^[0-9A-F]{6}(?:[0-9A-F]{2})?$")
_TYPE_ORDER = ("PLA", "ABS", "PETG", "TPU", "ASA", "PC", "PVA")


def is_qidi_box(objects: list[Any]) -> bool:
    return any(isinstance(name, str) and name.startswith(BOX_STEPPER_PREFIX) for name in objects)


def query_objects() -> dict[str, list[str] | None]:
    objects: dict[str, list[str] | None] = {"save_variables": ["variables"], "box_extras": None}
    for index in range(MAX_SLOTS):
        objects[f"{BOX_STEPPER_PREFIX}{index}"] = ["runout_button"]
    return objects


def parse_dictionary(text: str) -> tuple[dict[int, str], dict[int, str]]:
    """Return (colors, filaments) from the printer's INI-like dictionary file."""
    colors: dict[int, str] = {}
    filaments: dict[int, str] = {}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            section = line.strip("[]").strip().lower()
            continue
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key, value = key.strip(), value.strip()
        if section == "colordict" and key.isdigit():
            colors[int(key)] = value
        elif section.startswith("fila") and section[4:].isdigit() and key == "filament":
            index = int(section[4:])
            if index > 0:
                filaments[index] = value
    return colors, filaments


def normalize_material(name: str) -> str:
    upper = name.strip().upper()
    for known in _TYPE_ORDER[:5]:
        if known in upper:
            return known
    if "PA" in upper or "NYLON" in upper:
        return "PA"
    for known in _TYPE_ORDER[5:]:
        if known in upper:
            return known
    return upper


def _color(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.strip().lstrip("#").upper()
    if candidate.startswith("0X"):
        candidate = candidate[2:]
    if not COLOR_PATTERN.fullmatch(candidate):
        return None
    return candidate[:6]


def _integer(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _resolved(
    status: dict[str, Any], index: int
) -> tuple[str | None, str | None, str | None]:
    """What the Box itself resolved for a slot: (material, name, colour).

    Newer firmware publishes it in ``box_extras.boxes[N].filament_info[i]``;
    both parts are None when the Box is off or the printer is older.
    """
    extras = status.get("box_extras")
    boxes = extras.get("boxes") if isinstance(extras, dict) else None
    box_index, slot_index = divmod(index, SLOTS_PER_BOX)
    box = boxes[box_index] if isinstance(boxes, list) and box_index < len(boxes) else None
    infos = box.get("filament_info") if isinstance(box, dict) else None
    info = infos[slot_index] if isinstance(infos, list) and slot_index < len(infos) else None
    if not isinstance(info, dict):
        return None, None, None
    material = info.get("filament_type")
    name = info.get("filament_str")
    colors = info.get("color_rgb_str")
    first = colors[0] if isinstance(colors, list) and colors else colors
    material_type = None
    if isinstance(material, str) and material.strip():
        material_type = normalize_material(material)[:80]
    return (
        material_type,
        name.strip()[:80] if isinstance(name, str) and name.strip() else None,
        _color(first) if isinstance(first, str) else None,
    )


def _choice(value: Any) -> int | None:
    """An index into the printer's dictionary, or None for a value that is not one.

    A missing value is the firmware's default 1. Newer firmware stores a
    product code (``"QFA00"``) or a colour list instead: those name nothing in
    the dictionary, and index 1 must not stand in for them.
    """
    if value is None:
        return 1
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def loaded_slot(variables: dict[str, Any]) -> int | None:
    """The slot loaded into the extruder; -1 for none, None when the Box does not say."""
    value = variables.get("last_load_slot")
    if value == "slot-1":
        return -1
    match = re.fullmatch(r"slot(\d{1,2})", value) if isinstance(value, str) else None
    if match is None or int(match.group(1)) >= MAX_SLOTS:
        return None
    return int(match.group(1))


def build_slots(
    status: dict[str, Any],
    colors: dict[int, str],
    filaments: dict[int, str],
) -> list[dict[str, Any]]:
    saved = status.get("save_variables")
    variables = saved.get("variables") if isinstance(saved, dict) else None
    if not isinstance(variables, dict):
        raise ValueError("QIDI Box save_variables are unavailable")
    box_count = max(0, _integer(variables.get("box_count"), 1))
    slot_count = min(box_count * SLOTS_PER_BOX, MAX_SLOTS)
    loaded = loaded_slot(variables)
    slots: list[dict[str, Any]] = []
    for index in range(slot_count):
        stepper = status.get(f"{BOX_STEPPER_PREFIX}{index}")
        runout = stepper.get("runout_button") if isinstance(stepper, dict) else None
        present: bool | None = None
        if runout is not None and not isinstance(runout, bool) and isinstance(runout, int | float):
            # A closed runout button (0) means filament is in the slot.
            present = runout == 0
        slot: dict[str, Any] = {
            "provider_index": index,
            "label": f"Box {index // SLOTS_PER_BOX + 1} slot {index % SLOTS_PER_BOX + 1}",
            "kind": "slot",
            "present": present,
            "spool_identity_known": False,
        }
        if loaded is not None:
            # The one fact that lets a print be charged to a spool.
            slot["active_feed"] = index == loaded
        if present:
            material, name, color = _resolved(status, index)
            if material is None:
                choice = _choice(variables.get(f"filament_slot{index}"))
                name = filaments.get(choice) if choice is not None else None
                name = name.strip()[:80] if isinstance(name, str) and name.strip() else None
                material = normalize_material(name)[:80] if name else None
            if color is None:
                value = variables.get(f"color_slot{index}")
                if isinstance(value, list):
                    color = _color(value[0]) if value and isinstance(value[0], str) else None
                else:
                    choice = _choice(value)
                    color = _color(colors.get(choice)) if choice is not None else None
            if material:
                slot["material"] = material
            if name:
                slot["material_name"] = name
            if color:
                slot["color_hex"] = color
        slots.append(slot)
    return slots
