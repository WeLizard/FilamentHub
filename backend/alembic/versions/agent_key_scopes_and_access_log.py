"""Agent keys get scopes and an access log.

Additive only. Every existing key could only create catalog drafts, so it
receives exactly that scope and keeps working unchanged.
"""

import sqlalchemy as sa

from alembic import op

revision = "agent_key_scopes_access_log"
down_revision = "preset_form_defaults_fix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "catalog_curation_service_accounts",
        sa.Column("scopes", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.execute(
        "UPDATE catalog_curation_service_accounts SET scopes = '[\"catalog:draft\"]'"
    )

    op.create_table(
        "service_account_access_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "service_account_id",
            sa.Integer(),
            sa.ForeignKey("catalog_curation_service_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("route", sa.String(length=200), nullable=False),
        sa.Column("object_ref", sa.String(length=120), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_svc_access_log_account_time",
        "service_account_access_log",
        ["service_account_id", "occurred_at"],
    )
    op.create_index("ix_svc_access_log_time", "service_account_access_log", ["occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_svc_access_log_time", table_name="service_account_access_log")
    op.drop_index("ix_svc_access_log_account_time", table_name="service_account_access_log")
    op.drop_table("service_account_access_log")
    op.drop_column("catalog_curation_service_accounts", "scopes")
