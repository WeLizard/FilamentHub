"""Add one-time recovery intents for existing printer connectors."""

import sqlalchemy as sa

from alembic import op

revision = "printer_conn_recovery"
down_revision = "printer_request_status_check"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "printer_connection_recoveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("connector_id", sa.Integer(), nullable=False),
        sa.Column("physical_printer_id", sa.Integer(), nullable=False),
        sa.Column("material_system_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("adapter_kind", sa.String(length=20), nullable=False),
        sa.Column("credential_hash", sa.String(length=64), nullable=False),
        sa.Column("credential_generation", sa.Integer(), nullable=True),
        sa.Column("source_instance_id", sa.String(length=200), nullable=False),
        sa.Column("node_instance_id", sa.String(length=100), nullable=True),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connector_id"], ["physical_printer_connectors.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["physical_printer_id"], ["user_printer_devices.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["material_system_id"], ["material_systems.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("connector_id", name="uq_printer_recovery_connector"),
        sa.UniqueConstraint("code_hash", name="uq_printer_recovery_code_hash"),
    )
    op.create_index(
        "ix_printer_connection_recoveries_user_id",
        "printer_connection_recoveries",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_printer_connection_recoveries_user_id",
        table_name="printer_connection_recoveries",
    )
    op.drop_table("printer_connection_recoveries")
