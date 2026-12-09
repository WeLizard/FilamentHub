"""A public text that a moderator should look at."""

from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class TextReviewFlagStatus(str, Enum):
    OPEN = "open"  # waiting for a moderator; the text stays visible
    CLEARED = "cleared"  # the moderator kept the text
    REMOVED = "removed"  # the moderator hid or changed the text


class TextReviewFlag(Base):
    """One doubtful field of one public entity (filament, brand, review, user...).

    Post-moderation: the entity stays visible while the flag is open. Presets
    use their own ``PENDING`` status instead and never get a flag.
    """

    __tablename__ = "text_review_flags"
    __table_args__ = (
        Index("ix_text_review_flags_entity", "entity_type", "entity_id"),
        Index("ix_text_review_flags_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    field_name: Mapped[str] = mapped_column(String(80), nullable=False)
    text_snapshot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    matched_word: Mapped[str | None] = mapped_column(String(100), nullable=True)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reason: Mapped[str] = mapped_column(String(40), nullable=False, default="bad_word")
    status: Mapped[TextReviewFlagStatus] = mapped_column(
        String(20), nullable=False, default=TextReviewFlagStatus.OPEN, server_default="open"
    )
    author_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
