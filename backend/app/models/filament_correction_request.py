"""Durable owner review queue for shared filament correction requests."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.filament import Filament


class FilamentCorrectionRequest(Base):
    __tablename__ = "filament_correction_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'applied', 'rejected')", name="ck_fcr_status"),
        Index("ix_fcr_status_created", "status", "created_at", "id"),
        UniqueConstraint("dedupe_key", name="uq_fcr_dedupe_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    filament_id: Mapped[int | None] = mapped_column(
        ForeignKey("filaments.id", ondelete="SET NULL"), nullable=True
    )
    filament_name: Mapped[str] = mapped_column(String(200), nullable=False)
    link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    request_message: Mapped[str] = mapped_column(Text, nullable=False)
    requester_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_urls: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    dedupe_key: Mapped[str] = mapped_column(String(64), nullable=False)
    original_color_hex: Mapped[str | None] = mapped_column(String(7), nullable=True)
    original_transparency: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    filament: Mapped["Filament | None"] = relationship()
