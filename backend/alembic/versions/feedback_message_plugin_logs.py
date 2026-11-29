"""Store encrypted plugin logs on individual feedback messages."""

import sqlalchemy as sa

from alembic import op

revision = "feedback_message_plugin_logs"
down_revision = "filament_corrections_v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "feedback_messages", sa.Column("plugin_log", sa.Text(), nullable=True)
    )
    op.add_column(
        "feedback_messages", sa.Column("plugin_log_size", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        "ck_feedback_message_plugin_log_size",
        "feedback_messages",
        "plugin_log_size IS NULL OR (plugin_log_size > 0 AND plugin_log_size <= 65536)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_feedback_message_plugin_log_size", "feedback_messages", type_="check"
    )
    op.drop_column("feedback_messages", "plugin_log_size")
    op.drop_column("feedback_messages", "plugin_log")
