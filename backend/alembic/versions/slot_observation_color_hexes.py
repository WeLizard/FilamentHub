"""Keep every colour of a spool of several colours that a printer reports for a slot.

Revision ID: slot_observation_color_hexes
Revises: slot_observation_material_name
"""

import sqlalchemy as sa

from alembic import op

revision = "slot_observation_color_hexes"
down_revision = "slot_observation_material_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "material_slot_observations",
        sa.Column("color_hexes", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("material_slot_observations", "color_hexes")
