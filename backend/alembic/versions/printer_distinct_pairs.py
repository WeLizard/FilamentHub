"""Remember that two printer cards are different machines.

Revision ID: printer_distinct_pairs
Revises: slot_observation_indexes
"""

import sqlalchemy as sa

from alembic import op

revision = "printer_distinct_pairs"
down_revision = "slot_observation_indexes"
branch_labels = None
depends_on = None

TABLE = "printer_distinct_pairs"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column(
            "first_printer_id",
            sa.Integer(),
            sa.ForeignKey("user_printer_devices.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "second_printer_id",
            sa.Integer(),
            sa.ForeignKey("user_printer_devices.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(op.f("ix_printer_distinct_pairs_second_printer_id"), TABLE, ["second_printer_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
