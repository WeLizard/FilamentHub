"""Agent proposals: drafts an administrator accepts or rejects.

Additive only: one new table, nothing existing changes.
"""

import sqlalchemy as sa

from alembic import op

revision = "agent_proposals"
down_revision = "agent_key_scopes_access_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=True),
        sa.Column("target_ref", sa.String(length=64), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column(
            "reviewed_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_ref", sa.String(length=64), nullable=True),
        sa.Column(
            "created_by_service_account_id",
            sa.Integer(),
            sa.ForeignKey("catalog_curation_service_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "created_by_service_account_id", "idempotency_key", name="uq_agent_proposal_idem"
        ),
        sa.CheckConstraint(
            "kind IN ('feedback_reply', 'campaign', 'correction_resolution', "
            "'orca_schema_placement', 'log_issue')",
            name="ck_agent_proposal_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'superseded', 'expired')",
            name="ck_agent_proposal_status",
        ),
    )
    op.create_index("ix_agent_proposal_status_time", "agent_proposals", ["status", "created_at"])
    op.create_index(
        "ix_agent_proposal_target", "agent_proposals", ["kind", "target_type", "target_ref"]
    )
    op.create_index(
        "ix_agent_proposal_account_time",
        "agent_proposals",
        ["created_by_service_account_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_proposal_account_time", table_name="agent_proposals")
    op.drop_index("ix_agent_proposal_target", table_name="agent_proposals")
    op.drop_index("ix_agent_proposal_status_time", table_name="agent_proposals")
    op.drop_table("agent_proposals")
