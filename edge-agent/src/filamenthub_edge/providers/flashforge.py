"""Flashforge observations over the printer's LAN HTTP API.

The stock firmware of the Adventurer 5M / 5M Pro (firmware 2.x+), AD5X and
Creator 5 / 5 Pro exposes an undocumented HTTP API on port 8898 only while
LAN mode is enabled. Every request carries the printer serial number and the
check code shown on the printer's network screen. Field meanings follow the
community reference (Parallel-7/flashforge-api-docs: 5M 3.2.7, AD5X 1.2.1,
Creator 5 1.9.2) and still need confirmation on more firmware builds.

The AD5X and Creator 5 report a four-slot material station; the 5M series
feeds a single spool and reports only the material set on the printer.
Older models (Adventurer 3/4, Guider, Finder) speak a different TCP protocol
without material data and are not handled here.

The printer measures no filament. It reports the slicer's estimate for the
whole job and the print progress; the two make a running figure, marked as an
estimate, and the slot that is feeding is named. Where the printer leaves a
doubt about that slot, no slot is named and nothing is charged to a spool.

What the answers mean is read by the OrcaSlicer plugin's code, copied into
``_flashforge.py``; this module asks the printer and builds Edge's snapshot.
"""

from __future__ import annotations

from typing import Any

from ..errors import HttpRequestError, ProviderUnavailable
from ..http import JsonHttpClient
from ._flashforge import (
    FLASHFORGE_CAPABILITIES,
    FLASHFORGE_IDENTITY_KIND,
    flashforge_detail_body,
    flashforge_detail_result,
    flashforge_printer,
    flashforge_serial,
    flashforge_slots,
    flashforge_usage,
)
from .base import ProviderSnapshot

_FAILURES = {
    "auth": "Flashforge rejected the serial number or check code",
    "lan_mode": "Flashforge LAN mode is off",
    "invalid": "Flashforge LAN API returned an error",
}


class FlashforgeProvider:
    def __init__(
        self,
        base_url: str,
        *,
        serial_number: str,
        check_code: str,
        timeout: float,
        http_client: JsonHttpClient | None = None,
    ) -> None:
        self.http = http_client or JsonHttpClient(base_url, allow_http=True, timeout=timeout)
        self.serial_number = flashforge_serial(serial_number)
        if not self.serial_number:
            raise ValueError("invalid Flashforge serial number")
        self._check_code = check_code

    def capabilities(self) -> list[str]:
        # Edge only reads, so a station's slots are never "write" here.
        return list(FLASHFORGE_CAPABILITIES)

    def _detail(self) -> dict[str, Any]:
        try:
            status, decoded, _ = self.http.request(
                "POST",
                "/detail",
                payload=flashforge_detail_body(self.serial_number, self._check_code),
            )
        except HttpRequestError as exc:
            raise ProviderUnavailable("Flashforge LAN API did not answer") from exc
        detail, failure = flashforge_detail_result(status, decoded)
        if failure is not None:
            raise ProviderUnavailable(_FAILURES[failure])
        return detail

    def observe(self) -> ProviderSnapshot:
        detail = self._detail()
        slots, complete = flashforge_slots(detail)
        return ProviderSnapshot(
            printer=flashforge_printer(detail),
            slots=slots,
            slot_topology_complete=complete,
            capabilities=self.capabilities(),
            usage=flashforge_usage(detail),
            # The printer accepted this exact serial number, which makes it
            # device-read identity evidence rather than a configured label.
            device_identity=(FLASHFORGE_IDENTITY_KIND, self.serial_number),
        )
