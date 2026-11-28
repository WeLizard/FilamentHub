"""One-time owner-issued intent to restore an existing printer connection."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class PrinterConnectionRecovery(Base):
    """A short-lived recovery code bound to one live connector credential."""

    __tablename__ = "printer_connection_recoveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connector_id: Mapped[int] = mapped_column(
        ForeignKey("physical_printer_connectors.id", ondelete="CASCADE"),
        nullable=False,
    )
    physical_printer_id: Mapped[int] = mapped_column(
        ForeignKey("user_printer_devices.id", ondelete="CASCADE"), nullable=False
    )
    material_system_id: Mapped[int] = mapped_column(
        ForeignKey("material_systems.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adapter_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    credential_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    credential_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # OctoPrint's canonical installation ID permits up to 200 characters.
    source_instance_id: Mapped[str] = mapped_column(String(200), nullable=False)
    node_instance_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("connector_id", name="uq_printer_recovery_connector"),
        UniqueConstraint("code_hash", name="uq_printer_recovery_code_hash"),
    )
