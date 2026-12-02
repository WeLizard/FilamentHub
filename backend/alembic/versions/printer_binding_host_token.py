"""Keep the address-only token of a printer connection, to tell one machine reached two ways."""

import sqlalchemy as sa

from alembic import op

revision = "printer_binding_host_token"
down_revision = "workshop_family_trial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable and filled as clients report it: connections seen before this
    # release have none until their next sync.
    op.add_column(
        "printer_connection_bindings",
        sa.Column("host_token", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_pcb_user_host_token", "printer_connection_bindings", ["user_id", "host_token"]
    )


def downgrade() -> None:
    op.drop_index("ix_pcb_user_host_token", table_name="printer_connection_bindings")
    op.drop_column("printer_connection_bindings", "host_token")
