"""Prusa printers read by Edge over PrusaLink, their local HTTP API.

The answers are the fixtures shared with the OrcaSlicer plugin, built by hand
from the firmware that writes them. The printer here is a real HTTP server on
the loopback address whose login check follows each firmware: Buddy asks for
Digest without ``qop``, Prusa-Link on a Raspberry Pi for ``MD5-sess``.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

from job_files import bgcode, settled

from filamenthub_edge.config import NodeConfig
from filamenthub_edge.errors import ConfigurationError, ProviderUnavailable
from filamenthub_edge.node import build_connection
from filamenthub_edge.providers.prusalink import PrusaLinkProvider
from filamenthub_edge.state import EdgeState

FIXTURES = Path(__file__).parent / "fixtures" / "prusalink"
BUDDY_SERIAL = "10589-3742441632176154"
PASSWORD = "pa55 word"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


class FakePrusa:
    """``digest`` and ``key`` say which logins this firmware takes."""

    def __init__(self, *, buddy: bool = True, digest: bool = True, key: bool = True) -> None:
        self.buddy, self.digest, self.key = buddy, digest, key
        self.user = "maker" if buddy else "owner"
        self.nonce = 1
        self.uses = 0
        self.nonce_lasts = 1000
        self.requests: list[tuple[str, int]] = []
        self.keys_sent = 0
        self.files: dict[str, bytes] = {}
        self.answers: dict[str, Any] = (
            {
                "/api/version": fixture("buddy_version.json"),
                "/api/v1/info": fixture("buddy_info.json"),
                "/api/v1/status": fixture("buddy_status_printing.json"),
                "/api/v1/job": fixture("buddy_job.json"),
                "/api/printer": fixture("buddy_printer.json"),
            }
            if buddy
            else {
                "/api/version": fixture("prusalink_version.json"),
                "/api/v1/info": fixture("prusalink_info.json"),
                "/api/v1/status": fixture("prusalink_status_idle.json"),
            }
        )

    @property
    def paths(self) -> list[str]:
        """What was read, refused attempts left out."""
        return [path for path, code in self.requests if code != 401]

    def challenge(self) -> str:
        if self.buddy:
            return f'Digest realm="Printer API", nonce="n{self.nonce}", stale=false'
        return (
            'Digest realm="Administrator",qop="auth",algorithm="MD5-sess",'
            f'nonce="n{self.nonce}",opaque="op4que"'
        )

    def digest_ok(self, header: str, path: str) -> bool:
        fields = {
            name: quoted or bare
            for name, quoted, bare in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header)
        }
        nonce = f"n{self.nonce}"
        if fields.get("nonce") != nonce or fields.get("uri") != path:
            return False
        self.uses += 1
        if self.uses > self.nonce_lasts:
            self.nonce, self.uses = self.nonce + 1, 0
            return False
        realm = "Printer API" if self.buddy else "Administrator"
        secret, target = md5(f"{self.user}:{realm}:{PASSWORD}"), md5(f"GET:{path}")
        if self.buddy:
            expected = md5(f"{secret}:{nonce}:{target}")
        else:
            secret = md5(f"{secret}:{nonce}:{fields['cnonce']}")
            expected = md5(f"{secret}:{nonce}:{fields['nc']}:{fields['cnonce']}:auth:{target}")
        return fields.get("username") == self.user and fields.get("response") == expected

    def allowed(self, headers: Any, path: str) -> int:
        key, authorization = headers.get("X-Api-Key"), headers.get("Authorization")
        if key is not None:
            self.keys_sent += 1
            if self.key and key == PASSWORD:
                return 200
            return 401 if self.buddy else 403
        if self.digest and authorization and self.digest_ok(authorization, path):
            return 200
        return 401

    def __enter__(self) -> FakePrusa:
        printer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                code = printer.allowed(self.headers, self.path)
                file = printer.files.get(self.path)
                answer = printer.answers.get(self.path) if file is None else True
                if code == 200 and answer is None:
                    code = 404
                if code == 200 and answer == 204:
                    code = 204
                printer.requests.append((self.path, code))
                # Buddy refuses in plain text, not JSON.
                body = json.dumps(answer).encode() if code == 200 else b"%d: refused" % code
                if code == 200 and file is not None:
                    body = file
                self.send_response(code)
                if code == 401 and printer.digest:
                    self.send_header("WWW-Authenticate", 'Basic realm="decoy"')
                    self.send_header("WWW-Authenticate", printer.challenge())
                if code != 204:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if code != 204:
                    self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    def provider(
        self, *, password: str = PASSWORD, username: str | None = None
    ) -> PrusaLinkProvider:
        return PrusaLinkProvider(
            "127.0.0.1",
            port=self.server.server_address[1],
            username=username,
            password=password,
            timeout=3,
        )


class PrusaLinkTest(unittest.TestCase):
    def test_a_printing_mk4s_is_read_as_the_plugin_reads_it(self) -> None:
        with FakePrusa() as printer:
            snapshot = printer.provider().observe()

        self.assertEqual(
            printer.paths,
            ["/api/version", "/api/v1/info", "/api/v1/status", "/api/v1/job", "/api/printer"],
        )
        self.assertEqual(snapshot.device_identity, ("prusalink_serial", BUDDY_SERIAL))
        self.assertEqual(snapshot.printer["state"], "printing")
        self.assertEqual(
            snapshot.printer["job_name"], "3DBenchy_0.4n_0.2mm_PLA_MK4S_42m.bgcode"
        )
        self.assertEqual(snapshot.printer["remaining_seconds"], 3120)
        self.assertTrue(snapshot.slot_topology_complete)
        self.assertEqual(
            [(s["provider_index"], s["present"], s["material"]) for s in snapshot.slots],
            [(0, True, "PLA")],
        )
        # The printer tells no filament length: a job is counted by its file, later.
        self.assertEqual(snapshot.capabilities, ["read", "presence", "consumption"])
        self.assertIsNone(snapshot.usage)

    def test_the_password_alone_opens_every_firmware(self) -> None:
        for name, printer, username in (
            ("Buddy, Digest only", FakePrusa(key=False), None),
            ("Buddy, old, key only", FakePrusa(digest=False), None),
            ("Prusa-Link by API key", FakePrusa(buddy=False), None),
            ("Prusa-Link by its own user", FakePrusa(buddy=False, key=False), "owner"),
        ):
            with self.subTest(name), printer:
                source = printer.provider(username=username)
                source.observe()
                refused = len(printer.requests) - len(printer.paths)
                before = len(printer.requests)
                source.observe()
                # The login that worked is remembered, not searched for again.
                self.assertLessEqual(refused, 3)
                self.assertNotIn(401, [code for _path, code in printer.requests[before:]])
                self.assertNotIn(403, [code for _path, code in printer.requests[before:]])

    def test_the_password_is_not_sent_openly_where_digest_works(self) -> None:
        with FakePrusa() as printer:
            printer.provider().observe()
        self.assertEqual(printer.keys_sent, 0)

    def test_an_expired_nonce_is_renewed_without_losing_the_reading(self) -> None:
        with FakePrusa(key=False) as printer:
            printer.nonce_lasts = 2
            source = printer.provider()
            self.assertEqual(source.observe().printer["state"], "printing")
            self.assertEqual(source.observe().printer["state"], "printing")

    def test_a_wrong_password_is_named_and_tried_again_from_the_start(self) -> None:
        with FakePrusa() as printer:
            source = printer.provider(password="wrong")
            for _attempt in range(2):
                with self.assertRaisesRegex(ProviderUnavailable, "password"):
                    source.observe()
            # Each reading gives up after one try of each login: no hammering.
            self.assertLessEqual(len(printer.requests), 6)

    def test_an_idle_printer_and_one_with_an_mmu_claim_only_what_is_known(self) -> None:
        with FakePrusa(buddy=False) as printer:
            idle = printer.provider().observe()
        self.assertEqual(idle.printer["state"], "idle")
        self.assertNotIn("/api/v1/job", printer.paths)
        # Prusa-Link does not say whether an MMU is fitted: no slot is invented.
        self.assertEqual((idle.slots, idle.slot_topology_complete), ([], False))
        self.assertEqual(idle.capabilities, ["read"])

        with FakePrusa() as printer:
            printer.answers["/api/v1/info"] = fixture("buddy_info_mmu.json")
            mmu = printer.provider().observe()
        self.assertEqual((mmu.slots, mmu.slot_topology_complete), ([], False))
        # Nothing says which spool feeds, so no print is promised to be counted.
        self.assertEqual(mmu.capabilities, ["read"])
        self.assertNotIn("/api/printer", printer.paths)

    def test_a_job_that_ended_between_two_requests_does_not_spoil_the_reading(self) -> None:
        for answer in (204, None):
            with self.subTest(answer=answer), FakePrusa() as printer:
                printer.answers["/api/v1/job"] = answer
                snapshot = printer.provider().observe()
                self.assertEqual(snapshot.printer["state"], "printing")
                self.assertNotIn("job_name", snapshot.printer)

    def test_another_printer_at_the_same_address_is_read_by_its_own_model(self) -> None:
        with FakePrusa() as printer:
            source = printer.provider()
            self.assertEqual(len(source.observe().slots), 1)
            # An XL took the address: several tools, no single spool.
            printer.answers["/api/v1/info"] = {
                **fixture("buddy_info.json"),
                "serial": "20000-1111111111111111",
            }
            printer.answers["/api/version"] = {**fixture("buddy_version.json"), "printer": "3.1.0"}
            snapshot = source.observe()
        self.assertEqual(
            snapshot.device_identity, ("prusalink_serial", "20000-1111111111111111")
        )
        self.assertEqual(snapshot.slots, [])

    def test_a_printer_that_cannot_be_linked_says_why(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            ({"/api/version": fixture("octoprint_version.json")}, "OctoPrint"),
            ({"/api/version": {"hello": "world"}}, "unexpected answer"),
            ({"/api/v1/info": None}, "firmware"),
            ({"/api/v1/info": {"mmu": False}}, "serial number"),
            ({"/api/v1/status": None}, "unexpected answer"),
        ]
        for answers, reason in cases:
            with self.subTest(reason=reason), FakePrusa() as printer:
                printer.answers.update(answers)
                with self.assertRaisesRegex(ProviderUnavailable, reason):
                    printer.provider().observe()
        with self.assertRaisesRegex(ProviderUnavailable, "did not answer"):
            PrusaLinkProvider(
                "127.0.0.1", port=1, username=None, password="x", timeout=1
            ).observe()

    def test_the_password_never_leaves_the_local_network(self) -> None:
        source = PrusaLinkProvider(
            "8.8.8.8", port=80, username=None, password=PASSWORD, timeout=1
        )
        with self.assertRaisesRegex(ProviderUnavailable, "local network"):
            source.observe()


class PrusaLinkUsageTest(unittest.TestCase):
    FILE = "/usb/BENCHY~1.BGC"

    def follow(
        self, printer: FakePrusa, *readings: tuple[Any, ...], state: EdgeState | None = None
    ) -> list[dict[str, Any]]:
        """Read the printer minute by minute (state, percent, print number, named)."""
        state = state or EdgeState(
            desired_snapshot={
                "slots": [{"index": 0, "spool": {"id": 11}, "usage_route_proof": "proof"}]
            }
        )
        source = printer.provider()
        events: list[dict[str, Any]] = []
        for minute, reading in enumerate(readings):
            name, percent, run, named = reading + (297, True)[len(reading) - 2 :]
            status = fixture("buddy_status_printing.json")
            status["printer"]["state"] = name
            status["job"].update(progress=percent, id=run)
            job = {**fixture("buddy_job.json"), "state": name, "progress": percent}
            if name == "IDLE":
                del status["job"]
            printer.answers.update({"/api/v1/status": status, "/api/v1/job": job})
            if not named:
                del printer.answers["/api/v1/job"]

            def read(at: str = f"2026-12-22T10:{minute:02d}:00+00:00") -> list[dict[str, Any]]:
                source.observe()
                return source.capture_usage(state, observed_at=at)

            events += settled(source._usage, read)
        return events

    def test_a_print_is_counted_by_the_file_the_printer_gives_out(self) -> None:
        for login in ({"key": False}, {"digest": False}):
            with self.subTest(**login), FakePrusa(**login) as printer:
                printer.files[self.FILE] = bgcode(b"filament used [mm]=1000.00\n")
                events = self.follow(
                    printer, ("PRINTING", 0), ("PRINTING", 60), ("FINISHED", 100)
                )
                self.assertEqual([event["outcome"] for event in events], ["completed"])
                (item,) = events[0]["items"]
                self.assertEqual((item["spool_id"], item["used_length_mm"]), (11, 1000.0))
                self.assertEqual(item["estimate_source"], "printer_job_file")
                self.assertEqual(printer.paths.count(self.FILE), 1)

    def test_a_stopped_print_is_counted_to_where_it_stopped(self) -> None:
        with FakePrusa() as printer:
            printer.files[self.FILE] = bgcode(b"filament used [mm]=1000.00\n")
            events = self.follow(printer, ("PRINTING", 0), ("PRINTING", 40), ("STOPPED", 40))
        # The plugin files a stopped Prusa print the same way.
        self.assertEqual([event["outcome"] for event in events], ["failed"])
        self.assertAlmostEqual(events[0]["items"][0]["used_length_mm"], 400.0)

    def test_a_print_the_printer_does_not_name_for_a_moment_is_one_print(self) -> None:
        with FakePrusa() as printer:
            printer.files[self.FILE] = bgcode(b"filament used [mm]=1000.00\n")
            events = self.follow(
                printer, ("PRINTING", 0), ("PRINTING", 40), ("PRINTING", 50, 297, False),
                ("PRINTING", 60), ("FINISHED", 100, 297, False),
            )
        self.assertEqual([event["outcome"] for event in events], ["completed"])
        self.assertAlmostEqual(events[0]["items"][0]["used_length_mm"], 1000.0)

    def test_the_same_file_printed_again_unseen_is_two_prints(self) -> None:
        with FakePrusa() as printer:
            printer.files[self.FILE] = bgcode(b"filament used [mm]=1000.00\n")
            events = self.follow(
                printer, ("PRINTING", 0, 7), ("PRINTING", 60, 7),
                ("PRINTING", 70, 8), ("FINISHED", 100, 8), ("FINISHED", 100, 8),
            )
        self.assertEqual([event["outcome"] for event in events], ["failed", "completed"])
        self.assertEqual(
            [round(event["items"][0]["used_length_mm"]) for event in events], [600, 300]
        )

    def test_a_stick_pulled_out_leaves_the_print_uncounted_and_the_reader_working(self) -> None:
        with FakePrusa() as printer:
            events = self.follow(printer, ("PRINTING", 0), ("PRINTING", 60), ("FINISHED", 100))
            self.assertIn((self.FILE, 404), printer.requests)
            self.assertEqual(printer.provider().observe().printer["state"], "finished")
        self.assertEqual([event["outcome"] for event in events], ["completed"])
        self.assertEqual(events[0]["items"], [])
        self.assertEqual(events[0]["skipped"], [{"reason": "print_file_unavailable"}])


class PrusaLinkConfigTest(unittest.TestCase):
    def load(self, entry: dict[str, Any]) -> NodeConfig:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "options.json"
            path.write_text(json.dumps({"connections": [entry]}), encoding="utf-8")
            with patch.dict("os.environ", {"FH_EDGE_OPTIONS_FILE": str(path)}, clear=True):
                return NodeConfig.load()

    def test_an_address_and_a_password_are_enough(self) -> None:
        base = {"id": "mk4", "adapter": "prusalink", "password": "topsecret"}
        for address, endpoint in (
            ("192.168.1.60", "http://192.168.1.60:80"),
            ("http://prusa.local", "http://prusa.local:80"),
            ("http://192.168.1.60:8080/", "http://192.168.1.60:8080"),
        ):
            with self.subTest(address=address):
                config = self.load({**base, "printer_url": address}).connections[0]
                self.assertEqual(config.material_provider, "prusalink")
                self.assertEqual(config.moonraker_url, endpoint)
                self.assertNotIn("topsecret", repr(config))
                self.assertIsInstance(
                    build_connection(
                        config,
                        store=None,  # type: ignore[arg-type]
                        state=None,  # type: ignore[arg-type]
                    ).provider,
                    PrusaLinkProvider,
                )

    def test_a_login_that_cannot_work_is_a_setting_to_correct(self) -> None:
        base = {
            "id": "mk4",
            "adapter": "prusalink",
            "printer_url": "192.168.1.60",
            "password": "topsecret",
        }
        for extra in (
            {"password": ""},
            {"password": "пароль"},
            {"username": "владелец"},
            {"access_code": "123456"},
            {"serial_number": "ABC12345"},
            {"moonraker_api_key": "secret"},
            {"material_provider": "legacy"},
            {"printer_url": "https://prusa.example.com"},
            {"printer_url": "http://192.168.1.60/login"},
            # The login options belong to PrusaLink alone.
            {"adapter": "sdcp"},
            {"adapter": "moonraker"},
            {"adapter": "anycubic"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ConfigurationError):
                self.load({**base, **extra})


if __name__ == "__main__":
    unittest.main()
