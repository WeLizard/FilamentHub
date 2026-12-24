"""Preset (настройки печати) model."""

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.filament import Filament
    from app.models.organization import Organization
    from app.models.preset_printer import PresetPrinter
    from app.models.user import User
    from app.models.user_saved_preset import UserSavedPreset


class PresetModerationStatus(str, Enum):
    """Статус модерации пресета."""

    PENDING = "pending"  # Ожидает модерации
    APPROVED = "approved"  # Одобрен
    REJECTED = "rejected"  # Отклонен
    AUTO_GENERATED = "auto_generated"  # Сгенерирован системой (weighted): виден, но не прошёл модерацию
    NOT_REQUIRED = "not_required"  # Черновик без материала: модерировать нечего до привязки


# Statuses under which a preset is publicly visible (catalog, matching, recommend,
# spool-compat, version view). Centralized so weighted-preset safety (Ф8) keeps generated
# presets visible everywhere without auto-stamping them as human-APPROVED.
# NOT for admin/moderation-count or assignment sites — those stay specific to APPROVED.
PUBLIC_PRESET_STATUSES = (
    PresetModerationStatus.APPROVED,
    PresetModerationStatus.AUTO_GENERATED,
)


class Preset(Base):
    """
    Пресет настроек печати для материала.

    Может быть официальным (от производителя) или пользовательским.
    """

    __tablename__ = "presets"

    __table_args__ = (
        # One OrcaSlicer preset is one row in its owner's account. Rows without an
        # owner or without an OrcaSlicer id contain a NULL and so never collide.
        Index("uq_presets_user_external_id", "user_id", "external_id", unique=True),
        # A weighted preset is the single generated projection for one filament.
        # The service serializes writers; this index remains the database backstop.
        Index(
            "uq_presets_weighted_filament",
            "filament_id",
            unique=True,
            postgresql_where=text("is_weighted IS TRUE"),
            sqlite_where=text("is_weighted = 1"),
        ),
        Index("ix_presets_derived_version", "derived_from_version_id"),
        Index("ix_presets_external_id_user_id", "external_id", "user_id"),
        Index(
            "ix_presets_filament_status_active", "filament_id", "moderation_status", "active"
        ),
        Index("ix_presets_official_active", "is_official", "active"),
    )

    # Primary key
    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    # Filament relationship
    # КРИТИЧНО: nullable=True для черновиков из OrcaSlicer (еще не привязаны к филаменту)
    filament_id: Mapped[int | None] = mapped_column(ForeignKey("filaments.id"), index=True, nullable=True)

    # Personal owner. Official organization assets deliberately keep this NULL.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )

    # Actor provenance is separate from ownership: an employee may leave the
    # company without taking an official preset with them.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Responsible organization and provenance of a shared official asset.
    # This does not own the Brand or Filament catalogue record. Community
    # presets and legacy official presets may keep this NULL.
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # A brand can use a community preset as a starting point without mutating
    # or taking ownership of the source row.
    derived_from_preset_id: Mapped[int | None] = mapped_column(
        ForeignKey("presets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Exact source snapshot of a fork. Preset identity alone is insufficient:
    # two users may fork the same shared preset from different versions.
    derived_from_version_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "preset_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_presets_derived_version",
        ),
        nullable=True,
    )

    # Preset info
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Type
    is_official: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # is_official=True - от производителя, False - от пользователя
    is_weighted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # is_weighted=True - динамический взвешенный пресет, автоматически пересчитывается системой

    # Filament settings (material scope). print/travel speed и layer heights —
    # process-scope (Orca print profile), на filament-пресете их нет.
    extruder_temp: Mapped[float] = mapped_column(Float)
    bed_temp: Mapped[float] = mapped_column(Float)
    flow_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Cooling
    fan_speed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # fan_speed: 0-100%

    # Retraction
    retraction_length: Mapped[float | None] = mapped_column(Float, nullable=True)
    retraction_speed: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Extended OrcaSlicer parameters (JSON)
    orcaslicer_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # orcaslicer_settings: JSON объект со всеми параметрами OrcaSlicer
    # Используется для хранения расширенных параметров, которых нет в базовых полях
    # Например: nozzle_temperature_range_low, filament_max_volumetric_speed, pressure_advance и т.д.

    # Immutable source evidence is separate from the editable/managed settings
    # above. It preserves what Orca actually supplied before FilamentHub adds
    # identity markers or the user accepts any catalogue suggestions.
    import_evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # SHA-256 of normalized candidate traits. It lets the service count how
    # many independent users saw a similar missing product without persisting
    # or exposing their arbitrary local preset names as backlog data.
    demand_signature: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )

    # Hardware provenance (JSON) — расширяемый мешок железа, которым принтер юзера
    # отличается от заводского дефолта (nozzle_type/kinematics/plate/cooling/…).
    # Ключи схемой не фиксируем (растёт без миграций). Отдаётся в экспорт как
    # provenance/мягкое предупреждение, НЕ как блокирующая совместимость.
    compat_context: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Rating & usage stats
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    # rating: средняя оценка пользователей (1-5), вычисляется из отзывов
    success_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    # success_rate: процент успешных печатей (0-100), вычисляется из отзывов
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    # usage_count: сколько раз использовали

    # Moderation (для пользовательских пресетов)
    moderation_status: Mapped[PresetModerationStatus] = mapped_column(
        SQLEnum(PresetModerationStatus, values_callable=lambda x: [e.value for e in x]),
        default=PresetModerationStatus.PENDING,
        nullable=False,
        index=True,
    )
    # Официальные пресеты автоматически APPROVED
    # Пользовательские требуют модерации
    moderation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    moderated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)  # admin user_id
    moderated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Status
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    # External ID and source (для синхронизации с OrcaSlicer)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    # external_id: Уникальный ID профиля в OrcaSlicer (для маппинга)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # source: Источник пресета ("orcaslicer", "user", "system", etc.)
    # УДАЛЕНО: sync_enabled - теперь синхронизация управляется через user_saved_presets.sync

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), onupdate=func.now(), server_default=func.now()
    )

    # Relationships
    filament: Mapped["Filament | None"] = relationship("Filament", back_populates="presets")
    user: Mapped["User | None"] = relationship(
        "User", foreign_keys=[user_id], back_populates="presets"
    )
    created_by_user: Mapped["User | None"] = relationship(
        "User", foreign_keys=[created_by_user_id]
    )
    organization: Mapped["Organization | None"] = relationship("Organization")
    derived_from_preset: Mapped["Preset | None"] = relationship(
        "Preset", remote_side=[id], foreign_keys=[derived_from_preset_id]
    )
    saved_by_users: Mapped[list["UserSavedPreset"]] = relationship(
        "UserSavedPreset", back_populates="preset", cascade="all, delete-orphan"
    )
    printer_links: Mapped[list["PresetPrinter"]] = relationship(
        "PresetPrinter", back_populates="preset", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        """String representation."""
        official = " (official)" if self.is_official else ""
        return f"<Preset(id={self.id}, name='{self.name}'{official})>"
