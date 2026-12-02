"""Bambu Lab RFID: MIFARE Classic 1K filament tag decoded on the server.

Bambu Lab spools carry a 13.56 MHz MIFARE Classic 1K tag whose sector keys
derive deterministically from the 4-byte UID via HKDF-SHA256. The Edge reader
authenticates and reads sectors 0..4 (blocks 0..19, 320 bytes) or a full 1024-byte
dump and submits the raw bytes here.

Block layout (16 bytes per block, little-endian integers/floats):
  Block 1 (0x10): [0:8] material_variant_id (ASCII), [8:16] material_id (ASCII)
  Block 2 (0x20): [0:16] filament_type (ASCII, e.g. "PLA", "PETG", "ABS")
  Block 4 (0x40): [0:16] detailed_filament_type (ASCII, e.g. "PLA Basic")
  Block 5 (0x50): [0:4] color RGBA, [4:6] spool_weight (g, u16),
                  [8:12] filament_diameter (mm, f32)
  Block 6 (0x60): [0:2] drying_temp, [2:4] drying_time, [4:6] bed_temp_type,
                  [6:8] bed_temp (C, u16), [8:10] max_hotend_temp (C, u16),
                  [10:12] min_hotend_temp (C, u16)
"""

from __future__ import annotations

import math
import re
import struct

FORMAT = "bambu_rfid"

_BLOCK_SIZE = 16
_MIN_BLOCKS = 7  # Blocks 0..6 cover identity, material, colour, weight and temps.
_ASCII_FIELD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./+-]{0,15}$")
_BAMBU_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,7}$")


def _block(contents: bytes, index: int) -> bytes:
    start = index * _BLOCK_SIZE
    return contents[start : start + _BLOCK_SIZE]


def _ascii(raw: bytes) -> str | None:
    stripped = raw.split(b"\x00", 1)[0].strip()
    if not stripped:
        return None
    try:
        text = stripped.decode("ascii")
    except UnicodeDecodeError:
        return None
    text = " ".join(text.split())
    return text if _ASCII_FIELD.fullmatch(text) else None


def _bambu_code(raw: bytes) -> str | None:
    text = _ascii(raw)
    return text if text and _BAMBU_ID.fullmatch(text) else None


def _midpoint(low: int | None, high: int | None) -> int | None:
    if low is not None and high is not None:
        return math.floor((low + high) / 2 + 0.5) if low <= high else None
    return low if low is not None else high


def decode(contents: bytes, uid: bytes | None = None) -> dict:
    """Decode a Bambu Lab MIFARE Classic 1K dump into ``DecodedTag`` fields."""
    del uid  # Sector decryption already happened on the reader.
    if len(contents) < _MIN_BLOCKS * _BLOCK_SIZE:
        raise ValueError("Bambu RFID dump is too short")

    block1 = _block(contents, 1)
    block2 = _block(contents, 2)
    block4 = _block(contents, 4)
    block5 = _block(contents, 5)
    block6 = _block(contents, 6)

    variant_id = _bambu_code(block1[0:8])
    material_id = _bambu_code(block1[8:16])
    filament_type = _ascii(block2)
    if not filament_type or (not variant_id and not material_id):
        raise ValueError("not a Bambu Lab filament tag")

    detailed_type = _ascii(block4)
    r, g, b, a = block5[0], block5[1], block5[2], block5[3]
    color_hex: str | None = None
    if not (r == 0 and g == 0 and b == 0 and a == 0):
        color_hex = f"{r:02X}{g:02X}{b:02X}" if a == 0xFF else f"{r:02X}{g:02X}{b:02X}{a:02X}"

    weight_raw = struct.unpack_from("<H", block5, 4)[0]
    weight = float(weight_raw) if 50 <= weight_raw <= 10_000 else None

    diameter_raw = struct.unpack_from("<f", block5, 8)[0]
    diameter = round(float(diameter_raw), 2) if math.isfinite(diameter_raw) and 1.0 <= diameter_raw <= 4.0 else None

    bed_raw = struct.unpack_from("<H", block6, 6)[0]
    max_hotend_raw = struct.unpack_from("<H", block6, 8)[0]
    min_hotend_raw = struct.unpack_from("<H", block6, 10)[0]

    bed_temp = int(bed_raw) if 1 <= bed_raw <= 200 else None
    min_hotend = int(min_hotend_raw) if 100 <= min_hotend_raw <= 450 else None
    max_hotend = int(max_hotend_raw) if 100 <= max_hotend_raw <= 450 else None
    extruder_temp = _midpoint(min_hotend, max_hotend)

    fields = {
        "material_class": "FFF",
        "material": filament_type.upper(),
        "name": detailed_type or filament_type,
        "vendor_name": "Bambu Lab",
        "article_number": variant_id or material_id,
        "color_hex": color_hex,
        "diameter": diameter,
        "weight": weight,
        "initial_weight": weight,
        "extruder_temp": extruder_temp,
        "bed_temp": bed_temp,
    }
    return {key: value for key, value in fields.items() if value is not None}
