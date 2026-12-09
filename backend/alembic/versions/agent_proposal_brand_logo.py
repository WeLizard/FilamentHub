"""Agent proposals: allow the brand_logo kind.

Schema only: the kind check gains one value. Nothing existing changes.
"""

from alembic import op

revision = "agent_proposal_brand_logo"
down_revision = "agent_proposals"
branch_labels = None
depends_on = None

_OLD = "'feedback_reply', 'campaign', 'correction_resolution', 'orca_schema_placement', 'log_issue'"
_NEW = _OLD + ", 'brand_logo'"


def upgrade() -> None:
    op.drop_constraint("ck_agent_proposal_kind", "agent_proposals", type_="check")
    op.create_check_constraint("ck_agent_proposal_kind", "agent_proposals", f"kind IN ({_NEW})")


def downgrade() -> None:
    op.execute("DELETE FROM agent_proposals WHERE kind = 'brand_logo'")
    op.drop_constraint("ck_agent_proposal_kind", "agent_proposals", type_="check")
    op.create_check_constraint("ck_agent_proposal_kind", "agent_proposals", f"kind IN ({_OLD})")
