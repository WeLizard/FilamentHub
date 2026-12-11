"""An agent's request for a key, approved by an administrator on the site.

The agent starts the request and keeps a secret half (the device code); the
administrator sees only a short code to compare with what the agent showed.
On approval the key is derived from the device code, so the cleartext key is
never stored here and never passes through the administrator's hands.
"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base

CONNECT_PENDING = "pending"
CONNECT_APPROVED = "approved"
CONNECT_REJECTED = "rejected"


class AgentConnectRequest(Base):
    __tablename__ = "agent_connect_requests"
    __table_args__ = (
        Index("ix_agent_connect_user_code", "user_code", unique=True),
        Index("ix_agent_connect_device_hash", "device_code_hash", unique=True),
        Index("ix_agent_connect_status_expires", "status", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Eight characters without the look-alikes 0/O and 1/I, shown as XXXX-XXXX.
    user_code: Mapped[str] = mapped_column(String(8), nullable=False)
    # sha256 of the device code: finds the request when the agent asks for its key.
    device_code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # sha256 of the key the device code becomes; copied to the account on approval.
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Written by the agent itself: shown to the administrator as untrusted text.
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    requested_scopes: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=CONNECT_PENDING, server_default=CONNECT_PENDING
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    service_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog_curation_service_accounts.id", ondelete="SET NULL"), nullable=True
    )
    # When the agent picked up its key; a second pickup is refused.
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
