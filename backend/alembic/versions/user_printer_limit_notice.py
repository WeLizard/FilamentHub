"""Remember that a person was told, once, about the free tier's printer boundary."""

import sqlalchemy as sa

from alembic import op

revision = "user_printer_limit_notice"
down_revision = "printer_binding_host_token"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable, no backfill: nobody has been told yet.
    op.add_column(
        "users",
        sa.Column("printer_limit_notice_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "printer_limit_notice_at")
