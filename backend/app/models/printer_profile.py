"""PrinterProfile model."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.physical_printer_profile import UserPrinterProfileLink
    from app.models.print_profile_configuration import PrintProfileConfigurationLink
    from app.models.printer import Printer
    from app.models.user import User


class PrinterProfile(Base):
    """Настройки принтера, импортируемые в OrcaSlicer."""

    __tablename__ = "printer_profiles"

    __table_args__ = (
        # One OrcaSlicer profile is one row in its owner's account. Official
        # profiles have no owner, so a NULL keeps them out of the comparison.
        Index("uq_printer_profiles_owner_external", "owner_user_id", "external_id", unique=True),
        Index("ix_printer_profiles_official_active", "is_official", "active"),
        Index("ix_printer_profiles_printer_owner", "printer_id", "owner_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="SET NULL"), nullable=True
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_official: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(50), default="user", server_default="user", index=True)
    vendor: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    setting_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)

    nozzle_diameters: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    printable_area: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    printable_height_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    default_print_profile_slug: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)

    orcaslicer_settings: Mapped[dict] = mapped_column(JSON, default=dict)
    extra_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    start_gcode: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_gcode: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_from_bundle_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("bundles.id", ondelete="SET NULL"), nullable=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    printer: Mapped["Printer | None"] = relationship("Printer", back_populates="profiles")
    owner: Mapped["User | None"] = relationship(
        "User", foreign_keys="PrinterProfile.owner_user_id", back_populates="printer_profiles"
    )
    physical_printer_links: Mapped[list["UserPrinterProfileLink"]] = relationship(
        "UserPrinterProfileLink",
        back_populates="printer_profile",
        cascade="all, delete-orphan",
    )
    print_profile_configuration_links: Mapped[list["PrintProfileConfigurationLink"]] = relationship(
        "PrintProfileConfigurationLink",
        back_populates="printer_profile",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        status = "official" if self.is_official else "user"
        return f"<PrinterProfile(id={self.id}, name='{self.name}', status={status})>"
