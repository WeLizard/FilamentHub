"""Wire format of the Spoolman-compatible API.

Spoolman serializes spools, filaments, vendors, extra fields and their
websocket events with ``exclude_none=True``: an unset value is absent, never
``null``. Clients are written against that. Happy Hare reads
``filament.get("vendor", {}).get("name", "")`` and
``filament.get("color_hex", "").strip("#")``, so a ``null`` there raises, and
one such spool aborts its whole inventory refresh: no gate gets any data.

Projections keep ``None`` for internal consumers; this module drops it at the
wire, the same way FastAPI's ``jsonable_encoder(exclude_none=True)`` does:
``None`` values of mappings at every depth, list items are kept.
"""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse


def drop_none(value: Any) -> Any:
    """Return ``value`` without ``None`` mapping entries at any depth."""
    if isinstance(value, dict):
        return {key: drop_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, (list, tuple)):
        return [drop_none(item) for item in value]
    return value


class SpoolmanJSONResponse(JSONResponse):
    """JSON response shaped like Spoolman's: unset fields are omitted."""

    def render(self, content: Any) -> bytes:
        return super().render(drop_none(content))
