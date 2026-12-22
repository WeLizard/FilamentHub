"""Usage reports kept until the helper that is deducted has had its say."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class PrinterUsageWaiting(Base):
    """One usage event of a helper that follows a printer another one is deducted for.

    It is charged, and the row removed, once the other helper has gone silent or
    has left the print behind: only for the filament that one did not report.
    """

    __tablename__ = "printer_usage_waiting"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connector_id: Mapped[int] = mapped_column(
        ForeignKey("physical_printer_connectors.id", ondelete="CASCADE"), nullable=False
    )
    source_instance_id: Mapped[str] = mapped_column(String(100), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    job_id: Mapped[str] = mapped_column(String(200), nullable=False)
    file_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    # How far the helper's clock was from the server's when it sent the event.
    clock_offset_s: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # Spools named without a proof that sat in their slots when the report came.
    # By the time it is charged another one may be loaded.
    spools_in_slot: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    # Not before this time: charging it failed in a way that may pass.
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "connector_id", "source_instance_id", "event_id", name="uq_printer_usage_waiting_event"
        ),
        Index("ix_printer_usage_waiting_job", "connector_id", "job_id", "received_at"),
    )
