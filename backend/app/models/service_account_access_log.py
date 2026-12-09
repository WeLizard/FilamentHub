"""What an agent key asked for, so an administrator can see what the agent saw and did."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class ServiceAccountAccessLog(Base):
    __tablename__ = "service_account_access_log"
    __table_args__ = (
        Index("ix_svc_access_log_account_time", "service_account_id", "occurred_at"),
        Index("ix_svc_access_log_time", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_account_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_curation_service_accounts.id", ondelete="CASCADE"), nullable=False
    )
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    # The route template, not the concrete URL: query strings never reach the log.
    route: Mapped[str] = mapped_column(String(200), nullable=False)
    object_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
