"""Printers on the open SDCP protocol, read over the local network.

SDCP (Smart Device Control Protocol) is Chitu Systems' open LAN protocol.
This provider knows the protocol, not a brand: any FDM printer that speaks it
is read the same way. The known devices are Elegoo's Centauri and Centauri
Carbon; the Centauri Carbon 2 speaks Elegoo's MQTT interface instead
(``elegoo_mqtt.py``). What a message means is read by ``_sdcp.py`` and
``_canvas.py``, copies of the OrcaSlicer plugin's own modules; this module
only holds the connection. Both are held to the fixtures in
``edge-agent/tests/fixtures/sdcp``.

Sources. Every field read here is named in at least one of them; an item
marked "not confirmed" is not.

[spec]  cbd-tech/SDCP-Smart-Device-Control-Protocol-V3.0.0 @ f9772157,
        "SDCP(Smart Device Control Protocol)_V3.0.0_EN.md": the WebSocket at
        ``ws://<printer>:3030/websocket`` (l. 13, 34), the topics
        ``sdcp/{request,response,status,attributes}/<MainboardID>`` (l. 41-47),
        the status object (l. 136-158), command 0 status and 1 attributes
        (l. 302, 341), ``Ack`` 0 for success (l. 252).
[link]  elegooofficial/elegoo-link @ ec2d2269 (Elegoo's own LAN library),
        ``src/lan/adapters/elegoo_fdm_cc/elegoo_fdm_cc_message_adapter.cpp``:
        machine and print status codes of FDM firmware (l. 19-61), the request
        envelope (l. 85-106), a file transfer giving way to the second machine
        status (l. 564-600), ``PrintInfo`` fields (l. 742-752), temperatures
        (l. 821-828), ``MainboardID`` and ``FirmwareVersion`` with multi-colour
        support from firmware 1.2 (l. 835-898), the CANVAS answer (l. 902-947),
        the commands 0, 1 and 324 (l. 975-1001) and a reply in ``Data.Data``
        with ``Ack`` (l. 353-410).
[orca]  OrcaSlicer/OrcaSlicer @ 7cdc829a, ``src/slic3r/Utils/ElegooLink.cpp``:
        the request envelope with ``From`` 1 (l. 1121-1137).
[ha]    danielcherubini/elegoo-homeassistant @ ce9c1559,
        ``custom_components/elegoo_printer/sdcp/models/status.py`` l. 185-194:
        FDM firmware counts ``CurrentTicks`` / ``TotalTicks`` in seconds.
[tiger] TigerTag-Project/TigerTag-Studio-Manager issue #41 (2026-10-08): a
        status and attributes capture of a Centauri Carbon on V1.4.49.

Not confirmed on a printer of FilamentHub's own: the whole provider. Not
confirmed by any source: the meaning of print status codes 23-26, read here
as a running job.

Edge sends the printer only read commands: 1 (attributes), 0 (status) and, on
firmware with multi-colour support, 324 (CANVAS). A command the firmware does
not know may stop its daemon, so nothing else is sent.

The printer counts no filament. It keeps the file it printed and gives it out on
its web server once the print is over (while it prints it answers 500), so a job
is counted when it has ended, by ``job_usage.py``.

[dl]    danielcherubini/elegoo-homeassistant, ``gcode/download.py``: the file is
        served at the path the status names, ``http://<printer>:3030/local/<name>``,
        without a login; seen on a Centauri Carbon with firmware V1.4.49.
"""

from __future__ import annotations

import secrets
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from ..errors import HttpRequestError, JobFileError, ProviderUnavailable
from ..job_usage import JobFileUsage, run_id
from ..state import EdgeState
from ._canvas import canvas_feed
from ._lan import WebSocketLink, connect_local, local_http_client
from ._sdcp import (
    SDCP_CAPABILITIES,
    SDCP_CMD_ATTRIBUTES,
    SDCP_CMD_CANVAS,
    SDCP_CMD_STATUS,
    SDCP_IDENTITY_KIND,
    SDCP_PATH,
    SDCP_PORT,
    sdcp_attributes,
    sdcp_canvas_supported,
    sdcp_ended_job_state,
    sdcp_job_file,
    sdcp_mainboard_id,
    sdcp_message,
    sdcp_request,
    sdcp_response,
    sdcp_status,
    sdcp_topic,
)
from ._sdcp import sdcp_printer as build_printer
from .base import ProviderSnapshot
from .job_file import REFUSED, read_job_lengths

MAX_MESSAGE_BYTES = 256 * 1024
# How long the printer may take for one answer once the link is open.
REPLY_SECONDS = 4.0
NO_ANSWER = "SDCP printer did not answer"
NO_STATUS = "SDCP printer answered without its status"
NO_IDENTITY = "SDCP printer did not report its mainboard ID"

__all__ = ["SdcpProvider", "build_printer"]


def _request(command: int, request_id: str, board: str = "") -> bytes:
    stamp = int(time.time() * 1000)
    return str(sdcp_request(command, request_id, stamp, board)).encode("utf-8")


class SdcpProvider:
    def __init__(
        self,
        host: str,
        *,
        port: int = SDCP_PORT,
        timeout: float,
        connect: Callable[..., Any] = connect_local,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._connect = connect
        self._usage = JobFileUsage(self._job_lengths)
        self._stopping: Callable[[], bool] = lambda: False

    def capabilities(self) -> list[str]:
        return list(SDCP_CAPABILITIES)

    def follow_stop(self, stopping: Callable[[], bool]) -> None:
        self._stopping = stopping

    def capture_usage(self, state: EdgeState, *, observed_at: str) -> list[dict[str, Any]]:
        return self._usage.capture(state, observed_at=observed_at)

    def _job_lengths(self, file: str) -> dict[str, Any]:
        client = local_http_client(
            self._host, self._port, device="SDCP printer", timeout=self._timeout
        )
        try:
            return read_job_lengths(client, urllib.parse.quote(file), stopping=self._stopping)
        except HttpRequestError as exc:
            raise JobFileError(REFUSED, final=True) from exc

    def read(self) -> dict[str, Any]:
        """One reading: the board ID, status, attributes and CANVAS answer, if asked."""
        deadline = time.monotonic() + self._timeout
        try:
            sock, sockaddr = self._connect(
                self._host, self._port, device="SDCP printer", timeout=self._timeout
            )
        except OSError as exc:
            raise ProviderUnavailable(NO_ANSWER) from exc
        link = WebSocketLink(sock, name="SDCP printer", max_message_bytes=MAX_MESSAGE_BYTES)
        reading: dict[str, Any] = {
            "board": "",
            "status": None,
            "attributes": None,
            "canvas": None,
            "canvas_asked": False,
            "canvas_done": False,
        }
        canvas_request = ""
        try:
            link.open(str(sockaddr[0]), self._port, SDCP_PATH, deadline)
            for command in (SDCP_CMD_ATTRIBUTES, SDCP_CMD_STATUS):
                link.send(_request(command, secrets.token_hex(16)))
            reply_deadline = min(deadline, time.monotonic() + REPLY_SECONDS)
            while not self._finished(reading, canvas_request):
                try:
                    payload = link.message(reply_deadline)
                except TimeoutError:
                    break
                if payload is None:
                    break
                self._take(reading, payload, canvas_request)
                if (
                    not canvas_request
                    and reading["board"]
                    and reading["status"] is not None
                    and sdcp_canvas_supported(reading["attributes"], reading["status"])
                ):
                    canvas_request = secrets.token_hex(16)
                    reading["canvas_asked"] = True
                    link.send(_request(SDCP_CMD_CANVAS, canvas_request, reading["board"]))
                    reply_deadline = min(deadline, time.monotonic() + REPLY_SECONDS)
            link.close()
        except (OSError, ValueError) as exc:
            if reading["status"] is None:
                raise ProviderUnavailable(NO_ANSWER) from exc
        finally:
            try:
                sock.close()
            except OSError:
                pass
        if reading["status"] is None:
            raise ProviderUnavailable(NO_STATUS)
        if not reading["board"]:
            raise ProviderUnavailable(NO_IDENTITY)
        return reading

    @staticmethod
    def _finished(reading: dict[str, Any], canvas_request: str) -> bool:
        if reading["status"] is None or reading["attributes"] is None:
            return False
        if canvas_request:
            return bool(reading["canvas_done"])
        return not sdcp_canvas_supported(reading["attributes"], reading["status"])

    @staticmethod
    def _take(reading: dict[str, Any], payload: bytes, canvas_request: str) -> None:
        message = sdcp_message(payload)
        kind = sdcp_topic(message)
        status = sdcp_status(message)
        attributes = sdcp_attributes(message)
        if kind == "status" and status is not None:
            reading["status"] = status
            reading["board"] = reading["board"] or sdcp_mainboard_id(message.get("MainboardID"))
        elif kind == "attributes" and attributes is not None:
            reading["attributes"] = attributes
            reading["board"] = sdcp_mainboard_id(attributes.get("MainboardID")) or reading["board"]
        elif kind == "response" and canvas_request:
            data = message.get("Data")
            if isinstance(data, dict) and data.get("RequestID") == canvas_request:
                # A refused request (Ack other than 0) ends the wait without slots.
                reading["canvas_done"] = True
                reading["canvas"] = sdcp_response(message, canvas_request)

    def observe(self) -> ProviderSnapshot:
        reading = self.read()
        slots, complete = canvas_feed(
            reading["canvas"],
            None,
            # Older firmware has no CANVAS to ask about: the printer feeds its own spool.
            reading["canvas"] is not None or not reading["canvas_asked"],
        )
        snapshot = ProviderSnapshot(
            printer=build_printer(reading["status"]),
            slots=slots,
            slot_topology_complete=complete,
            capabilities=self.capabilities(),
            # The board ID comes from the printer itself, not from a setting.
            device_identity=(SDCP_IDENTITY_KIND, reading["board"]),
        )
        self._usage.observed(
            snapshot,
            file=sdcp_job_file(reading["status"]),
            run=run_id(reading["status"].get("PrintInfo"), "TaskId"),
            ended_state=sdcp_ended_job_state(reading["status"]),
        )
        return snapshot
