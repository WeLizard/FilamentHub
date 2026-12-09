"""Drafts an agent files for an administrator: a reply, a broadcast, a decision.

Nothing here reaches users by itself. A proposal is accepted only by the
administrator's own action (sending the reply, confirming the broadcast,
resolving the request) or, for advice-only kinds, by an explicit "accept".
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base

PROPOSAL_KINDS = (
    "feedback_reply",
    "campaign",
    "correction_resolution",
    "orca_schema_placement",
    "log_issue",
)
PROPOSAL_STATUSES = ("pending", "accepted", "rejected", "superseded", "expired")


class AgentProposal(Base):
    __tablename__ = "agent_proposals"
    __table_args__ = (
        UniqueConstraint(
            "created_by_service_account_id", "idempotency_key", name="uq_agent_proposal_idem"
        ),
        CheckConstraint(
            "kind IN ('feedback_reply', 'campaign', 'correction_resolution', "
            "'orca_schema_placement', 'log_issue', 'brand_logo')",
            name="ck_agent_proposal_kind",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'superseded', 'expired')",
            name="ck_agent_proposal_status",
        ),
        Index("ix_agent_proposal_status_time", "status", "created_at"),
        Index("ix_agent_proposal_target", "kind", "target_type", "target_ref"),
        Index("ix_agent_proposal_account_time", "created_by_service_account_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # What the proposal is about: feedback, correction_request,
    # orca_schema_observation or log_group; none for a broadcast.
    target_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What the administrator's action produced, e.g. the broadcast's public id
    # between its preview and its confirmation.
    result_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_service_account_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_curation_service_accounts.id", ondelete="CASCADE"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
