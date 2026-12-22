"""Provider contract used by every Edge packaging surface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ProviderSnapshot:
    printer: dict[str, Any]
    slots: list[dict[str, Any]]
    slot_topology_complete: bool
    capabilities: list[str]
    usage: dict[str, Any] | None = None
    inventory_key_digest: str | None = None
    device_identity: tuple[str, str] | None = None


class EdgeProvider(Protocol):
    """What the runtime needs of a printer connection.

    A provider may also define ``capture_usage(state, *, observed_at)`` to keep
    books of its own instead of handing over one running counter, and
    ``follow_stop(stopping)`` to learn whether Edge is stopping while it reads
    something long.
    """

    def observe(self) -> ProviderSnapshot: ...

    def capabilities(self) -> list[str]: ...
