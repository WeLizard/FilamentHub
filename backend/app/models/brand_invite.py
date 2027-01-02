"""Brand invite model — admin pre-verified invitations to manufacturers."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.brand import Brand
    from app.models.organization import Organization
    from app.models.user import User


class BrandInvite(Base):
    """Single-use entry into platform, team, or territorial onboarding.

    Administrator invitations carry their server-owned global or territorial
    scope explicitly. A self-submitted BrandRequest remains the moderated path.
    """

    __tablename__ = "brand_invites"
    __table_args__ = (
        UniqueConstraint("batch_id", "email", name="uq_brand_invites_batch_email"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    brand_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    proposed_slug: Mapped[str | None] = mapped_column(String(100), nullable=True)
    target_type: Mapped[str] = mapped_column(String(16), default="new", server_default="new")
    brand_id: Mapped[int | None] = mapped_column(
        ForeignKey("brands.id", ondelete="SET NULL"), nullable=True, index=True
    )
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    member_role: Mapped[str] = mapped_column(
        String(16), default="owner", server_default="owner"
    )
    purpose: Mapped[str] = mapped_column(
        String(24), default="representative", server_default="representative", index=True
    )
    all_brands: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Что предлагает территориальное приглашение: страну и организацию, которую
    # представитель заведёт себе при принятии. Право территории живёт не здесь,
    # а в BrandTerritorialGrant; приглашение лишь предлагает его.
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    organization_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pre_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sender_profile: Mapped[str] = mapped_column(
        String(32), default="partnerships", server_default="partnerships"
    )
    # Invitations go to companies that have no account yet, so the language is the
    # administrator's choice at send time rather than a recipient preference.
    # server_default backfills the rows sent before this column existed, which were
    # all Russian; every new row carries an explicit choice from the admin panel.
    language: Mapped[str] = mapped_column(String(2), default="en", server_default="ru")
    batch_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    send_status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    send_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reply_token: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    invited_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    accepted_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=func.now(), server_default=func.now())

    invited_by: Mapped["User | None"] = relationship("User", foreign_keys=[invited_by_id])
    accepted_by: Mapped["User | None"] = relationship("User", foreign_keys=[accepted_by_id])
    brand: Mapped["Brand | None"] = relationship("Brand", foreign_keys=[brand_id])
    organization: Mapped["Organization | None"] = relationship(
        "Organization", foreign_keys=[organization_id]
    )

    def __repr__(self) -> str:
        """String representation."""
        return f"<BrandInvite(id={self.id}, email='{self.email}', accepted={self.accepted_at is not None})>"
