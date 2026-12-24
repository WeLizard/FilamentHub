"""Tie the active brand of a user to an existing brand.

Revision ID: user_brand_link
Revises: printer_distinct_pairs
"""

from alembic import op

revision = "user_brand_link"
down_revision = "printer_distinct_pairs"
branch_labels = None
depends_on = None

CONSTRAINT = "fk_users_brand_id_brands"


def upgrade() -> None:
    # The model always declared this link, the database never had it: deleting a
    # brand left its people pointing at a brand that no longer exists.
    op.execute(
        "UPDATE users SET brand_id = NULL WHERE brand_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM brands WHERE brands.id = users.brand_id)"
    )
    op.create_foreign_key(
        CONSTRAINT, "users", "brands", ["brand_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, "users", type_="foreignkey")
