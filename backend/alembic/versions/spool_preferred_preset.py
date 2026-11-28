"""Store the optional print preset selected for a physical spool."""

import sqlalchemy as sa

from alembic import op

revision = "spool_preferred_preset"
down_revision = "printer_conn_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_spools", sa.Column("preferred_preset_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_user_spools_preferred_preset_id",
        "user_spools",
        "presets",
        ["preferred_preset_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_user_spools_preferred_preset_id", "user_spools", ["preferred_preset_id"])


def downgrade() -> None:
    op.drop_index("ix_user_spools_preferred_preset_id", table_name="user_spools")
    op.drop_constraint("fk_user_spools_preferred_preset_id", "user_spools", type_="foreignkey")
    op.drop_column("user_spools", "preferred_preset_id")
