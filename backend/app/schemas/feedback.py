"""Feedback schemas."""

import re
from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PLUGIN_LOG_MAX_BYTES = 64 * 1024

# Characters a terminal or editor may act on instead of printing: C0/C1 controls
# (ANSI escapes start with ESC) and bidirectional overrides that make a line read
# differently from its bytes. Newline and tab are kept.
_PLUGIN_LOG_UNSAFE_CHARACTERS = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f‎‏‪-‮⁦-⁩]"
)


def sanitize_plugin_log(value: str) -> str:
    """Reduce an attached plugin log to inert plain text."""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    return _PLUGIN_LOG_UNSAFE_CHARACTERS.sub("", text).strip()


class FeedbackType(str, Enum):
    """Типы обратной связи."""

    BUG = "bug"
    FEATURE = "feature"
    QUESTION = "question"
    OTHER = "other"


class FeedbackStatus(str, Enum):
    """Статусы обратной связи."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class FeedbackBase(BaseModel):
    """Базовая схема обратной связи."""

    type: str = Field(..., description="Тип обратной связи")
    subject: str = Field(..., max_length=200, description="Тема сообщения")
    message: str = Field(..., max_length=10_000, description="Текст сообщения")
    email: str | None = Field(None, description="Email для ответа (для анонимных сообщений)")
    # Source context
    source: str | None = Field(
        None, max_length=50, description="Источник: wiki_article, preset, catalog, general"
    )
    source_url: str | None = Field(
        None, max_length=500, description="URL страницы откуда отправили"
    )
    source_id: int | None = Field(None, description="ID связанного объекта")
    plugin_log: str | None = Field(None, max_length=PLUGIN_LOG_MAX_BYTES)

    @field_validator("plugin_log")
    @classmethod
    def validate_plugin_log(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = sanitize_plugin_log(value)
        if not text:
            return None
        if len(text.encode("utf-8")) > PLUGIN_LOG_MAX_BYTES:
            raise ValueError("Plugin log is too large")
        return text

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        """Валидация email: пустая строка конвертируется в None, валидация формата только если есть значение."""
        if v is None:
            return None
        v = v.strip() if isinstance(v, str) else v
        if not v or v == "":
            return None

        # Простая валидация формата email
        import re

        email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        if not re.match(email_pattern, v):
            raise ValueError("Invalid email format")
        return v


class FeedbackCreate(FeedbackBase):
    """Схема для создания обратной связи."""

    pass


class FeedbackUpdate(BaseModel):
    """Схема для обновления обратной связи (админ)."""

    status: FeedbackStatus | None = None
    admin_response: str | None = None
    reply_idempotency_key: UUID | None = None


class FeedbackMessageCreate(BaseModel):
    """Schema for adding a message to an existing feedback conversation."""

    message: str = Field(default="", max_length=10_000)
    idempotency_key: UUID
    plugin_log: str | None = Field(None, max_length=PLUGIN_LOG_MAX_BYTES)

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        return value.strip()

    @field_validator("plugin_log")
    @classmethod
    def validate_plugin_log(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = sanitize_plugin_log(value)
        if not text:
            return None
        if len(text.encode("utf-8")) > PLUGIN_LOG_MAX_BYTES:
            raise ValueError("Plugin log is too large")
        return text

    @model_validator(mode="after")
    def require_message_or_log(self) -> "FeedbackMessageCreate":
        if not self.message and not self.plugin_log:
            raise ValueError("Message or plugin log is required")
        return self


class FeedbackMarkRead(BaseModel):
    """Mark only the user messages visible to the administrator as read."""

    through_message_id: int = Field(..., gt=0)


class FeedbackAttachmentResponse(BaseModel):
    """Image attached to a feedback message."""

    model_config = ConfigDict(from_attributes=True)

    public_id: str
    url: str = ""
    width: int
    height: int


class FeedbackMessageResponse(BaseModel):
    """One message in a feedback conversation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    author_user_id: int | None
    author_type: str
    message: str
    plugin_log_size: int | None = None
    created_at: datetime
    attachments: list[FeedbackAttachmentResponse] = Field(default_factory=list)


class FeedbackResponse(BaseModel):
    """Схема ответа с обратной связью."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None
    user_username: str | None = None
    type: str
    subject: str
    message: str
    email: str | None
    # Source context
    source: str | None = None
    source_url: str | None = None
    source_id: int | None = None
    plugin_log_size: int | None = None
    # Status
    status: str
    admin_unread_count: int = 0
    awaiting_reply: bool = False
    # The owner's own list: what was said last and by whom.
    last_message: str | None = None
    last_message_from_support: bool = False
    user_language: str | None = None
    admin_response: str | None
    admin_response_at: datetime | None
    responded_by: int | None
    created_at: datetime
    updated_at: datetime


class FeedbackDetailResponse(FeedbackResponse):
    """Feedback with its ordered conversation."""

    messages: list[FeedbackMessageResponse]


class FeedbackListResponse(BaseModel):
    """Схема списка обратной связи."""

    items: list[FeedbackResponse]
    total: int
    page: int
    size: int
    pages: int
