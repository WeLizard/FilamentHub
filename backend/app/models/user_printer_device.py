"""UserPrinterDevice model — user's physical 3D printer device."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.material_system import MaterialSystem, PhysicalPrinterConnector
    from app.models.physical_printer_profile import UserPrinterProfileLink
    from app.models.preset_gate_state import PresetGateState
    from app.models.user import User


class UserPrinterDevice(Base):
    """A user's physical 3D printer device (not the reference Printer catalog)."""

    __tablename__ = "user_printer_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    logical_id: Mapped[str] = mapped_column(
        String(36), default=lambda: str(uuid4()), nullable=False, unique=True, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Not read since 2026-12-09: a workshop member's printers are always
    # common. Kept so the release needs no migration.
    workshop_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workshops.id", name="fk_user_printer_devices_workshop", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    device_fingerprint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    api_key: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    # A replacement key waiting for its first use; the active key keeps working
    # until then, so re-pasting it on the printer never opens a dead window.
    pending_api_key: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    supports_hh: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reports_feed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    gate_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    printer_hostname: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Last request on the native Spoolman link only; last_seen_at merges every
    # channel that touches the device.
    native_last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Native Spoolman WebSocket transitions; liveness itself is a Redis lease.
    ws_connected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ws_disconnected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    purchase_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    residual_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    useful_life_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    average_power_watts: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_hotend_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_bed_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_steppers_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_electronics_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    maintenance_cost_per_hour: Mapped[float | None] = mapped_column(Float, nullable=True)
    machine_hour_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    economics_currency: Mapped[str | None] = mapped_column(String(4), nullable=True)
    economics_field_sources: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict, server_default="{}"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "device_fingerprint", name="uq_user_device_fingerprint"),
        UniqueConstraint("user_id", "printer_hostname", name="uq_user_printer_hostname"),
        Index("ix_user_printer_devices_user_created_id", "user_id", "created_at", "id"),
    )

    user: Mapped["User"] = relationship(
        "User", foreign_keys="UserPrinterDevice.user_id", back_populates="printer_devices"
    )
    gate_states: Mapped[list["PresetGateState"]] = relationship(
        "PresetGateState", back_populates="device", cascade="all, delete-orphan"
    )
    profile_links: Mapped[list["UserPrinterProfileLink"]] = relationship(
        "UserPrinterProfileLink",
        back_populates="physical_printer",
        cascade="all, delete-orphan",
    )
    material_systems: Mapped[list["MaterialSystem"]] = relationship(
        "MaterialSystem",
        back_populates="physical_printer",
        cascade="all, delete-orphan",
    )
    connectors: Mapped[list["PhysicalPrinterConnector"]] = relationship(
        "PhysicalPrinterConnector",
        back_populates="physical_printer",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            f"<UserPrinterDevice(id={self.id}, user_id={self.user_id})>"
        )
