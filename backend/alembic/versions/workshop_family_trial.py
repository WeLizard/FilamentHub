"""Family workshop trial: a group of people, invitations and shared printers."""

import sqlalchemy as sa

from alembic import op

revision = "workshop_family_trial"
down_revision = "feedback_message_plugin_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workshops",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "workshop_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "workshop_id",
            sa.Integer(),
            sa.ForeignKey("workshops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("share_spools", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("user_id", name="uq_workshop_members_user"),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_workshop_members_role"),
    )
    op.create_index("ix_workshop_members_workshop_id", "workshop_members", ["workshop_id"])
    op.create_table(
        "workshop_invites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "workshop_id",
            sa.Integer(),
            sa.ForeignKey("workshops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "invited_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_workshop_invites_role"),
    )
    op.create_index("ix_workshop_invites_email", "workshop_invites", ["email"])
    op.create_index("ix_workshop_invites_workshop", "workshop_invites", ["workshop_id"])
    op.create_table(
        "workshop_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workshop_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column(
            "actor_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("physical_printer_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_workshop_events_workshop_id", "workshop_events", ["workshop_id"])
    # A printer its owner shares with the workshop. Nullable: nothing is shared
    # until the owner says so, and existing rows need no backfill.
    op.add_column(
        "user_printer_devices",
        sa.Column(
            "workshop_id",
            sa.Integer(),
            sa.ForeignKey(
                "workshops.id", name="fk_user_printer_devices_workshop", ondelete="SET NULL"
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_user_printer_devices_workshop_id", "user_printer_devices", ["workshop_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_user_printer_devices_workshop_id", table_name="user_printer_devices")
    op.drop_constraint(
        "fk_user_printer_devices_workshop", "user_printer_devices", type_="foreignkey"
    )
    op.drop_column("user_printer_devices", "workshop_id")
    op.drop_index("ix_workshop_events_workshop_id", table_name="workshop_events")
    op.drop_table("workshop_events")
    op.drop_index("ix_workshop_invites_workshop", table_name="workshop_invites")
    op.drop_index("ix_workshop_invites_email", table_name="workshop_invites")
    op.drop_table("workshop_invites")
    op.drop_index("ix_workshop_members_workshop_id", table_name="workshop_members")
    op.drop_table("workshop_members")
    op.drop_table("workshops")
