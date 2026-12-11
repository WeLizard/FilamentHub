"""Agent connect requests: an agent asks for a key, an administrator approves by code.

Revision ID: agent_connect_requests
Revises: workshop_printer_identity
"""

import sqlalchemy as sa

from alembic import op

revision = "agent_connect_requests"
down_revision = "workshop_printer_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_connect_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_code", sa.String(8), nullable=False),
        sa.Column("device_code_hash", sa.String(64), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("requested_scopes", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("client_ip", sa.String(45), nullable=True),
        sa.Column("country_code", sa.String(2), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "service_account_id",
            sa.Integer(),
            sa.ForeignKey("catalog_curation_service_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_connect_user_code", "agent_connect_requests", ["user_code"], unique=True)
    op.create_index(
        "ix_agent_connect_device_hash", "agent_connect_requests", ["device_code_hash"], unique=True
    )
    op.create_index(
        "ix_agent_connect_status_expires", "agent_connect_requests", ["status", "expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_agent_connect_status_expires", table_name="agent_connect_requests")
    op.drop_index("ix_agent_connect_device_hash", table_name="agent_connect_requests")
    op.drop_index("ix_agent_connect_user_code", table_name="agent_connect_requests")
    op.drop_table("agent_connect_requests")
