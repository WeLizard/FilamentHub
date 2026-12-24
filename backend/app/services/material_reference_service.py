"""Typical density and print temperatures of a material type.

Nothing here is written per material. The numbers come from two product
sources, in this order:

1. the material reference (``material_properties``), where an administrator
   may set a value explicitly;
2. the catalog: the median over active filaments whose manufacturer published
   the value. A value counts only when it rests on several filaments from more
   than one brand, so one odd card cannot set it.

A type is looked up from the most specific group to the broadest: the subtype
with its filler (PA6 with glass fibre), the base polymer with that filler, the
subtype, the base polymer, and finally the whole catalog. Fillers change the
density a lot (PA6 1.14, PA6-GF up to 1.35), effects such as Silk or Matte do
not, so only fillers split a group.

The reference is read once and kept for a few minutes. Synchronous callers
(payload builders) read the last loaded copy through ``material_reference()``;
every async entry point that needs it awaits ``load_material_reference(db)``
first.
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.filament import Filament
from app.models.material_property import MaterialProperty
from app.services.material_types import resolve_material_type

logger = logging.getLogger(__name__)

CACHE_SECONDS = 600
MIN_FILAMENTS = 3
MIN_BRANDS = 2

# Used only while the catalog holds no published value at all (an empty
# database). Weight and length conversions and Happy Hare's gate map need a
# number; with any catalog data the catalog median replaces these.
EMPTY_CATALOG_DENSITY_G_CM3 = 1.24
DEFAULT_DIAMETER_MM = 1.75
EMPTY_CATALOG_NOZZLE_C = 210.0
EMPTY_CATALOG_BED_C = 60.0

# Modifiers that describe looks or claims, not what the plastic is filled
# with. Everything else the type resolver calls a modifier is a filler.
_NON_FILLER_MODIFIERS = frozenset(
    {
        "SILK", "ШЕЛК", "GLOW", "MATTE", "MATT", "GLITTER", "SPARKLE", "METALLIC",
        "GALAXY", "RAINBOW", "TRANSLUCENT", "TRANSPARENT", "CLEAR", "RECYCLED",
        "ESD", "FR", "FLAME", "RETARDANT",
    }
)
_FILLED_PERCENT_RE = re.compile(r"^(CF|GF)\d+$")
_RANGE_RE = re.compile(r"(\d{2,3})(?:\s*[-–—]\s*(\d{2,3}))?")


def _fillers(modifiers: Iterable[str]) -> tuple[str, ...]:
    found = set()
    for modifier in modifiers:
        token = _FILLED_PERCENT_RE.sub(r"\1", modifier)
        if token and token not in _NON_FILLER_MODIFIERS:
            found.add(token)
    return tuple(sorted(found))


def _key(code: str, fillers: tuple[str, ...]) -> str:
    return "+".join((code, *fillers)) if fillers else code


def lookup_keys(material_type: str | None) -> list[str]:
    """Groups to try for a material type, most specific first."""
    resolution = resolve_material_type(material_type)
    fillers = _fillers(resolution.modifiers)
    keys: list[str] = []
    for code, filled in (
        (resolution.subtype, True),
        (resolution.base, True),
        (resolution.subtype, False),
        (resolution.base, False),
    ):
        if not code:
            continue
        key = _key(code, fillers if filled else ())
        if key not in keys:
            keys.append(key)
    return keys


def _round_temperature(value: float) -> float:
    """Manufacturers publish temperatures in steps of 5 °C; so does the reference.

    Halves round up (252.5 → 255), not to the even step Python's round() picks.
    """
    return float(5 * math.floor(value / 5 + 0.5))


def _round_optional(value: float | None) -> float | None:
    return None if value is None else _round_temperature(value)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


@dataclass
class _Samples:
    values: list[float] = field(default_factory=list)
    brands: set[int] = field(default_factory=set)

    def add(self, value: float, brand_id: int | None) -> None:
        self.values.append(value)
        if brand_id is not None:
            self.brands.add(brand_id)

    def typical(self) -> float | None:
        if len(self.values) < MIN_FILAMENTS or len(self.brands) < MIN_BRANDS:
            return None
        return _median(self.values)


@dataclass(frozen=True)
class TypicalValue:
    value: float
    low: float | None
    high: float | None
    source: str  # "reference" or "catalog"
    group: str  # the group the value was taken from, e.g. "PA6+GF"


@dataclass(frozen=True)
class TypicalMaterial:
    density: TypicalValue | None
    nozzle: TypicalValue | None
    bed: TypicalValue | None


_FIELDS = ("density", "nozzle", "bed")


@dataclass
class MaterialReference:
    """Typical values per group key, plus the whole catalog as the last group."""

    groups: dict[str, dict[str, TypicalValue]] = field(default_factory=dict)
    overall: dict[str, TypicalValue] = field(default_factory=dict)

    def typical(self, material_type: str | None) -> TypicalMaterial:
        """Values for this type; each field from the most specific group that has it."""
        found: dict[str, TypicalValue | None] = {name: None for name in _FIELDS}
        for key in lookup_keys(material_type):
            values = self.groups.get(key, {})
            for name in _FIELDS:
                if found[name] is None and name in values:
                    found[name] = values[name]
        return TypicalMaterial(**found)

    def density(self, material_type: str | None) -> float:
        """A density to convert length and weight with; never empty."""
        value = self.typical(material_type).density or self.overall.get("density")
        return value.value if value is not None else EMPTY_CATALOG_DENSITY_G_CM3

    def temperatures(self, material_type: str | None) -> tuple[float, float]:
        """Nozzle and bed temperatures for a device that needs numbers (Happy Hare)."""
        typical = self.typical(material_type)
        nozzle = typical.nozzle or self.overall.get("nozzle")
        bed = typical.bed or self.overall.get("bed")
        return (
            nozzle.value if nozzle is not None else EMPTY_CATALOG_NOZZLE_C,
            bed.value if bed is not None else EMPTY_CATALOG_BED_C,
        )

    def listing(self) -> list[tuple[str, TypicalMaterial]]:
        """Every group with a typical density, for clients that list materials."""
        return [
            (key, TypicalMaterial(**{name: values.get(name) for name in _FIELDS}))
            for key, values in sorted(self.groups.items())
            if "density" in values
        ]


def _parse_range(text: str | None) -> tuple[float, float] | None:
    """ "190-220°C" → (190, 220); "200 °C" → (200, 200)."""
    match = _RANGE_RE.search(text or "")
    if match is None:
        return None
    low = float(match.group(1))
    high = float(match.group(2)) if match.group(2) else low
    return (low, high) if low <= high else (high, low)


def _row_groups(material_type: str | None, subtype: str | None, base: str | None) -> list[str]:
    """Groups a filament's published values count towards.

    A filled filament counts only towards filled groups: glass fibre in PA6-GF
    must not pull the typical density of plain PA6 up.
    """
    fillers = _fillers(resolve_material_type(material_type).modifiers)
    keys: list[str] = []
    for code in (subtype, base):
        if code and _key(code, fillers) not in keys:
            keys.append(_key(code, fillers))
    return keys


async def _compute(db: AsyncSession) -> MaterialReference:
    rows = await db.execute(
        select(
            Filament.material_type,
            Filament.material_subtype,
            Filament.base_material_type,
            Filament.brand_id,
            Filament.density,
            Filament.recommended_nozzle_temp_min,
            Filament.recommended_nozzle_temp_max,
            Filament.recommended_bed_temp_min,
            Filament.recommended_bed_temp_max,
        ).where(
            Filament.active.is_(True),
            or_(
                Filament.density.is_not(None),
                Filament.recommended_nozzle_temp_min.is_not(None),
                Filament.recommended_nozzle_temp_max.is_not(None),
                Filament.recommended_bed_temp_min.is_not(None),
                Filament.recommended_bed_temp_max.is_not(None),
            ),
        )
    )
    samples: dict[str, dict[str, _Samples]] = defaultdict(
        lambda: {name: _Samples() for name in ("density", "nozzle", "nozzle_low", "nozzle_high",
                                               "bed", "bed_low", "bed_high")}
    )
    overall = samples["*"]

    def add_range(bucket: dict[str, _Samples], prefix: str, low, high, brand_id) -> None:
        points = [float(v) for v in (low, high) if v is not None and v > 0]
        if not points:
            return
        bucket[prefix].add(sum(points) / len(points), brand_id)
        bucket[f"{prefix}_low"].add(min(points), brand_id)
        bucket[f"{prefix}_high"].add(max(points), brand_id)

    groups_of: dict[tuple[str | None, str | None, str | None], list[str]] = {}
    for (material_type, subtype, base, brand_id, density, n_low, n_high, b_low, b_high) in rows:
        spelling = (material_type, subtype, base)
        if spelling not in groups_of:
            groups_of[spelling] = _row_groups(material_type, subtype, base)
        buckets = [samples[key] for key in groups_of[spelling]] + [overall]
        for bucket in buckets:
            if density is not None and density > 0:
                bucket["density"].add(float(density), brand_id)
            add_range(bucket, "nozzle", n_low, n_high, brand_id)
            add_range(bucket, "bed", b_low, b_high, brand_id)

    def summarize(key: str, bucket: dict[str, _Samples]) -> dict[str, TypicalValue]:
        values: dict[str, TypicalValue] = {}
        density = bucket["density"].typical()
        if density is not None:
            values["density"] = TypicalValue(round(density, 3), None, None, "catalog", key)
        for name in ("nozzle", "bed"):
            middle = bucket[name].typical()
            if middle is not None:
                values[name] = TypicalValue(
                    _round_temperature(middle),
                    _round_optional(bucket[f"{name}_low"].typical()),
                    _round_optional(bucket[f"{name}_high"].typical()),
                    "catalog",
                    key,
                )
        return values

    reference = MaterialReference()
    for key, bucket in samples.items():
        if key == "*":
            continue
        values = summarize(key, bucket)
        if values:
            reference.groups[key] = values
    reference.overall = summarize("*", overall)

    # An administrator's explicit value wins over the catalog median.
    explicit = await db.execute(
        select(
            MaterialProperty.material_type,
            MaterialProperty.density,
            MaterialProperty.print_temp_range,
            MaterialProperty.bed_temp_range,
        ).where(
            or_(
                MaterialProperty.density.is_not(None),
                MaterialProperty.print_temp_range.is_not(None),
                MaterialProperty.bed_temp_range.is_not(None),
            )
        )
    )
    for material_type, density, print_range, bed_range in explicit:
        keys = lookup_keys(material_type)
        if not keys:
            continue
        key = keys[0]
        values = reference.groups.setdefault(key, {})
        if density is not None and density > 0:
            values["density"] = TypicalValue(float(density), None, None, "reference", key)
        for name, text in (("nozzle", print_range), ("bed", bed_range)):
            parsed = _parse_range(text)
            if parsed is not None:
                low, high = parsed
                values[name] = TypicalValue(
                    _round_temperature((low + high) / 2), low, high, "reference", key
                )
    return reference


def filament_geometry(
    filament: Filament | None, reference: MaterialReference
) -> tuple[float, float]:
    """Density and diameter to weigh a length of this filament with."""
    density = (
        filament.density
        if filament is not None and filament.density and filament.density > 0
        else reference.density(filament.material_type if filament is not None else None)
    )
    diameter = (
        filament.diameter
        if filament is not None and filament.diameter and filament.diameter > 0
        else DEFAULT_DIAMETER_MM
    )
    return density, diameter


def weight_from_length(length_mm: float, density: float, diameter_mm: float) -> float:
    radius = diameter_mm / 2.0
    return max(length_mm * math.pi * radius * radius / 1000.0 * density, 0.0)


_reference = MaterialReference()
_loaded_at: float | None = None


async def load_material_reference(db: AsyncSession) -> MaterialReference:
    """The current reference, recomputed when the kept copy is older than a few minutes."""
    global _reference, _loaded_at
    now = time.monotonic()
    if _loaded_at is not None and now - _loaded_at < CACHE_SECONDS:
        return _reference
    try:
        _reference = await _compute(db)
        _loaded_at = now
    except Exception:
        # Keep serving the previous copy: a failed refresh must not break
        # usage accounting or the printer projections that read it.
        logger.warning("Material reference refresh failed", exc_info=True)
    return _reference


def material_reference() -> MaterialReference:
    """The last loaded reference, for synchronous callers."""
    return _reference


def reset_material_reference() -> None:
    """Forget the kept copy (tests, or right after a bulk catalog change)."""
    global _reference, _loaded_at
    _reference = MaterialReference()
    _loaded_at = None
