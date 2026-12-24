"""Find the observations of a slot or a spool without reading the whole table.

Revision ID: slot_observation_indexes
Revises: printer_usage_positions
"""

from alembic import op

revision = "slot_observation_indexes"
down_revision = "printer_usage_positions"
branch_labels = None
depends_on = None

TABLE = "material_slot_observations"


def upgrade() -> None:
    op.create_index("ix_material_slot_obs_slot", TABLE, ["material_slot_id"])
    op.create_index("ix_material_slot_obs_spool", TABLE, ["spool_id"])


def downgrade() -> None:
    op.drop_index("ix_material_slot_obs_spool", table_name=TABLE)
    op.drop_index("ix_material_slot_obs_slot", table_name=TABLE)
