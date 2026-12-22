"""Hand the count over in mid-print only between helpers that can be compared.

A connector remembers whether its reports say where in the print the filament
was used. A kept report remembers which spools sat in their slots when it came,
and when to try again after charging it failed.

Revision ID: printer_usage_positions
Revises: printer_usage_waiting
"""

import sqlalchemy as sa

from alembic import op

revision = "printer_usage_positions"
down_revision = "printer_usage_waiting"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "physical_printer_connectors",
        sa.Column("usage_positioned", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("printer_usage_waiting", sa.Column("spools_in_slot", sa.JSON(), nullable=True))
    op.add_column(
        "printer_usage_waiting",
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("printer_usage_waiting", "retry_at")
    op.drop_column("printer_usage_waiting", "spools_in_slot")
    op.drop_column("physical_printer_connectors", "usage_positioned")
