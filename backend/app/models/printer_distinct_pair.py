"""A person's answer that two printer cards are two different machines."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class PrinterDistinctPair(Base):
    """A fact about the machines, not about the person: it holds for the whole workshop.

    The lower card id always comes first, so a pair has one row.
    """

    __tablename__ = "printer_distinct_pairs"

    first_printer_id: Mapped[int] = mapped_column(
        ForeignKey("user_printer_devices.id", ondelete="CASCADE"), primary_key=True
    )
    second_printer_id: Mapped[int] = mapped_column(
        ForeignKey("user_printer_devices.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
