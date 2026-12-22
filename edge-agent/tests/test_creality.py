"""Creality printers on stock firmware, read by Edge over their status channel.

``printing_k1c_2025.json`` is FilamentHub's own capture of a K1C 2025 with a
CFS; the ``boxsinfo_*`` answers are written by hand (see the fixtures' README).
The fake printer here speaks the channel as that capture and OrcaSlicer's code
describe it: the whole status first, then changes, a heartbeat that must be
answered, and the slots only when asked.
"""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fake_websocket import accept, receive_text, send_message

from filamenthub_edge.config import NodeConfig
from filamenthub_edge.errors import ConfigurationError, HttpRequestError, ProviderUnavailable
from filamenthub_edge.node import build_connection
from filamenthub_edge.providers import creality
from filamenthub_edge.providers.creality import CrealityProvider
from filamenthub_edge.state import EdgeState
from filamenthub_edge.usage import capture_usage_events

FIXTURES = Path(__file__).parent / "fixtures" / "creality"
MAC = "020000000001"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


K1C = fixture("printing_k1c_2025.json")


class FakeInfo:
    """``GET /info`` of the printer's web server."""

    def __init__(self, answer: Any = None, error: Exception | None = None) -> None:
        self.answer = K1C["info"] if answer is None else answer
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def request(self, method: str, path: str, **_kwargs: Any):  # noqa: ANN201
        self.calls.append((method, path))
        if self.error is not None:
            raise self.error
        return 200, self.answer, {}


class FakeCreality:
    def __init__(
        self,
        *,
        status: dict[str, Any] | None = None,
        changes: list[dict[str, Any]] | None = None,
        boxes: dict[str, Any] | None = None,
        heartbeat: bool = False,
        hangs_up: bool = False,
    ) -> None:
        self.status = status
        self.changes = changes or []
        self.boxes = boxes
        self.heartbeat = heartbeat
        self.hangs_up = hangs_up
        self.path = ""
        self.received: list[bytes] = []

    def connect(self, host: str, port: int, *, device: str, timeout: float):  # noqa: ANN201
        self.port = port
        client, server = socket.socketpair()
        client.settimeout(timeout)
        threading.Thread(target=self.serve, args=(server,), daemon=True).start()
        return client, ("192.168.1.50", port)

    def serve(self, sock: socket.socket) -> None:
        try:
            self.path = accept(sock)
            if self.status is not None:
                send_message(sock, self.status)
            for change in self.changes:
                send_message(sock, change)
            if self.heartbeat:
                send_message(sock, {"ModeCode": "heart_beat"})
            while True:
                text = receive_text(sock)
                if text is None or self.hangs_up:
                    return
                self.received.append(text)
                if text == b"ok":
                    self.heartbeat = False
                if self.heartbeat and len(self.received) > 1:
                    return  # The firmware drops a client that does not answer it.
                if not self.heartbeat and self.boxes is not None:
                    send_message(sock, self.boxes)
        except (ConnectionError, OSError):
            pass
        finally:
            sock.close()


def provider(printer: FakeCreality, info: FakeInfo | None = None) -> CrealityProvider:
    return CrealityProvider(
        "192.168.1.50",
        timeout=3,
        connect=printer.connect,
        http_client=info or FakeInfo(),  # type: ignore[arg-type]
    )


class CrealityTest(unittest.TestCase):
    def test_a_printing_k1c_with_a_cfs_is_read_as_the_plugin_reads_it(self) -> None:
        printer = FakeCreality(
            status=K1C["status"], changes=K1C["deltas"], boxes={"boxsInfo": K1C["boxsInfo"]}
        )
        info = FakeInfo()
        snapshot = provider(printer, info).observe()

        self.assertEqual(info.calls, [("GET", "/info")])
        self.assertEqual((printer.port, printer.path), (9999, "/"))
        # The slots are asked for; no command is ever sent.
        self.assertEqual(
            [json.loads(text) for text in printer.received],
            [{"method": "get", "params": {"boxsInfo": 1}}],
        )
        self.assertEqual(snapshot.device_identity, ("creality_mac", MAC))
        self.assertEqual(snapshot.capabilities, ["read", "presence", "consumption"])
        self.assertEqual(snapshot.printer["state"], "printing")
        self.assertEqual(snapshot.printer["job_name"], "sample_part_PLA_1h17m46s.gcode")
        self.assertEqual(snapshot.printer["progress_percent"], 45)
        # The changes that followed the status are part of the reading.
        self.assertEqual(snapshot.printer["current_layer"], 9)
        assert snapshot.usage is not None
        self.assertEqual(snapshot.usage["filament_used_mm"], 5207.0)
        self.assertEqual(snapshot.usage["duration_s"], 2524.0)
        # The capture ends after the CFS's second slot: the rest is unknown, not empty.
        self.assertFalse(snapshot.slot_topology_complete)
        self.assertEqual(
            [(s["provider_index"], s["present"], s.get("material")) for s in snapshot.slots],
            [
                (0, True, "PLA"),
                (1, True, "PLA"),
                (2, None, None),
                (3, None, None),
                (255, True, "TPU"),
            ],
        )

    def test_the_heartbeat_is_answered_or_the_printer_hangs_up(self) -> None:
        printer = FakeCreality(
            status=K1C["status"], boxes=fixture("boxsinfo_selected.json"), heartbeat=True
        )
        snapshot = provider(printer).observe()

        self.assertIn(b"ok", printer.received)
        self.assertEqual([s["provider_index"] for s in snapshot.slots], [0, 1, 2, 3, 255])
        self.assertTrue(snapshot.slot_topology_complete)

    def test_a_printer_without_a_cfs_is_reported_without_slots(self) -> None:
        status = {**fixture("status_idle_k1c.json"), "cfsConnect": 0}
        started = time.monotonic()
        with patch.object(creality, "NO_CFS_REPLY_SECONDS", 0.2):
            snapshot = provider(FakeCreality(status=status)).observe()

        # It never answers the slot question, and is not waited for in vain.
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual((snapshot.slots, snapshot.slot_topology_complete), ([], False))
        self.assertEqual(snapshot.printer["state"], "idle")
        self.assertEqual(snapshot.usage, {"state": "standby", "filament_used_mm": 0.0})

    def test_slots_listed_late_after_saying_there_is_no_cfs_are_not_lost(self) -> None:
        # SPARKX i7 sends cfsConnect 0 first and its slots in the same session.
        status = {**fixture("status_idle_k1c.json"), "cfsConnect": 0}
        snapshot = provider(
            FakeCreality(status=status, boxes=fixture("boxsinfo_selected.json"))
        ).observe()
        self.assertEqual(len(snapshot.slots), 5)

    def test_a_printer_that_hangs_up_after_its_status_is_still_read(self) -> None:
        snapshot = provider(FakeCreality(status=K1C["status"], hangs_up=True)).observe()
        self.assertEqual(snapshot.printer["state"], "printing")
        self.assertEqual(snapshot.slots, [])

    def test_a_job_is_charged_to_the_slot_the_printer_selected(self) -> None:
        state = EdgeState(instance_id="fh-edge-creality-01", last_snapshot_sequence=1)
        state.desired_snapshot = {
            "slots": [
                {"index": 1, "spool": {"id": 42}, "usage_route_proof": "proof"},
                {"index": 3, "spool": {"id": 43}, "usage_route_proof": "proof"},
            ]
        }
        events: list[dict[str, Any]] = []
        for minute, (code, used) in enumerate(((1, 5170), (1, 5900), (2, 6470))):
            status = {**K1C["status"], "state": code, "usedMaterialLength": used}
            printer = FakeCreality(status=status, boxes=fixture("boxsinfo_selected.json"))
            events += capture_usage_events(
                state,
                provider(printer).observe(),
                observed_at=f"2026-12-22T10:0{minute}:00+00:00",
            )

        self.assertEqual([event["outcome"] for event in events], ["completed"])
        (item,) = events[0]["items"]
        # Only what was printed while Edge was watching, and as the printer measured it.
        self.assertEqual((item["slot_index"], item["spool_id"]), (1, 42))
        self.assertAlmostEqual(item["used_length_mm"], 1300.0)
        self.assertNotIn("estimate_source", item)

    def test_a_printer_that_cannot_be_read_publishes_nothing(self) -> None:
        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise ConnectionRefusedError()

        silent = CrealityProvider(
            "192.168.1.50",
            timeout=1,
            connect=refuse,
            http_client=FakeInfo(),  # type: ignore[arg-type]
        )
        answering = FakeCreality(status=K1C["status"])
        cases = [
            (silent, "did not answer"),
            (provider(answering, FakeInfo(error=HttpRequestError("down"))), "did not answer"),
            (provider(answering, FakeInfo({"model": "K1C"})), "MAC address"),
            (provider(answering, FakeInfo({"mac": "00:00:00:00:00:00"})), "MAC address"),
            (provider(FakeCreality(status=None, hangs_up=True)), "did not answer"),
            (provider(FakeCreality(status={"connectionCount": 1}, hangs_up=True)), "status"),
        ]
        for source, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ProviderUnavailable, reason):
                source.observe()


class CrealityConfigTest(unittest.TestCase):
    def load(self, entry: dict[str, Any]) -> NodeConfig:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "options.json"
            path.write_text(json.dumps({"connections": [entry]}), encoding="utf-8")
            with patch.dict("os.environ", {"FH_EDGE_OPTIONS_FILE": str(path)}, clear=True):
                return NodeConfig.load()

    def test_a_printer_is_named_by_its_address_alone(self) -> None:
        config = self.load(
            {"id": "k2", "adapter": "creality", "printer_url": "192.168.1.50"}
        ).connections[0]

        self.assertEqual(
            (config.material_provider, config.moonraker_url),
            ("creality", "ws://192.168.1.50:9999"),
        )
        self.assertIsInstance(
            build_connection(config, store=None, state=None).provider,  # type: ignore[arg-type]
            CrealityProvider,
        )

    def test_settings_that_do_not_apply_fail_closed(self) -> None:
        base = {"id": "k2", "adapter": "creality", "printer_url": "192.168.1.50"}
        for extra in (
            {"access_code": "123456"},
            {"password": "secret"},
            {"username": "maker"},
            {"serial_number": "ABC12345"},
            {"check_code": "a1b2c3d4"},
            {"moonraker_api_key": "secret"},
            {"material_provider": "legacy"},
            {"printer_url": "http://192.168.1.50/"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ConfigurationError):
                self.load({**base, **extra})


if __name__ == "__main__":
    unittest.main()
