"""The Elegoo Centauri Carbon 2 over Elegoo's own MQTT interface.

The Centauri Carbon 2 does not speak SDCP. It runs an MQTT broker and answers
a JSON API on topics named after its serial number; Elegoo's own LAN library
keeps it as a separate adapter from SDCP. What a message means is read by
``_elegoo_mqtt.py`` and ``_canvas.py``, copies of the OrcaSlicer plugin's own
modules; this module only holds the connection. Both are held to the fixtures
in ``edge-agent/tests/fixtures/elegoo_mqtt``.

Sources. Every field read here is named in at least one of them; an item
marked "not confirmed" is not.

[link]  elegooofficial/elegoo-link @ ec2d2269 (Elegoo's own LAN library):
        ``src/lan/adapters/elegoo_fdm_cc2/elegoo_fdm_cc2_protocol.cpp``: one
        client id ``1_PC_<4 digits>`` per printer for the client's life and
        request id ``<client>_req`` (l. 15-17), the broker on TCP 1883 (l. 25),
        the serial number from ``GET /system/info`` with the access code as
        ``X-Token`` header and query, default "123456" (l. 68-101), user
        ``elegoo`` with the access code as password (l. 150-186), the topics
        (l. 198-232) and the register answer with ``client_id`` and ``error``
        "ok" or "too many clients" (l. 248-290);
        ``src/lan/protocols/mqtt_protocol.cpp``: a clean session, and the same
        client id registered again on every connection (l. 160-161, 236-247);
        ``src/lan/adapters/elegoo_fdm_cc2/elegoo_fdm_cc2_message_adapter.cpp``:
        ``machine_status.status`` / ``sub_status`` (l. 639-960),
        ``print_status`` (l. 973-985), ``extruder``, ``heater_bed`` and
        ``ztemperature_sensor`` (l. 1004-1029), the methods 1002 status and
        2005 CANVAS (l. 1391-1423).
[orca]  OrcaSlicer/OrcaSlicer @ 7cdc829a,
        ``resources/web/elegoolink/lan_service_web/index.html`` (Elegoo's
        bundled panel): requests ``{"method", "id"}`` and the method
        ``GetMonoFilamentInfo`` = 1061 answered by ``mono_filament_info``.

Not confirmed on a printer of FilamentHub's own: the whole provider. Not
confirmed by a source: reading power-loss recovery (machine status 15) as a
paused job.

Edge only reads: it registers as a client, asks for methods 1002, 2005 and,
without CANVAS, 1061, and leaves. It keeps one client id for the printer, as
Elegoo's library does, so its readings never take another client's place.

The printer names no length while it prints. It keeps the file it printed and
gives it out on its web server once the print is over (while it prints it does
not answer), so a job is counted when it has ended, by ``job_usage.py``.

[dl]    danielcherubini/elegoo-homeassistant, ``gcode/download.py`` and
        ``docs/CC2_PROTOCOL.md``: ``GET /download`` on port 80 with the access
        code as ``X-Token`` and the bare name as ``file_name``; the whole file
        every time.
"""

from __future__ import annotations

import secrets
import struct
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from ..errors import HttpRequestError, JobFileError, ProviderUnavailable
from ..http import JsonHttpClient
from ..job_usage import JobFileUsage, run_id
from ..state import EdgeState
from ._canvas import canvas_feed, canvas_units
from ._elegoo_mqtt import (
    ELEGOO_MQTT_CANVAS,
    ELEGOO_MQTT_CAPABILITIES,
    ELEGOO_MQTT_HTTP_PORT,
    ELEGOO_MQTT_IDENTITY_KIND,
    ELEGOO_MQTT_MONO_FILAMENT,
    ELEGOO_MQTT_PORT,
    ELEGOO_MQTT_STATUS,
    ELEGOO_MQTT_USERNAME,
    elegoo_mqtt_access_code,
    elegoo_mqtt_canvas_info,
    elegoo_mqtt_message,
    elegoo_mqtt_mono_filament,
    elegoo_mqtt_printer,
    elegoo_mqtt_register_payload,
    elegoo_mqtt_register_result,
    elegoo_mqtt_request,
    elegoo_mqtt_system_serial,
    elegoo_mqtt_topics,
)
from ._lan import (
    MqttLink,
    connect_local,
    local_http_client,
    mqtt_field,
    mqtt_publish_body,
    mqtt_published,
)
from .base import ProviderSnapshot
from .job_file import REFUSED, read_job_lengths

MAX_PACKET_BYTES = 512 * 1024
REPLY_SECONDS = 4.0
NO_ANSWER = "Elegoo printer did not answer"
ACCESS_REFUSED = "Elegoo printer rejected the access code"
BUSY = "Elegoo printer already serves as many clients as it allows"
NO_IDENTITY = "Elegoo printer did not report its serial number"
INVALID = "Elegoo printer gave an unexpected answer"
_SERIAL_FAILURES = {"auth": ACCESS_REFUSED, "identity": NO_IDENTITY}


def checked_access_code(value: str | None) -> str:
    """The code to log in with; empty means the printer's default code.

    It travels in an HTTP header, a query and the MQTT login, so anything
    that cannot be such a code is refused rather than sent.
    """
    code = str(elegoo_mqtt_access_code(value))
    if not code:
        raise ValueError("invalid Elegoo access code")
    return code


class ElegooMqttProvider:
    def __init__(
        self,
        host: str,
        *,
        port: int = ELEGOO_MQTT_PORT,
        access_code: str | None,
        timeout: float,
        connect: Callable[..., Any] = connect_local,
        http_client: JsonHttpClient | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._access_code = checked_access_code(access_code)
        self._timeout = timeout
        self._connect = connect
        self._http = http_client
        # One client for the printer's whole life here, as Elegoo's library keeps.
        self._client_id = f"1_PC_{1000 + secrets.randbelow(9000)}"
        self._usage = JobFileUsage(self._job_lengths)
        self._stopping: Callable[[], bool] = lambda: False

    def capabilities(self) -> list[str]:
        return list(ELEGOO_MQTT_CAPABILITIES)

    def follow_stop(self, stopping: Callable[[], bool]) -> None:
        self._stopping = stopping

    def capture_usage(self, state: EdgeState, *, observed_at: str) -> list[dict[str, Any]]:
        return self._usage.capture(state, observed_at=observed_at)

    def _http_client(self) -> JsonHttpClient:
        return self._http or local_http_client(
            self._host, ELEGOO_MQTT_HTTP_PORT, device="Elegoo printer", timeout=self._timeout
        )

    def _job_lengths(self, file: str) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {"X-Token": self._access_code, "file_name": file}, quote_via=urllib.parse.quote, safe=""
        )
        try:
            return read_job_lengths(
                self._http_client(),
                f"/download?{query}",
                headers={"X-Token": self._access_code},
                stopping=self._stopping,
            )
        except HttpRequestError as exc:
            raise JobFileError(REFUSED, final=True) from exc

    def _serial(self) -> str:
        """The serial number the printer reports for this access code."""
        client = self._http_client()
        token = urllib.parse.quote(self._access_code, safe="")
        try:
            _status, answer, _headers = client.request(
                "GET", f"/system/info?X-Token={token}", headers={"X-Token": self._access_code}
            )
        except HttpRequestError as exc:
            if exc.status_code in {401, 403}:
                raise ProviderUnavailable(ACCESS_REFUSED) from exc
            raise ProviderUnavailable(NO_ANSWER) from exc
        serial, failure = elegoo_mqtt_system_serial(answer)
        if not serial:
            raise ProviderUnavailable(_SERIAL_FAILURES.get(failure, INVALID))
        return str(serial)

    def read(self) -> dict[str, Any]:
        """One reading: ``{"serial", "answers"}`` keyed by method."""
        serial = self._serial()
        names = elegoo_mqtt_topics(serial, self._client_id)
        deadline = time.monotonic() + self._timeout
        try:
            sock, _sockaddr = self._connect(
                self._host, self._port, device="Elegoo printer", timeout=self._timeout
            )
        except OSError as exc:
            raise ProviderUnavailable(NO_ANSWER) from exc
        link = MqttLink(sock, name="Elegoo", max_packet_bytes=MAX_PACKET_BYTES)
        answers: dict[int, dict[str, Any]] = {}
        try:
            link.send(
                0x10,
                mqtt_field(b"MQTT")
                + bytes([4, 0xC2])
                + struct.pack("!H", 60)
                + mqtt_field(self._client_id.encode("ascii"))
                + mqtt_field(ELEGOO_MQTT_USERNAME.encode("ascii"))
                + mqtt_field(self._access_code.encode("utf-8")),
            )
            header, connack = link.packet(deadline)
            if header >> 4 != 2 or len(connack) < 2:
                raise ProviderUnavailable(INVALID)
            if connack[1] in {4, 5}:
                raise ProviderUnavailable(ACCESS_REFUSED)
            if connack[1] != 0:
                raise ProviderUnavailable(INVALID)
            link.send(
                0x82,
                struct.pack("!H", 1)
                + b"".join(
                    mqtt_field(names[name].encode("utf-8")) + b"\x00"
                    for name in ("register_response", "response")
                ),
            )
            while link.packet(deadline)[0] >> 4 != 9:
                pass
            self._publish(link, names["register"], elegoo_mqtt_register_payload(self._client_id))
            self._exchange(link, names, answers, deadline)
            try:
                sock.sendall(b"\xe0\x00")
            except OSError:
                pass
        except (OSError, ValueError) as exc:
            if ELEGOO_MQTT_STATUS not in answers:
                raise ProviderUnavailable(NO_ANSWER) from exc
        finally:
            try:
                sock.close()
            except OSError:
                pass
        if ELEGOO_MQTT_STATUS not in answers:
            raise ProviderUnavailable(NO_ANSWER)
        return {"serial": serial, "answers": answers}

    @staticmethod
    def _publish(link: MqttLink, topic: str, text: str) -> None:
        link.send(0x30, mqtt_publish_body(topic, text.encode("utf-8")))

    def _exchange(
        self,
        link: MqttLink,
        names: dict[str, str],
        answers: dict[int, dict[str, Any]],
        deadline: float,
    ) -> None:
        """Register, then ask for status, CANVAS and, without CANVAS, the single spool."""
        asked: tuple[int, int] | None = None
        reply_deadline = min(deadline, time.monotonic() + REPLY_SECONDS)
        while True:
            try:
                header, body = link.packet(reply_deadline)
            except TimeoutError:
                # What the printer answered in time is still a reading.
                return
            received = mqtt_published(header, body)
            if received is None:
                continue
            topic, payload, packet_id = received
            if packet_id is not None:
                link.send(0x40, packet_id)
            message = elegoo_mqtt_message(payload)
            if message is None:
                continue
            if topic == names["register_response"] and asked is None:
                outcome = elegoo_mqtt_register_result(message, self._client_id)
                if outcome is None:
                    continue
                if outcome == "busy":
                    raise ProviderUnavailable(BUSY)
                if outcome != "ok":
                    raise ProviderUnavailable(INVALID)
                asked = (1, ELEGOO_MQTT_STATUS)
            elif topic == names["response"] and asked is not None:
                result = message.get("result")
                if message.get("id") != asked[0] or not isinstance(result, dict):
                    continue
                if result.get("error_code", 0) == 0:
                    answers[asked[1]] = result
                if asked[1] == ELEGOO_MQTT_STATUS:
                    asked = (2, ELEGOO_MQTT_CANVAS)
                elif asked[1] == ELEGOO_MQTT_CANVAS and not canvas_units(
                    elegoo_mqtt_canvas_info(answers.get(ELEGOO_MQTT_CANVAS))
                ):
                    # Without CANVAS the printer names its single spool.
                    asked = (3, ELEGOO_MQTT_MONO_FILAMENT)
                else:
                    return
            else:
                continue
            reply_deadline = min(deadline, time.monotonic() + REPLY_SECONDS)
            self._publish(link, names["request"], elegoo_mqtt_request(*asked))

    def observe(self) -> ProviderSnapshot:
        reading = self.read()
        answers = reading["answers"]
        canvas = elegoo_mqtt_canvas_info(answers.get(ELEGOO_MQTT_CANVAS))
        slots, complete = canvas_feed(
            canvas,
            elegoo_mqtt_mono_filament(answers.get(ELEGOO_MQTT_MONO_FILAMENT)),
            canvas is not None,
        )
        snapshot = ProviderSnapshot(
            printer=elegoo_mqtt_printer(answers[ELEGOO_MQTT_STATUS]),
            slots=slots,
            slot_topology_complete=complete,
            capabilities=self.capabilities(),
            # The serial number comes from the printer itself, for this access code.
            device_identity=(ELEGOO_MQTT_IDENTITY_KIND, reading["serial"]),
        )
        # The printer keeps the file under the job's own name.
        self._usage.observed(
            snapshot,
            file=snapshot.printer.get("job_name"),
            run=run_id(answers[ELEGOO_MQTT_STATUS].get("print_status"), "uuid"),
        )
        return snapshot
