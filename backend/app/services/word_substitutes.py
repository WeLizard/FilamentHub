"""Display-time substitutes for words that read differently across languages.

The stored text never changes. The site shows "Kingroon PLA Negro" as
"Kingroon PLA Black" to an English reader, "Чёрный" to a Russian one, and as
is to a reader whose browser languages include Spanish or Portuguese. The
frontend applies the same rule (``frontend/src/utils/wordSubstitutes.ts``);
this module serves the table, the server-rendered pages and search.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

INTERFACE_LANGUAGES = ("ru", "en", "zh")
_CACHE_TTL_SECONDS = 60.0


@dataclass(frozen=True)
class Substitute:
    word: str
    native_languages: tuple[str, ...]
    ru: str
    en: str
    zh: str

    def for_language(self, language: str) -> str:
        return {"ru": self.ru, "zh": self.zh}.get(language, self.en)


_cache: tuple[float, tuple[Substitute, ...]] | None = None


def invalidate_substitutes_cache() -> None:
    global _cache
    _cache = None


async def load_substitutes(db: AsyncSession) -> tuple[Substitute, ...]:
    """The table, cached per process for a minute (an admin change clears it here)."""
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_TTL_SECONDS:
        return _cache[1]
    from app.models.word_substitute import WordSubstitute

    try:
        rows = (await db.execute(select(WordSubstitute).order_by(WordSubstitute.word))).scalars()
        items = tuple(
            Substitute(
                word=row.word.lower(),
                native_languages=tuple(lang.lower() for lang in (row.native_languages or [])),
                ru=row.substitute_ru,
                en=row.substitute_en,
                zh=row.substitute_zh,
            )
            for row in rows
        )
    except Exception:
        logger.warning("Failed to load word substitutes", exc_info=True)
        return ()
    _cache = (now, items)
    return items


def reader_languages(accept_language: str | None) -> list[str]:
    """Base language codes from an Accept-Language header, in order."""
    languages: list[str] = []
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code and code != "*" and code not in languages:
            languages.append(code)
    return languages


def _match_case(source: str, replacement: str) -> str:
    if source.isupper() and len(source) > 1:
        return replacement.upper()
    if source.islower():
        return replacement.lower()
    return replacement


def substitute_text(
    text: str | None,
    substitutes: tuple[Substitute, ...],
    reader: list[str],
    interface_language: str,
) -> str | None:
    """Replace each table word the reader would misread; keep it for native readers."""
    if not text or not substitutes:
        return text
    readers = set(reader)
    out = text
    for item in substitutes:
        if readers.intersection(item.native_languages):
            continue
        replacement = item.for_language(interface_language)
        out = re.sub(
            rf"(?<![^\W_]){re.escape(item.word)}(?![^\W_])",
            lambda m, r=replacement: _match_case(m.group(0), r),
            out,
            flags=re.IGNORECASE,
        )
    return out


def expand_search(search: str, substitutes: tuple[Substitute, ...]) -> list[str]:
    """The query plus the same query with each substitute turned back into its word.

    Someone who searches "black" or "чёрный" also finds "PLA Negro", because
    that is the name they were shown.
    """
    variants = [search]
    lowered = search.lower()
    for item in substitutes:
        for shown in {item.ru, item.en, item.zh}:
            if shown and shown.lower() in lowered:
                pattern = re.compile(re.escape(shown), re.IGNORECASE)
                variant = pattern.sub(item.word, search)
                if variant not in variants:
                    variants.append(variant)
    return variants
