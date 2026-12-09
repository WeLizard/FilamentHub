"""Text moderation by language and audience: review flags, word substitutes, word severity.

Additive only. ``bad_words.severity`` defaults to "hard", which is what every
existing row meant. The one seeded substitute is "negro" (black in Spanish and
Portuguese), whose rejection on sync started this work. Presets the old word
filter refused are checked again on upgrade; the downgrade does not undo
that, because it only moves them to a moderator's queue.
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "text_review_and_substitutes"
down_revision = "user_printer_limit_notice"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "bad_words",
        sa.Column("severity", sa.String(length=10), nullable=False, server_default="hard"),
    )

    op.create_table(
        "text_review_flags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(length=80), nullable=False),
        sa.Column("text_snapshot", sa.Text(), nullable=False),
        sa.Column("matched_word", sa.String(length=100), nullable=True),
        sa.Column("language", sa.String(length=10), nullable=True),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column(
            "author_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "resolved_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_text_review_flags_entity", "text_review_flags", ["entity_type", "entity_id"]
    )
    op.create_index(
        "ix_text_review_flags_status_created", "text_review_flags", ["status", "created_at"]
    )

    substitutes = op.create_table(
        "word_substitutes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("word", sa.String(length=100), nullable=False, unique=True),
        sa.Column("native_languages", sa.JSON(), nullable=False),
        sa.Column("substitute_ru", sa.String(length=100), nullable=False),
        sa.Column("substitute_en", sa.String(length=100), nullable=False),
        sa.Column("substitute_zh", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.bulk_insert(
        substitutes,
        [
            {
                "word": "negro",
                "native_languages": ["es", "pt"],
                "substitute_ru": "Чёрный",
                "substitute_en": "Black",
                "substitute_zh": "黑色",
            }
        ],
    )

    _recheck_word_rejected_presets()


# Codes the old filter rejected with; a moderator's own rejection carries
# moderated_by and is left alone.
_OLD_WORD_REJECTIONS = ("ERR_BAD_WORDS", "ERR_REPEATED_CHARS")


def recheck_preset(
    name: str | None, description: str | None, reason: str | None, admin
) -> str | None:
    """New moderation reason for a preset the old word filter refused, or None to leave it.

    Still refused by the new filter, or refused for another reason: None.
    Otherwise the preset goes to a moderator (pending) rather than straight to
    the catalogue, because the old filter stopped before the settings check
    ever ran.
    """
    from app.services.text_moderation import check_text

    if not reason or not any(code in reason for code in _OLD_WORD_REJECTIONS):
        return None
    verdicts = [
        check_text(name, "preset_name", admin),
        check_text(description, "preset_description", admin),
    ]
    if any(v.is_rejected for v in verdicts):
        return None
    flags = [
        {
            "code": "WARN_TEXT_NEEDS_REVIEW",
            "params": {"field_name": v.field_name, "word": v.word, "language": v.language},
            "severity": "medium",
        }
        for v in verdicts
        if v.needs_review
    ]
    return json.dumps(
        {
            "code": "ERR_PRESET_REQUIRES_MANUAL_REVIEW",
            "params": {"risk_score": 0, "flags_count": len(flags)},
            "flags": flags,
        },
        ensure_ascii=False,
    )


def _recheck_word_rejected_presets() -> None:
    from app.services.text_moderation import AdminWords

    bind = op.get_bind()
    admin = AdminWords()
    for word, language, severity in bind.execute(
        sa.text("SELECT word, language, severity FROM bad_words")
    ):
        bucket = admin.hard if (severity or "hard") == "hard" else admin.soft
        bucket.setdefault(language or "ru", set()).add(word.strip().lower())

    rows = bind.execute(
        sa.text(
            "SELECT id, name, description, moderation_reason FROM presets "
            "WHERE moderation_status = 'rejected' AND moderated_by IS NULL "
            "AND moderation_reason IS NOT NULL"
        )
    ).fetchall()
    for preset_id, name, description, reason in rows:
        new_reason = recheck_preset(name, description, reason, admin)
        if new_reason is not None:
            bind.execute(
                sa.text(
                    "UPDATE presets SET moderation_status = 'pending', moderation_reason = :reason "
                    "WHERE id = :id"
                ),
                {"reason": new_reason, "id": preset_id},
            )


def downgrade() -> None:
    op.drop_table("word_substitutes")
    op.drop_index("ix_text_review_flags_status_created", table_name="text_review_flags")
    op.drop_index("ix_text_review_flags_entity", table_name="text_review_flags")
    op.drop_table("text_review_flags")
    op.drop_column("bad_words", "severity")
