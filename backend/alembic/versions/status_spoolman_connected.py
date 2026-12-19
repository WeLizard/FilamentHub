"""Remember whether Moonraker reaches FilamentHub through its [spoolman] section.

Revision ID: status_spoolman_connected
Revises: slot_observation_color_hexes
"""

import sqlalchemy as sa

from alembic import op

revision = "status_spoolman_connected"
down_revision = "slot_observation_color_hexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "physical_printer_status_observations",
        sa.Column("spoolman_connected", sa.Boolean(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("physical_printer_status_observations", "spoolman_connected")
