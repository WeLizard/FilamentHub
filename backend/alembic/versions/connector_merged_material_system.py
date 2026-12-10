"""Printer connectors remember the feed system they had before a card merge.

Schema only: one nullable column. A helper that was paired to a duplicate card
keeps naming its old feed system until it learns the new one; the server maps
that id to the connector's current system instead of refusing the helper.
"""

import sqlalchemy as sa

from alembic import op

revision = "connector_merged_system"
down_revision = "agent_proposal_brand_logo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "physical_printer_connectors",
        sa.Column("merged_material_system_id", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("physical_printer_connectors", "merged_material_system_id")
