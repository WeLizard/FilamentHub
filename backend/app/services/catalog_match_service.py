"""Which catalogue filament a spool described in somebody's own words is.

A description comes from an import file or from another program: a brand, a
material, a name and a colour, written the way that person writes them. The
wrong filament is worse than none, because its presets and its colour would be
taken for the real ones. So a filament is ``certain`` only when nothing in
either description is left unexplained by the other, and it is offered as a
guess only when one of them merely says less.

A link that already exists is judged more softly than a new one: it is
questioned only when the two cannot be one product.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.brand import Brand
from app.models.filament import Filament
from app.schemas.spool import SpoolManagerFilamentMatch
from app.services.filament_identity import (
    COLOR_TOKENS,
    MATCH_COLOR_DISTANCE,
    brand_key,
    color_distance,
    plain_hex,
    tokenize,
)
from app.services.material_types import resolve_material_type

# "Spool 12", "4348" and a machine-made id name a spool, not a product.
_UNNAMED_RE = re.compile(r"^\s*(?:spool|катушка)?\s*[-#№]?\s*\d+\s*$", re.IGNORECASE)
_MACHINE_ID_RE = re.compile(r"^\s*[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\s*$", re.IGNORECASE)
_NUMBERING_RE = re.compile(r"\s+[-–—#№]\s*\d+\s*$")
_SIZE_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:mm|мм|kg|кг|g|гр?)\b", re.IGNORECASE)
# "PLA+/Pro" is one class of materials in several programs.
_PLUS_CLASS_RE = re.compile(r"\+\s*/\s*pro\b", re.IGNORECASE)
_SAYS_NOTHING = frozenset({"rfid", "filament", "филамент", "пластик"})
_LARGEST_DIAMETER_DIFFERENCE_MM = 0.3
# A colour picker, a photo or a translucent plastic explains less than this.
_OTHER_COLOR_DISTANCE = 2 * MATCH_COLOR_DISTANCE
_SHADES = frozenset({"light", "dark"})
# People write "PLA+" as "PLA" and back.
_LOOSELY_USED = frozenset({"plus", "pro"})


@dataclass(frozen=True, slots=True)
class SpoolDescription:
    vendor: str | None
    material: str | None
    name: str | None
    color_name: str | None
    color_hex: str | None
    diameter_mm: float | None = None


@dataclass(frozen=True, slots=True)
class CatalogMatch:
    filament: Filament
    certain: bool


@dataclass(frozen=True, slots=True)
class CatalogDoubt:
    """A filament a spool is linked to and cannot be; ``better`` is the right one."""

    linked: Filament
    better: Filament | None


@dataclass(frozen=True, slots=True)
class _Words:
    product: frozenset[str]
    # The product words of the name and the material, without the colour field.
    named: frozenset[str]
    colors: frozenset[str]
    color_name: str
    color_hex: str | None
    diameter_mm: float | None


def _words(
    brand: str | None,
    texts: Iterable[str | None],
    color_name: str | None,
    color_hex: str | None,
    diameter_mm: float | None,
) -> _Words:
    ignored = {*tokenize(brand), brand_key(brand), *_SAYS_NOTHING}
    named = {token for text in texts for token in tokenize(text)} - ignored
    found = (named | set(tokenize(color_name))) - ignored
    return _Words(
        product=frozenset(found - COLOR_TOKENS),
        named=frozenset(named - COLOR_TOKENS),
        colors=frozenset(found & COLOR_TOKENS),
        color_name=" ".join(tokenize(color_name)),
        color_hex=color_hex,
        diameter_mm=diameter_mm,
    )


def _spool_words(spool: SpoolDescription) -> _Words:
    name = spool.name or ""
    unnamed = _UNNAMED_RE.match(name) or _MACHINE_ID_RE.match(name)
    name = "" if unnamed else _SIZE_RE.sub(" ", _NUMBERING_RE.sub("", name))
    return _words(
        spool.vendor, (_PLUS_CLASS_RE.sub("+", spool.material or ""), name), spool.color_name, spool.color_hex, spool.diameter_mm
    )


def catalog_filament_info(filament: Filament) -> SpoolManagerFilamentMatch:
    return SpoolManagerFilamentMatch(
        id=filament.id,
        name=filament.name,
        brand_name=filament.brand.name,
        material_type=filament.material_type,
        color_name=filament.color_name,
        color_hex=filament.color_hex,
    )


def description_key(spool: SpoolDescription) -> tuple:
    """Equal for spools whose descriptions differ only in numbering or wording."""
    words = _spool_words(spool)
    return brand_key(spool.vendor), words.product, words.colors, plain_hex(spool.color_hex)


def spool_title(spool: SpoolDescription) -> str | None:
    """The name a person gave, without the number that tells equal spools apart."""
    name = (spool.name or "").strip()
    if _MACHINE_ID_RE.match(name):
        return None
    return name if _UNNAMED_RE.match(name) else _NUMBERING_RE.sub("", name) or None


def _filament_words(filament: Filament) -> _Words:
    return _words(
        filament.brand.name,
        (filament.material_type, _SIZE_RE.sub(" ", filament.name)),
        filament.color_name,
        filament.color_hex,
        filament.diameter,
    )


def _compare(spool: _Words, filament: _Words) -> bool | None:
    """True when both describe one product, None when it may be, False when not."""
    if (
        spool.diameter_mm
        and filament.diameter_mm
        and abs(spool.diameter_mm - filament.diameter_mm) > _LARGEST_DIAMETER_DIFFERENCE_MM
    ):
        return False
    if spool.product - filament.product:
        # "PLA Silk" is not "PLA", and "Sky Blue" is not "Blue".
        return False
    unsaid = filament.product - spool.product
    same_color_name = spool.color_name != "" and spool.color_name == filament.color_name
    distance = color_distance(spool.color_hex, filament.color_hex)
    near = None if distance is None else distance <= MATCH_COLOR_DISTANCE
    if spool.colors and filament.colors:
        if spool.colors != filament.colors or unsaid & set(filament.color_name.split()):
            return False
        if near is False and not same_color_name:
            return False
        return None if unsaid or near is False else True
    if same_color_name:
        return None if unsaid or near is False else True
    if near is None:
        # Nothing to compare the colours by: at best the product is the same.
        return None if spool.colors and not unsaid else False
    if near:
        return True if not unsaid else None if distance == 0 else False
    return False


def _other_material(first: str | None, second: str | None) -> bool:
    bases = {resolve_material_type(value).base for value in (first, second)}
    return None not in bases and len(bases) == 2


def _other_color(spool: _Words, filament: _Words) -> bool:
    said, known = spool.colors - _SHADES, filament.colors - _SHADES
    if said & known:
        return False
    distance = color_distance(spool.color_hex, filament.color_hex)
    if distance is None:
        return bool(said and known)
    return distance > _OTHER_COLOR_DISTANCE


def _other_line(spool: _Words, filament: _Words) -> bool:
    """Each names a product line the other does not: "High Speed" and "Glow"."""

    def telling(words: frozenset[str]) -> set[bool]:
        # Words in different alphabets may well be one word, so they are only
        # compared with words of their own.
        return {
            word.isascii() for word in words - _LOOSELY_USED if not word[0].isdigit()
        }

    return bool(
        telling(spool.named - filament.product)
        & telling(filament.named - set(filament.color_name.split()) - spool.product)
    )


class CatalogMatcher:
    """The catalogue filaments of a few brands, ready to be compared with spools."""

    def __init__(self, filaments: Iterable[Filament]) -> None:
        self._by_brand: dict[str, list[tuple[Filament, _Words]]] = defaultdict(list)
        for filament in filaments:
            if filament.brand is not None:
                self._by_brand[brand_key(filament.brand.name)].append(
                    (filament, _filament_words(filament))
                )
        self._found: dict[SpoolDescription, CatalogMatch | None] = {}

    @classmethod
    async def load(cls, db: AsyncSession, vendors: Iterable[str | None]) -> CatalogMatcher:
        wanted = {key for vendor in vendors if (key := brand_key(vendor))}
        if not wanted:
            return cls(())
        brands = (await db.execute(select(Brand.id, Brand.name))).all()
        brand_ids = [brand_id for brand_id, name in brands if brand_key(name) in wanted]
        if not brand_ids:
            return cls(())
        return cls(
            (
                await db.scalars(
                    select(Filament)
                    .options(joinedload(Filament.brand))
                    .where(Filament.active.is_(True), Filament.brand_id.in_(brand_ids))
                    .order_by(Filament.id)
                )
            ).all()
        )

    def find(self, spool: SpoolDescription) -> CatalogMatch | None:
        """The one filament the description fits, or None when none or several do."""
        if spool not in self._found:
            self._found[spool] = self._find(spool)
        return self._found[spool]

    def doubt(self, spool: SpoolDescription, linked: Filament) -> CatalogDoubt | None:
        """Why the filament a spool is linked to is hardly the one it describes."""
        described, known = _spool_words(spool), _filament_words(linked)
        if _compare(described, known) is not False:
            return None
        match = self.find(spool)
        better = match.filament if match is not None and match.certain else None
        if (
            better is not None
            or _other_material(spool.material, linked.material_type)
            or _other_color(described, known)
            or _other_line(described, known)
        ):
            return CatalogDoubt(linked, better)
        return None

    def _find(self, spool: SpoolDescription) -> CatalogMatch | None:
        candidates = self._by_brand.get(brand_key(spool.vendor))
        if not candidates:
            return None
        described = _spool_words(spool)
        if not described.product:
            return None
        certain: list[Filament] = []
        possible: list[Filament] = []
        for filament, words in candidates:
            verdict = _compare(described, words)
            if verdict:
                certain.append(filament)
            elif verdict is None:
                possible.append(filament)
        found = _closest(certain or possible, spool.color_hex)
        return CatalogMatch(found, certain=bool(certain)) if found is not None else None


def _closest(filaments: list[Filament], color_hex: str | None) -> Filament | None:
    if len(filaments) < 2:
        return filaments[0] if filaments else None
    ranked = sorted(
        (distance, filament.id, filament)
        for filament in filaments
        if (distance := color_distance(color_hex, filament.color_hex)) is not None
    )
    if len(ranked) == len(filaments) and ranked[0][0] < ranked[1][0]:
        return ranked[0][2]
    return None
