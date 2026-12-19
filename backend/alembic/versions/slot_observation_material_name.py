"""Keep the material name a printer reports for a slot beside its material type.

Revision ID: slot_observation_material_name
Revises: agent_connect_requests
"""

import sqlalchemy as sa

from alembic import op

revision = "slot_observation_material_name"
down_revision = "agent_connect_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "material_slot_observations",
        sa.Column("material_name", sa.String(80), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("material_slot_observations", "material_name")
