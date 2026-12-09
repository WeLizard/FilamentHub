"""Revocable credentials for agents, each limited to the scopes an administrator granted."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class CatalogCurationServiceAccount(Base):
    # The table predates the other scopes: it began as the catalog-draft key.
    __tablename__ = "catalog_curation_service_accounts"
    __table_args__ = (
        Index("ix_cat_cur_svc_account_key_hash", "key_hash", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Keys contain 256 bits of random entropy and are shown only at creation.
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Names from app.core.agent_scopes. An empty list suspends the key without
    # revoking it.
    scopes: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
