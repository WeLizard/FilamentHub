"""A small group of people with one set of printers and spools (trial "family" workshop).

Ownership does not move: a printer, its keys and addresses, a spool and a preset
stay with the account that added them. Membership opens everything the members
own to all of them; leaving takes one's own back.
"""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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
    from app.models.user import User

WORKSHOP_ROLE_ADMIN = "admin"
WORKSHOP_ROLE_MEMBER = "member"
WORKSHOP_ROLES = (WORKSHOP_ROLE_ADMIN, WORKSHOP_ROLE_MEMBER)
# Trial limit of the family workshop (owner decision 2026-12-02).
WORKSHOP_MAX_MEMBERS = 4


class Workshop(Base):
    __tablename__ = "workshops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Encrypted HMAC key the members' plugins use for a second, workshop-wide
    # printer identity, so a printer one member connected is recognised when
    # another connects it too. Made on first use.
    printer_discovery_key: Mapped[str | None] = mapped_column(String(300), nullable=True)

    members: Mapped[list["WorkshopMember"]] = relationship(
        "WorkshopMember", back_populates="workshop", cascade="all, delete-orphan"
    )
    invites: Mapped[list["WorkshopInvite"]] = relationship(
        "WorkshopInvite", back_populates="workshop", cascade="all, delete-orphan"
    )


class WorkshopMember(Base):
    __tablename__ = "workshop_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workshop_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workshops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # One workshop per person: the unique key is the person alone.
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default=WORKSHOP_ROLE_MEMBER)
    # Not read since 2026-12-09: a member's spools are always common. Kept so
    # the release needs no migration.
    share_spools: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_workshop_members_user"),
        CheckConstraint("role IN ('admin', 'member')", name="ck_workshop_members_role"),
    )

    workshop: Mapped["Workshop"] = relationship("Workshop", back_populates="members")
    user: Mapped["User"] = relationship("User")


class WorkshopInvite(Base):
    """An invitation addressed to an e-mail; the person accepts it signed in."""

    __tablename__ = "workshop_invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workshop_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workshops.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default=WORKSHOP_ROLE_MEMBER)
    invited_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('admin', 'member')", name="ck_workshop_invites_role"),
        Index("ix_workshop_invites_email", "email"),
        Index("ix_workshop_invites_workshop", "workshop_id"),
    )

    workshop: Mapped["Workshop"] = relationship("Workshop", back_populates="invites")


class WorkshopEvent(Base):
    """Who changed the composition of a workshop or what it shares, and when."""

    __tablename__ = "workshop_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Kept after the workshop is gone: the record is about the people.
    workshop_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    target_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    physical_printer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
