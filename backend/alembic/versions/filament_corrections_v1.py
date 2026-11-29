"""Persist user filament correction requests and backfill admin notifications."""

import sqlalchemy as sa

from alembic import op

revision = "filament_corrections_v1"
down_revision = "spool_preferred_preset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "filament_correction_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "filament_id",
            sa.Integer(),
            sa.ForeignKey("filaments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("filament_name", sa.String(200), nullable=False),
        sa.Column("link", sa.String(500), nullable=True),
        sa.Column("request_message", sa.Text(), nullable=False),
        sa.Column("requester_name", sa.String(200), nullable=False),
        sa.Column("source_urls", sa.JSON(), nullable=False),
        sa.Column("dedupe_key", sa.String(64), nullable=False),
        sa.Column("original_color_hex", sa.String(7), nullable=True),
        sa.Column("original_transparency", sa.Boolean(), nullable=True),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.Column(
            "resolved_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'rejected')", name="ck_fcr_status"
        ),
        sa.UniqueConstraint("dedupe_key", name="uq_fcr_dedupe_key"),
    )
    op.create_index("ix_fcr_status_created", "filament_correction_requests", ["status", "created_at", "id"])

    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    n.id,
                    n.link,
                    n.extra_data,
                    n.created_at,
                    row_number() OVER (
                        PARTITION BY
                            n.link,
                            n.extra_data ->> 'request_message',
                            n.extra_data ->> 'requester_name',
                            n.created_at
                        ORDER BY n.id
                    ) AS delivery_number
                FROM notifications AS n
                JOIN users AS recipient ON recipient.id = n.user_id
                WHERE n.title = 'filament_common_edit_requested'
                  AND recipient.role = 'admin'
                  AND n.extra_data ->> 'filament_id' ~ '^[0-9]+$'
                  AND (
                      length(n.extra_data ->> 'filament_id') < 10
                      OR n.extra_data ->> 'filament_id' <= '2147483647'
                  )
            )
            INSERT INTO filament_correction_requests (
                filament_id,
                filament_name,
                link,
                request_message,
                requester_name,
                source_urls,
                dedupe_key,
                original_color_hex,
                original_transparency,
                created_at
            )
            SELECT
                f.id,
                coalesce(r.extra_data ->> 'filament_name', 'Удалённый филамент'),
                r.link,
                coalesce(r.extra_data ->> 'request_message', ''),
                coalesce(r.extra_data ->> 'requester_name', 'Неизвестный пользователь'),
                coalesce((
                    SELECT json_agg(rtrim(url[1], '.,;:!?)]'))
                    FROM regexp_matches(r.extra_data ->> 'request_message', '(https?://[^[:space:]<>]+)', 'g') AS urls(url)
                ), '[]'::json),
                md5(concat_ws(chr(31), r.extra_data ->> 'filament_id', r.link, r.extra_data ->> 'requester_name', r.extra_data ->> 'request_message', r.created_at::text)),
                f.color_hex,
                CASE
                    WHEN f.id IS NULL THEN NULL
                    WHEN f.visual_settings ->> 'transparency' = 'true' THEN true
                    ELSE false
                END,
                r.created_at
            FROM ranked AS r
            LEFT JOIN filaments AS f
                ON f.id = (r.extra_data ->> 'filament_id')::integer
            WHERE r.delivery_number = 1
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_fcr_status_created", table_name="filament_correction_requests")
    op.drop_table("filament_correction_requests")
