"""Track use of an invitation for email confirmation separately from brand acceptance."""

import sqlalchemy as sa

from alembic import op

revision = "brand_invite_registration"
down_revision = "catalog_curation_rework"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "brand_invites",
        sa.Column("registration_verified_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("brand_invites", "registration_verified_at")
