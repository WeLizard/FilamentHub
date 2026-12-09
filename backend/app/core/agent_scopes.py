"""What an agent key may do.

A scope is listed here only once a route checks it: a box in the key editor
that grants nothing would mislead the administrator.
"""

from typing import Literal

CATALOG_DRAFT = "catalog:draft"

AgentScope = Literal["catalog:draft"]
ALL_SCOPES: tuple[str, ...] = (CATALOG_DRAFT,)
