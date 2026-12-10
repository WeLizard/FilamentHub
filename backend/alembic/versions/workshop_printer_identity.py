"""Workshops get a shared printer discovery key and identities keyed by it.

Schema only: a nullable key column on workshops and an empty table. Members'
plugins send a second identity token keyed by the workshop, so a printer one
member connected is recognised when another member connects it.
"""

import sqlalchemy as sa

from alembic import op

revision = "workshop_printer_identity"
down_revision = "connector_merged_system"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workshops", sa.Column("printer_discovery_key", sa.String(300), nullable=True))
    op.create_table(
        "workshop_printer_identities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "workshop_id", sa.Integer(),
            sa.ForeignKey("workshops.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "physical_printer_id", sa.Integer(),
            sa.ForeignKey("user_printer_devices.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("token", sa.String(64), nullable=False),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
        ),
        sa.UniqueConstraint("workshop_id", "kind", "token", name="uq_workshop_printer_identity_token"),
    )
    op.create_index(
        "ix_workshop_printer_identities_physical_printer_id",
        "workshop_printer_identities",
        ["physical_printer_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_workshop_printer_identities_physical_printer_id", "workshop_printer_identities")
    op.drop_table("workshop_printer_identities")
    op.drop_column("workshops", "printer_discovery_key")
