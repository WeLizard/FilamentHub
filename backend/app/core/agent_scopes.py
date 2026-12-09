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

AgentScope = Literal[
    "catalog:draft", "feedback:read", "corrections:read", "orca_schema:read", "logs:read"
]
ALL_SCOPES: tuple[str, ...] = (
    CATALOG_DRAFT, FEEDBACK_READ, CORRECTIONS_READ, ORCA_SCHEMA_READ, LOGS_READ
)

# Requests per minute for one key, shared by all its routes.
READ_LIMIT_PER_MINUTE = 120
WRITE_LIMIT_PER_MINUTE = 30
