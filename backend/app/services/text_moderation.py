"""Word moderation of public text, by the language of each word.

Only text that other people will see is checked: a private draft, an own
profile or a message to administrators is nobody's business but its author's
(RFC_TEXT_MODERATION_BY_LANGUAGE_AND_AUDIENCE). Each word is checked against
the list of its own script: Cyrillic against Russian, Han against Chinese,
Latin against English. A word that is ordinary in one language and offensive
in another is never rejected; the site shows a substitute instead
(``app.services.word_substitutes``).

Outcomes: ``pass``; ``review`` — a moderator looks at it, the text stays
visible; ``reject`` — unambiguous obscenity, the author gets an error.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlalchemy import select

from app.core.errors import ERR_BAD_WORDS, ERR_NO_LETTERS_OR_DIGITS

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.user import User

logger = logging.getLogger(__name__)

_WORDS_DIR = Path(__file__).with_name("moderation_words")

REVIEW_BAD_WORD = "bad_word"
REVIEW_REPEATED_CHARS = "repeated_chars"


class Outcome(str, Enum):
    PASS = "pass"
    REVIEW = "review"
    REJECT = "reject"


@dataclass(frozen=True)
class TextVerdict:
    outcome: Outcome
    field_name: str = "field"
    word: str | None = None
    language: str | None = None
    reason: str | None = None
    code: str | None = None

    @property
    def is_rejected(self) -> bool:
        return self.outcome is Outcome.REJECT

    @property
    def needs_review(self) -> bool:
        return self.outcome is Outcome.REVIEW

    def error_detail(self) -> dict[str, Any]:
        return {"code": self.code or ERR_BAD_WORDS, "params": {"field_name": self.field_name}}


PASS = TextVerdict(Outcome.PASS)


@dataclass(frozen=True)
class WordLists:
    allow: frozenset[str]
    en_hard: frozenset[str]
    en_soft: frozenset[str]
    ru_hard: tuple[re.Pattern[str], ...]
    ru_soft: tuple[re.Pattern[str], ...]
    zh_hard: tuple[str, ...]
    zh_soft: tuple[str, ...]


@dataclass
class AdminWords:
    """Words administrators added in the ``bad_words`` table."""

    hard: dict[str, set[str]] = field(default_factory=dict)  # language -> words
    soft: dict[str, set[str]] = field(default_factory=dict)

    def words(self, severity: str, language: str) -> set[str]:
        return (self.hard if severity == "hard" else self.soft).get(language, set())


def _read_lines(name: str) -> list[str]:
    lines = []
    for raw in (_WORDS_DIR / name).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


@lru_cache(maxsize=1)
def word_lists() -> WordLists:
    return WordLists(
        allow=frozenset(w.lower() for w in _read_lines("allow.txt")),
        en_hard=frozenset(w.lower() for w in _read_lines("en_hard.txt")),
        en_soft=frozenset(w.lower() for w in _read_lines("en_soft.txt")),
        ru_hard=tuple(re.compile(p) for p in _read_lines("ru_hard.txt")),
        ru_soft=tuple(re.compile(p) for p in _read_lines("ru_soft.txt")),
        zh_hard=tuple(_read_lines("zh_hard.txt")),
        zh_soft=tuple(_read_lines("zh_soft.txt")),
    )


_CYRILLIC = re.compile(r"[а-яё]")
_LATIN = re.compile(r"[a-z]")
_HAN = re.compile(r"[㐀-鿿豈-﫿]")
# "f.u.c.k", "f-u-c-k", "f_u_c_k": single characters joined by separators.
_SPACED_LETTERS = re.compile(r"(?<![^\W_])(?:[^\W_][.\-_*]){2,}[^\W_](?![^\W_])")
# Latin letters that look like Cyrillic ones, used to dodge a Russian list.
_LOOKALIKE_TO_CYRILLIC = str.maketrans("aceopxykmthb", "асеорхукмтнв")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_REPEATED_LETTER = re.compile(r"([^\W\d_])\1{4,}")
_ANY_LETTER_OR_DIGIT = re.compile(r"[^\W_]")


def _normalize_cyrillic(word: str) -> str:
    """Turn Latin look-alikes inside a Cyrillic word into Cyrillic letters."""
    return word.translate(_LOOKALIKE_TO_CYRILLIC)


def _leet(word: str) -> str | None:
    """Return the word with digits read as letters, if it mixes both."""
    if not (_LATIN.search(word) and re.search(r"\d", word)):
        return None
    return word.translate(_LEET)


def _tokens(text: str) -> list[str]:
    lowered = text.lower()
    joined = _SPACED_LETTERS.sub(lambda m: re.sub(r"[.\-_*]", "", m.group(0)), lowered)
    # "@" and "$" stand for letters in "@ss" or "$hit"; keep them inside words.
    return re.findall(r"[^\W_]+|[@$][^\W_]+|[^\W_]+[@$][^\W_]*", joined)


def check_text(text: str | None, field_name: str = "field", admin: AdminWords | None = None) -> TextVerdict:
    """Check one public text. Pure function: no database, no side effects."""
    if not text or not text.strip():
        return PASS
    if not _ANY_LETTER_OR_DIGIT.search(text):
        return TextVerdict(Outcome.REJECT, field_name, code=ERR_NO_LETTERS_OR_DIGITS)

    lists = word_lists()
    admin = admin or AdminWords()
    soft_hit: TextVerdict | None = None

    lowered = text.lower()
    if _HAN.search(lowered):
        for needle in (*lists.zh_hard, *admin.words("hard", "zh")):
            if needle in lowered:
                return TextVerdict(Outcome.REJECT, field_name, needle, "zh", REVIEW_BAD_WORD, ERR_BAD_WORDS)
        for needle in (*lists.zh_soft, *admin.words("soft", "zh")):
            if needle in lowered and soft_hit is None:
                soft_hit = TextVerdict(Outcome.REVIEW, field_name, needle, "zh", REVIEW_BAD_WORD)

    for token in _tokens(text):
        if token in lists.allow:
            continue
        if _CYRILLIC.search(token):
            word = _normalize_cyrillic(token)
            if word in lists.allow:
                continue
            if any(p.search(word) for p in lists.ru_hard) or word in admin.words("hard", "ru"):
                return TextVerdict(Outcome.REJECT, field_name, word, "ru", REVIEW_BAD_WORD, ERR_BAD_WORDS)
            if soft_hit is None and (
                any(p.search(word) for p in lists.ru_soft) or word in admin.words("soft", "ru")
            ):
                soft_hit = TextVerdict(Outcome.REVIEW, field_name, word, "ru", REVIEW_BAD_WORD)
            continue
        if not (_LATIN.search(token) or token[0] in "@$"):
            continue
        variants = [token]
        leet = _leet(token)
        if leet and leet not in lists.allow:
            variants.append(leet)
        for variant in variants:
            if variant in lists.en_hard or variant in admin.words("hard", "en"):
                return TextVerdict(Outcome.REJECT, field_name, variant, "en", REVIEW_BAD_WORD, ERR_BAD_WORDS)
        if soft_hit is None and (token in lists.en_soft or token in admin.words("soft", "en")):
            soft_hit = TextVerdict(Outcome.REVIEW, field_name, token, "en", REVIEW_BAD_WORD)

    if soft_hit is not None:
        return soft_hit
    if _REPEATED_LETTER.search(text):
        return TextVerdict(Outcome.REVIEW, field_name, reason=REVIEW_REPEATED_CHARS)
    return PASS


# Per process, for a minute: an administrator's change clears the cache of the
# worker that served it at once and of the others within the minute.
_ADMIN_WORDS_TTL_SECONDS = 60.0
_ADMIN_WORDS_CACHE: tuple[float, AdminWords] | None = None


def invalidate_admin_words_cache() -> None:
    global _ADMIN_WORDS_CACHE
    _ADMIN_WORDS_CACHE = None


async def load_admin_words(db: AsyncSession) -> AdminWords:
    """Administrator-added words, cached until an administrator changes them."""
    global _ADMIN_WORDS_CACHE
    now = time.monotonic()
    if _ADMIN_WORDS_CACHE is not None and now - _ADMIN_WORDS_CACHE[0] < _ADMIN_WORDS_TTL_SECONDS:
        return _ADMIN_WORDS_CACHE[1]
    from app.models.bad_word import BadWord

    words = AdminWords()
    try:
        for row in (await db.execute(select(BadWord))).scalars():
            bucket = words.hard if (row.severity or "hard") == "hard" else words.soft
            bucket.setdefault(row.language or "ru", set()).add(row.word.strip().lower())
    except Exception:
        logger.warning("Failed to load administrator moderation words", exc_info=True)
        return words
    _ADMIN_WORDS_CACHE = (now, words)
    return words


async def moderate_public_text(text: str | None, db: AsyncSession, field_name: str = "field") -> TextVerdict:
    if not text:
        return PASS
    return check_text(text, field_name, await load_admin_words(db))


class PublicTextGuard:
    """Check the public text fields of one write and flag doubtful ones.

    ``check`` raises a 400 with the usual ``ERR_*`` detail on a rejected text
    and remembers texts that need a moderator. Call ``flag`` once the entity
    has an id. Administrators are trusted and skip the word check.
    """

    def __init__(self, db: AsyncSession, actor: User | None = None) -> None:
        self.db = db
        self.actor = actor
        self.pending: list[tuple[TextVerdict, str]] = []

    @property
    def _trusted(self) -> bool:
        from app.models.user import UserRole

        return self.actor is not None and self.actor.role == UserRole.ADMIN

    async def check(self, text: str | None, field_name: str) -> TextVerdict:
        if self._trusted or not text:
            return PASS
        verdict = await moderate_public_text(text, self.db, field_name)
        if verdict.is_rejected:
            raise HTTPException(status_code=400, detail=verdict.error_detail())
        if verdict.needs_review:
            self.pending.append((verdict, text))
        return verdict

    async def flag(
        self, entity_type: str, entity_id: int | None, *, author_user_id: int | None = None
    ) -> None:
        if not self.pending or entity_id is None:
            return
        if author_user_id is None and self.actor is not None:
            author_user_id = self.actor.id
        await record_review_flags(
            self.db,
            entity_type=entity_type,
            entity_id=entity_id,
            verdicts=self.pending,
            author_user_id=author_user_id,
        )
        self.pending = []


async def record_review_flags(
    db: AsyncSession,
    *,
    entity_type: str,
    entity_id: int,
    verdicts: list[tuple[TextVerdict, str]],
    author_user_id: int | None,
) -> None:
    """Open one review flag per field; an open flag for the same field is refreshed."""
    from app.models.text_review_flag import TextReviewFlag, TextReviewFlagStatus

    for verdict, text in verdicts:
        existing = (
            await db.execute(
                select(TextReviewFlag).where(
                    TextReviewFlag.entity_type == entity_type,
                    TextReviewFlag.entity_id == entity_id,
                    TextReviewFlag.field_name == verdict.field_name,
                    TextReviewFlag.status == TextReviewFlagStatus.OPEN,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = TextReviewFlag(
                entity_type=entity_type,
                entity_id=entity_id,
                field_name=verdict.field_name,
                status=TextReviewFlagStatus.OPEN,
            )
            db.add(existing)
        existing.text_snapshot = text[:2000]
        existing.matched_word = verdict.word
        existing.language = verdict.language
        existing.reason = verdict.reason or REVIEW_BAD_WORD
        existing.author_user_id = author_user_id
    await db.flush()
