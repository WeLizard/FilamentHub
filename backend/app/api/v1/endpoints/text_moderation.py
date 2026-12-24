"""Word substitutes (public table + admin) and the text review queue (admin)."""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_admin_user
from app.core.errors import (
    ERR_TEXT_REVIEW_FLAG_CANNOT_EDIT,
    ERR_TEXT_REVIEW_FLAG_CANNOT_HIDE,
    ERR_TEXT_REVIEW_FLAG_NOT_FOUND,
    ERR_TEXT_REVIEW_TEXT_INVALID,
    ERR_USERNAME_EXISTS,
    ERR_WORD_SUBSTITUTE_EXISTS,
    ERR_WORD_SUBSTITUTE_NOT_FOUND,
    raise_error,
)
from app.db.session import get_db
from app.models.brand import Brand
from app.models.filament import Filament
from app.models.filament_review import FilamentReview
from app.models.preset import Preset
from app.models.preset_version import PresetVersion
from app.models.text_review_flag import TextReviewFlag, TextReviewFlagStatus
from app.models.user import User
from app.models.word_substitute import WordSubstitute
from app.services.catalog_url_service import brand_public_path, filament_public_path
from app.services.word_substitutes import invalidate_substitutes_cache

router = APIRouter(tags=["text-moderation"])
admin_router = APIRouter(prefix="/admin", tags=["admin", "text-moderation"])

_LANGUAGE_CODE = r"^[a-z]{2,3}$"


# ==================== Word substitutes ====================


def _clean_word(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().lower()
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("one word without spaces")
    return value


def _clean_languages(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    out: list[str] = []
    for code in value:
        code = code.strip().lower()
        if not re.fullmatch(_LANGUAGE_CODE, code):
            raise ValueError("ISO 639-1 language codes")
        if code not in out:
            out.append(code)
    return out


class WordSubstituteBase(BaseModel):
    word: str = Field(..., min_length=1, max_length=100)
    native_languages: list[str] = Field(default_factory=list, max_length=20)
    substitute_ru: str = Field(..., min_length=1, max_length=100)
    substitute_en: str = Field(..., min_length=1, max_length=100)
    substitute_zh: str = Field(..., min_length=1, max_length=100)

    _word = field_validator("word")(_clean_word)
    _languages = field_validator("native_languages")(_clean_languages)


class WordSubstituteUpdate(BaseModel):
    word: str | None = Field(None, min_length=1, max_length=100)
    native_languages: list[str] | None = Field(None, max_length=20)
    substitute_ru: str | None = Field(None, min_length=1, max_length=100)
    substitute_en: str | None = Field(None, min_length=1, max_length=100)
    substitute_zh: str | None = Field(None, min_length=1, max_length=100)

    _word = field_validator("word")(_clean_word)
    _languages = field_validator("native_languages")(_clean_languages)


class WordSubstituteResponse(WordSubstituteBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


@router.get("/word-substitutes", response_model=list[WordSubstituteResponse])
async def list_public_word_substitutes(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[WordSubstituteResponse]:
    """The table the site uses to show names; small and public, cached for a few minutes."""
    rows = (await db.execute(select(WordSubstitute).order_by(WordSubstitute.word))).scalars().all()
    response.headers["Cache-Control"] = "public, max-age=300"
    return [WordSubstituteResponse.model_validate(row) for row in rows]


@admin_router.get("/word-substitutes", response_model=list[WordSubstituteResponse])
async def list_word_substitutes(
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[WordSubstituteResponse]:
    rows = (await db.execute(select(WordSubstitute).order_by(WordSubstitute.word))).scalars().all()
    return [WordSubstituteResponse.model_validate(row) for row in rows]


async def _ensure_word_free(db: AsyncSession, word: str, exclude_id: int | None = None) -> None:
    query = select(WordSubstitute.id).where(WordSubstitute.word == word)
    if exclude_id is not None:
        query = query.where(WordSubstitute.id != exclude_id)
    if (await db.execute(query)).first() is not None:
        raise_error(status.HTTP_409_CONFLICT, ERR_WORD_SUBSTITUTE_EXISTS, {"word": word})


@admin_router.post(
    "/word-substitutes", response_model=WordSubstituteResponse, status_code=status.HTTP_201_CREATED
)
async def create_word_substitute(
    data: WordSubstituteBase,
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> WordSubstituteResponse:
    await _ensure_word_free(db, data.word)
    row = WordSubstitute(**data.model_dump())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    invalidate_substitutes_cache()
    return WordSubstituteResponse.model_validate(row)


@admin_router.patch("/word-substitutes/{substitute_id}", response_model=WordSubstituteResponse)
async def update_word_substitute(
    substitute_id: int,
    data: WordSubstituteUpdate,
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> WordSubstituteResponse:
    row = await db.get(WordSubstitute, substitute_id)
    if row is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_WORD_SUBSTITUTE_NOT_FOUND)
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if "word" in changes:
        await _ensure_word_free(db, changes["word"], exclude_id=row.id)
    for key, value in changes.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    invalidate_substitutes_cache()
    return WordSubstituteResponse.model_validate(row)


@admin_router.delete("/word-substitutes/{substitute_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_word_substitute(
    substitute_id: int,
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> None:
    row = await db.get(WordSubstitute, substitute_id)
    if row is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_WORD_SUBSTITUTE_NOT_FOUND)
    await db.delete(row)
    await db.commit()
    invalidate_substitutes_cache()


# ==================== Text review queue ====================

FlagEntityType = Literal["filament", "brand", "filament_review", "user", "preset_version"]
HIDEABLE_ENTITIES = {"filament", "brand", "filament_review", "preset_version"}


@dataclass(frozen=True)
class _InlineField:
    model: type
    attribute: str
    max_length: int
    min_length: int = 0
    # Empty text is stored as this value; None means the field cannot be empty.
    empty_value: str | None = None
    nullable: bool = False


# Texts an administrator corrects right in the queue. A material or brand name
# carries its address and duplicate checks, so those go through their own form.
INLINE_FIELDS: dict[str, _InlineField] = {
    "review_comment": _InlineField(model=FilamentReview, attribute="comment", max_length=5000, nullable=True),
    "printer_model": _InlineField(model=FilamentReview, attribute="printer_model", max_length=200, nullable=True),
    "label": _InlineField(model=PresetVersion, attribute="label", max_length=120, empty_value=""),
    "username": _InlineField(model=User, attribute="username", max_length=100, min_length=3),
    "full_name": _InlineField(model=User, attribute="full_name", max_length=255, nullable=True),
}
CLEARABLE_FIELDS = {"full_name"}


class TextReviewFlagItem(BaseModel):
    id: int
    entity_type: str
    entity_id: int
    entity_label: str | None
    entity_url: str | None
    can_hide: bool
    can_edit: bool
    can_clear: bool
    field_name: str
    text_snapshot: str
    matched_word: str | None
    language: str | None
    reason: str
    status: str
    author_user_id: int | None
    author_username: str | None
    resolved_by_user_id: int | None
    resolved_at: datetime | None
    created_at: datetime


class TextReviewFlagList(BaseModel):
    items: list[TextReviewFlagItem]
    total: int
    page: int
    size: int


class TextReviewFlagResolve(BaseModel):
    decision: Literal["keep", "hide", "edit", "clear"]
    # The corrected text for "edit".
    text: str | None = Field(default=None, max_length=5000)


async def _entity_refs(
    db: AsyncSession, flags: list[TextReviewFlag]
) -> dict[tuple[str, int], tuple[str | None, str | None]]:
    """Label and public link for each flagged entity, one query per entity type."""
    ids: dict[str, set[int]] = {}
    for flag in flags:
        ids.setdefault(flag.entity_type, set()).add(flag.entity_id)
    refs: dict[tuple[str, int], tuple[str | None, str | None]] = {}

    if ids.get("filament"):
        rows = await db.execute(
            select(Filament, Brand).join(Brand, Brand.id == Filament.brand_id).where(
                Filament.id.in_(ids["filament"])
            )
        )
        for filament, brand in rows:
            refs[("filament", filament.id)] = (f"{brand.name} · {filament.name}", filament_public_path(filament, brand))
    if ids.get("brand"):
        for brand in (await db.execute(select(Brand).where(Brand.id.in_(ids["brand"])))).scalars():
            refs[("brand", brand.id)] = (brand.name, brand_public_path(brand))
    if ids.get("filament_review"):
        rows = await db.execute(
            select(FilamentReview, Filament, Brand)
            .join(Filament, Filament.id == FilamentReview.filament_id)
            .join(Brand, Brand.id == Filament.brand_id)
            .where(FilamentReview.id.in_(ids["filament_review"]))
        )
        for review, filament, brand in rows:
            refs[("filament_review", review.id)] = (
                f"{brand.name} · {filament.name}",
                filament_public_path(filament, brand),
            )
    if ids.get("user"):
        for user in (await db.execute(select(User).where(User.id.in_(ids["user"])))).scalars():
            refs[("user", user.id)] = (user.username, None)
    if ids.get("preset_version"):
        rows = await db.execute(
            select(PresetVersion, Preset)
            .join(Preset, Preset.id == PresetVersion.preset_id)
            .where(PresetVersion.id.in_(ids["preset_version"]))
        )
        for version, preset in rows:
            refs[("preset_version", version.id)] = (f"{preset.name} · v{version.version_number}", None)
    return refs


async def _to_items(db: AsyncSession, flags: list[TextReviewFlag]) -> list[TextReviewFlagItem]:
    refs = await _entity_refs(db, flags)
    author_ids = {f.author_user_id for f in flags if f.author_user_id}
    authors = {}
    if author_ids:
        authors = {
            u.id: u.username
            for u in (await db.execute(select(User).where(User.id.in_(author_ids)))).scalars()
        }
    items = []
    for flag in flags:
        label, url = refs.get((flag.entity_type, flag.entity_id), (None, None))
        items.append(
            TextReviewFlagItem(
                id=flag.id,
                entity_type=flag.entity_type,
                entity_id=flag.entity_id,
                entity_label=label,
                entity_url=url,
                can_hide=flag.entity_type in HIDEABLE_ENTITIES,
                can_edit=_inline_field(flag) is not None,
                can_clear=flag.field_name in CLEARABLE_FIELDS and _inline_field(flag) is not None,
                field_name=flag.field_name,
                text_snapshot=flag.text_snapshot,
                matched_word=flag.matched_word,
                language=flag.language,
                reason=flag.reason,
                status=str(flag.status.value if hasattr(flag.status, "value") else flag.status),
                author_user_id=flag.author_user_id,
                author_username=authors.get(flag.author_user_id) if flag.author_user_id else None,
                resolved_by_user_id=flag.resolved_by_user_id,
                resolved_at=flag.resolved_at,
                created_at=flag.created_at,
            )
        )
    return items


@admin_router.get("/text-review-flags", response_model=TextReviewFlagList)
async def list_text_review_flags(
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    status_filter: Literal["open", "cleared", "removed"] = Query("open", alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
) -> TextReviewFlagList:
    condition = TextReviewFlag.status == status_filter
    total = (await db.execute(select(func.count()).select_from(TextReviewFlag).where(condition))).scalar_one()
    order = TextReviewFlag.created_at.asc() if status_filter == "open" else TextReviewFlag.resolved_at.desc()
    flags = list(
        (
            await db.execute(
                select(TextReviewFlag).where(condition).order_by(order, TextReviewFlag.id)
                .offset((page - 1) * size).limit(size)
            )
        ).scalars()
    )
    return TextReviewFlagList(items=await _to_items(db, flags), total=total, page=page, size=size)


async def _hide_entity(db: AsyncSession, flag: TextReviewFlag) -> None:
    if flag.entity_type == "filament":
        entity = await db.get(Filament, flag.entity_id)
    elif flag.entity_type == "brand":
        entity = await db.get(Brand, flag.entity_id)
    elif flag.entity_type == "filament_review":
        entity = await db.get(FilamentReview, flag.entity_id)
    elif flag.entity_type == "preset_version":
        version = await db.get(PresetVersion, flag.entity_id)
        if version is not None:
            version.label = ""
            version.label_description = None
        return
    else:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_TEXT_REVIEW_FLAG_CANNOT_HIDE)
    if entity is not None:
        entity.active = False


def _inline_field(flag: TextReviewFlag) -> _InlineField | None:
    field = INLINE_FIELDS.get(flag.field_name)
    if field is None or flag.entity_type != _ENTITY_OF_MODEL[field.model]:
        return None
    return field


_ENTITY_OF_MODEL: dict[type, str] = {
    FilamentReview: "filament_review",
    PresetVersion: "preset_version",
    User: "user",
}


async def _write_text(db: AsyncSession, flag: TextReviewFlag, text: str | None) -> None:
    """Store corrected text (None clears it) in the field the flag points at."""
    field = _inline_field(flag)
    if field is None:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_TEXT_REVIEW_FLAG_CANNOT_EDIT)
    value = (text or "").strip()
    if len(value) > field.max_length or (value and len(value) < field.min_length):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_TEXT_REVIEW_TEXT_INVALID, params={"max": field.max_length})
    stored: str | None = value
    if not value:
        if field.nullable:
            stored = None
        elif field.empty_value is not None:
            stored = field.empty_value
        else:
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_TEXT_REVIEW_TEXT_INVALID, params={"max": field.max_length})
    entity = await db.get(field.model, flag.entity_id)
    if entity is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_TEXT_REVIEW_FLAG_NOT_FOUND)
    if field.model is User and field.attribute == "username" and stored:
        taken = await db.scalar(
            select(User.id).where(func.lower(User.username) == stored.lower(), User.id != entity.id)
        )
        if taken is not None:
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)
    setattr(entity, field.attribute, stored)


@admin_router.post("/text-review-flags/{flag_id}/resolve", response_model=TextReviewFlagItem)
async def resolve_text_review_flag(
    flag_id: int,
    data: TextReviewFlagResolve,
    admin: Annotated[User, Depends(get_current_admin_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> TextReviewFlagItem:
    """Keep the text, correct it, clear it, or hide what carries it."""
    flag = await db.get(TextReviewFlag, flag_id)
    if flag is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_TEXT_REVIEW_FLAG_NOT_FOUND)
    if data.decision == "hide":
        await _hide_entity(db, flag)
        flag.status = TextReviewFlagStatus.REMOVED
    elif data.decision == "edit":
        await _write_text(db, flag, data.text)
        flag.status = TextReviewFlagStatus.CLEARED
    elif data.decision == "clear":
        if flag.field_name not in CLEARABLE_FIELDS:
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_TEXT_REVIEW_FLAG_CANNOT_EDIT)
        await _write_text(db, flag, None)
        flag.status = TextReviewFlagStatus.REMOVED
    else:
        flag.status = TextReviewFlagStatus.CLEARED
    flag.resolved_by_user_id = admin.id
    flag.resolved_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(flag)
    return (await _to_items(db, [flag]))[0]

