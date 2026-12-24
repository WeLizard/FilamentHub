"""Feedback model for user feedback and bug reports."""

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class FeedbackType(str, Enum):
    """Типы обратной связи."""

    BUG = "bug"  # Сообщение об ошибке
    FEATURE = "feature"  # Предложение фичи
    QUESTION = "question"  # Вопрос
    OTHER = "other"  # Другое


class FeedbackStatus(str, Enum):
    """Статусы обратной связи."""

    OPEN = "open"  # Открыто (новое)
    IN_PROGRESS = "in_progress"  # В работе
    RESOLVED = "resolved"  # Решено
    CLOSED = "closed"  # Закрыто


class Feedback(Base):
    """Модель обратной связи от пользователей."""

    __tablename__ = "feedback"
    __table_args__ = (
        Index("ix_feedback_updated_at", "updated_at"),
        CheckConstraint(
            "plugin_log_size IS NULL OR (plugin_log_size > 0 AND plugin_log_size <= 65536)",
            name="ck_feedback_plugin_log_size",
        ),
    )

    # Primary key
    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Foreign keys
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    # user_id: может быть None для анонимных сообщений

    # Feedback data
    type: Mapped[FeedbackType] = mapped_column(
        SQLEnum(FeedbackType, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        index=True,
    )
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)

    # User contact info (для анонимных сообщений)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # email: email пользователя (для ответа, если сообщение анонимное)

    # Source context (откуда пришёл отзыв)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # source: тип источника (wiki_article, preset, catalog, general)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # source_url: URL страницы откуда отправили отзыв
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # source_id: ID связанного объекта (article_id, preset_id и т.д.)

    # OrcaSlicer plugin log attached to a problem report. Kept encrypted and
    # deferred so thread and list queries never load it; it is only ever served
    # back as a downloaded file.
    plugin_log: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    plugin_log_size: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Status
    status: Mapped[FeedbackStatus] = mapped_column(
        SQLEnum(FeedbackStatus, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=FeedbackStatus.OPEN,
        index=True,
    )

    # Shared admin-inbox counter. It is intentionally independent from the
    # workflow status: an old OPEN case can have nothing new, while a fresh
    # user reply must be visible even before anyone changes its status.
    admin_unread_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    # Admin response (опционально)
    admin_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    responded_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # responded_by: ID админа, который ответил на сообщение

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    user: Mapped["User | None"] = relationship(
        "User", foreign_keys=[user_id], back_populates="feedback_messages"
    )
    responder: Mapped["User | None"] = relationship("User", foreign_keys=[responded_by])
    messages: Mapped[list["FeedbackMessage"]] = relationship(
        "FeedbackMessage",
        back_populates="feedback",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="FeedbackMessage.created_at, FeedbackMessage.id",
    )

    def __repr__(self) -> str:
        """String representation."""
        return f"<Feedback(id={self.id}, type={self.type.value}, status={self.status.value})>"


class FeedbackMessage(Base):
    """One message in a feedback conversation."""

    __tablename__ = "feedback_messages"
    __table_args__ = (
        CheckConstraint(
            "plugin_log_size IS NULL OR (plugin_log_size > 0 AND plugin_log_size <= 65536)",
            name="ck_feedback_message_plugin_log_size",
        ),
        UniqueConstraint(
            "feedback_id",
            "author_user_id",
            "idempotency_key",
            name="uq_fb_msg_idempotency",
        ),
        Index("ix_fb_msg_thread", "feedback_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    feedback_id: Mapped[int] = mapped_column(
        ForeignKey("feedback.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    author_type: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Message-level Orca logs remain encrypted and omitted from serialized threads.
    plugin_log: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    plugin_log_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    feedback: Mapped["Feedback"] = relationship("Feedback", back_populates="messages")
    author: Mapped["User | None"] = relationship("User", foreign_keys=[author_user_id])
    attachments: Mapped[list["FeedbackMessageAttachment"]] = relationship(
        "FeedbackMessageAttachment",
        back_populates="message",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="FeedbackMessageAttachment.id",
    )

    def __repr__(self) -> str:
        return (
            f"<FeedbackMessage(id={self.id}, feedback_id={self.feedback_id}, "
            f"author_type={self.author_type})>"
        )


class FeedbackMessageAttachment(Base):
    """A server-normalized WebP image attached to a feedback message."""

    __tablename__ = "feedback_message_attachments"
    __table_args__ = (
        Index("ix_fb_attach_message", "message_id"),
        UniqueConstraint("public_id", name="uq_fb_attach_public_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("feedback_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    public_id: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="image/webp", server_default="image/webp"
    )
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    message: Mapped["FeedbackMessage"] = relationship(
        "FeedbackMessage", back_populates="attachments"
    )
