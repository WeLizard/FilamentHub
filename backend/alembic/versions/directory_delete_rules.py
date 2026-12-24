"""Deleting a printer or a brand lets go of the people who chose it.

Revision ID: directory_delete_rules
Revises: user_brand_link
"""

from alembic import op

revision = "directory_delete_rules"
down_revision = "user_brand_link"
branch_labels = None
depends_on = None

# (constraint, table, column, referred table). The database refused to delete a
# printer somebody had chosen as their own, and a brand somebody had asked to join.
LINKS = (
    ("users_printer_id_fkey", "users", "printer_id", "printers"),
    ("brand_requests_brand_id_fkey", "brand_requests", "brand_id", "brands"),
)


def _recreate(ondelete: str | None) -> None:
    for name, table, column, referred in LINKS:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete=ondelete)


def upgrade() -> None:
    _recreate("SET NULL")


def downgrade() -> None:
    _recreate(None)
