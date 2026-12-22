"""Keep the usage reports of a second helper until the first one has had its say.

Revision ID: printer_usage_waiting
Revises: status_spoolman_connected
"""

import sqlalchemy as sa

from alembic import op

revision = "printer_usage_waiting"
down_revision = "status_spoolman_connected"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "printer_usage_waiting",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "connector_id",
            sa.Integer(),
            sa.ForeignKey("physical_printer_connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_instance_id", sa.String(100), nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("job_id", sa.String(200), nullable=False),
        sa.Column("file_name", sa.String(500), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("clock_offset_s", sa.Float(), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "connector_id", "source_instance_id", "event_id", name="uq_printer_usage_waiting_event"
        ),
    )
    op.create_index(
        "ix_printer_usage_waiting_job",
        "printer_usage_waiting",
        ["connector_id", "job_id", "received_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_printer_usage_waiting_job", table_name="printer_usage_waiting")
    op.drop_table("printer_usage_waiting")
