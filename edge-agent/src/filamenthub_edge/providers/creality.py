"""Creality printers on stock firmware, read over the local network.

The K1 and K2 families, the newer Ender-3 models and their relatives keep a
WebSocket without a login on port 9999. The printer sends its whole status to
a new client by itself, then only what changed; asked for ``boxsInfo``, it
lists the slots of its CFS. ``GET /info`` on port 80 names the MAC address the
printer is recognised by. What a message means is read by ``_creality.py``, a
copy of the OrcaSlicer plugin's own module, where the sources of every field
are given; this module only holds the connection.

Edge sends the printer two things: the question about its slots and the answer
to its heartbeat, without which it drops the client. No command is sent.

The printer measures the filament a job has used, one figure for all colours.
As in the plugin, a stretch is charged when the same slot was feeding at both
readings. A switch away and back between them is not seen: the printer counts
no colour changes, and Edge has no copy of the job's G-code to count them from.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from ..errors import HttpRequestError, ProviderUnavailable
from ..http import JsonHttpClient
from ._creality import (
    CREALITY_CAPABILITIES,
    CREALITY_HEARTBEAT_REPLY,
    CREALITY_IDENTITY_KIND,
    CREALITY_INFO_PORT,
    CREALITY_MAX_FRAME_BYTES,
    CREALITY_SLOT_QUERY,
    CREALITY_WS_PORT,
    creality_is_heartbeat,
    creality_mac,
    creality_message,
    creality_printer,
    creality_slots,
    creality_usage,
)
from ._lan import WebSocketLink, connect_local, local_http_client
from .base import ProviderSnapshot

DEVICE = "Creality printer"
# How long the printer may take to list its slots. A printer that says no CFS is
# connected lists none, or, like the SPARKX i7, a little later.
SLOTS_REPLY_SECONDS = 3.0
NO_CFS_REPLY_SECONDS = 2.0
NO_ANSWER = "Creality printer did not answer"
NO_STATUS = "Creality printer answered without its status"
NO_IDENTITY = "Creality printer did not report its MAC address"


class CrealityProvider:
    def __init__(
        self,
        host: str,
        *,
        port: int = CREALITY_WS_PORT,
        timeout: float,
        connect: Callable[..., Any] = connect_local,
        http_client: JsonHttpClient | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._connect = connect
        self._http = http_client

    def capabilities(self) -> list[str]:
        return list(CREALITY_CAPABILITIES)

    def _mac(self) -> str:
        """Which printer is at this address now; asked before every reading."""
        client = self._http or local_http_client(
            self._host, CREALITY_INFO_PORT, device=DEVICE, timeout=self._timeout
        )
        try:
            _status, info, _headers = client.request("GET", "/info")
        except HttpRequestError as exc:
            raise ProviderUnavailable(NO_ANSWER) from exc
        mac = str(creality_mac(info))
        if not mac:
            raise ProviderUnavailable(NO_IDENTITY)
        return mac

    def read(self) -> dict[str, Any]:
        """The printer's status, and its ``boxsInfo`` answer when it gave one."""
        deadline = time.monotonic() + self._timeout
        try:
            sock, sockaddr = self._connect(
                self._host, self._port, device=DEVICE, timeout=self._timeout
            )
        except OSError as exc:
            raise ProviderUnavailable(NO_ANSWER) from exc
        link = WebSocketLink(sock, name=DEVICE, max_message_bytes=CREALITY_MAX_FRAME_BYTES)
        status: dict[str, Any] = {}
        boxes: dict[str, Any] | None = None
        try:
            link.open(str(sockaddr[0]), self._port, "/", deadline)
            link.send(json.dumps(CREALITY_SLOT_QUERY, separators=(",", ":")).encode("ascii"))
            slots_deadline = min(deadline, time.monotonic() + SLOTS_REPLY_SECONDS)
            while boxes is None or "state" not in status:
                payload = link.message(slots_deadline if "state" in status else deadline)
                if payload is None:
                    break
                message = creality_message(payload)
                if message is None:
                    continue
                if creality_is_heartbeat(message):
                    link.send(CREALITY_HEARTBEAT_REPLY.encode("ascii"))
                    continue
                if "boxsInfo" in message:
                    boxes = {"boxsInfo": message.pop("boxsInfo")}
                status.update(message)
                if message.get("cfsConnect") == 0:
                    slots_deadline = min(slots_deadline, time.monotonic() + NO_CFS_REPLY_SECONDS)
            link.close()
        except (OSError, ValueError) as exc:
            # A printer that lists no slots in time, or hangs up after its
            # status, has still been read.
            if not status:
                raise ProviderUnavailable(NO_ANSWER) from exc
        finally:
            try:
                sock.close()
            except OSError:
                pass
        if "state" not in status:
            raise ProviderUnavailable(NO_STATUS)
        return {"status": status, "boxes": boxes}

    def observe(self) -> ProviderSnapshot:
        mac = self._mac()
        reading = self.read()
        slots, complete = creality_slots(reading["boxes"])
        return ProviderSnapshot(
            printer=creality_printer(reading["status"]),
            slots=slots,
            slot_topology_complete=complete,
            capabilities=self.capabilities(),
            usage=creality_usage(reading["status"]),
            device_identity=(CREALITY_IDENTITY_KIND, mac),
        )
