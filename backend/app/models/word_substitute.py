"""A word shown with a substitute to readers who would misread it."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class WordSubstitute(Base):
    """``negro`` is "black" in Spanish and Portuguese and a slur in English.

    The stored name never changes. When a name is shown, the word stays as is
    for a reader whose browser languages include one of ``native_languages``;
    anyone else sees the substitute in their interface language (ru/en/zh).
    """

    __tablename__ = "word_substitutes"

    id: Mapped[int] = mapped_column(primary_key=True)
    word: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    native_languages: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    substitute_ru: Mapped[str] = mapped_column(String(100), nullable=False)
    substitute_en: Mapped[str] = mapped_column(String(100), nullable=False)
    substitute_zh: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
