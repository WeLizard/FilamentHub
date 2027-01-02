"""Store proposal rework metadata and scoped return ownership."""

import sqlalchemy as sa

from alembic import op

revision = "catalog_curation_rework"
down_revision = "directory_delete_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "catalog_curation_proposals",
        sa.Column("rework", sa.JSON(), nullable=True),
    )
    op.add_column(
        "catalog_curation_proposals",
        sa.Column(
            "returned_to_service_account_id",
            sa.Integer(),
            sa.ForeignKey("catalog_curation_service_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("catalog_curation_proposals", "returned_to_service_account_id")
    op.drop_column("catalog_curation_proposals", "rework")
