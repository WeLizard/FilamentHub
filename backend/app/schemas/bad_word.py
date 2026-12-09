"""Bad word schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class BadWordBase(BaseModel):
    """Base bad word schema."""

    word: str = Field(..., min_length=1, max_length=100, description="Запрещенное слово")
    language: Literal["ru", "en", "zh"] = Field(default="ru", description="Язык слова (ru, en, zh)")
    severity: Literal["hard", "soft"] = Field(
        default="hard", description="hard — отказ в публичном тексте, soft — на проверку модератору"
    )


class BadWordCreate(BadWordBase):
    """Create bad word schema."""

    pass


class BadWordUpdate(BaseModel):
    """Update bad word schema."""

    word: str | None = Field(None, min_length=1, max_length=100)
    language: Literal["ru", "en", "zh"] | None = None
    severity: Literal["hard", "soft"] | None = None


class BadWordResponse(BadWordBase):
    """Bad word response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime


class BadWordListResponse(BaseModel):
    """Bad word list response schema."""

    items: list[BadWordResponse]
    total: int
    page: int
    size: int
    pages: int
