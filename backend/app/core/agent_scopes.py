"""What an agent key may do.

A scope is listed here only once a route checks it: a box in the key editor
that grants nothing would mislead the administrator.
"""

from typing import Literal

CATALOG_DRAFT = "catalog:draft"
FEEDBACK_READ = "feedback:read"
CORRECTIONS_READ = "corrections:read"
ORCA_SCHEMA_READ = "orca_schema:read"
LOGS_READ = "logs:read"
PROPOSALS_WRITE = "proposals:write"

AgentScope = Literal[
    "catalog:draft",
    "feedback:read",
    "corrections:read",
    "orca_schema:read",
    "logs:read",
    "proposals:write",
]
ALL_SCOPES: tuple[str, ...] = (
    CATALOG_DRAFT, FEEDBACK_READ, CORRECTIONS_READ, ORCA_SCHEMA_READ, LOGS_READ, PROPOSALS_WRITE
)

# Requests per minute for one key, shared by all its routes.
READ_LIMIT_PER_MINUTE = 120
WRITE_LIMIT_PER_MINUTE = 30

# Proposals one key may file in 24 hours; campaigns are the ones users would see.
PROPOSALS_PER_DAY = 200
CAMPAIGN_PROPOSALS_PER_DAY = 20
