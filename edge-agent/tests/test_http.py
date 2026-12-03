from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from filamenthub_edge.cloud import FilamentHubCloud
from filamenthub_edge.config import NodeConfig
from filamenthub_edge.errors import ConfigurationError, HttpRequestError, UsageBatchSequenceConflict
from filamenthub_edge.http import normalize_origin


class NormalizeOriginTest(unittest.TestCase):
    def test_usage_ack_must_match_sequence_and_every_event_before_queue_removal(self) -> None:
        cloud = FilamentHubCloud("https://filamenthub.test", timeout=2, allow_insecure_http=False)
        payload = {"sequence": 1, "events": [{"event_id": "one"}, {"event_id": "two"}]}
        valid = {
            "accepted": True,
            "ack_sequence": 1,
            "events": [{"event_id": "one"}, {"event_id": "two"}],
        }
        invalid = [
            {**valid, "ack_sequence": True},
            {**valid, "ack_sequence": 2},
            {**valid, "events": []},
            {**valid, "events": [{"event_id": "one"}]},
            {**valid, "events": [{"event_id": "two"}, {"event_id": "one"}]},
        ]
        for response in invalid:
            with (
                self.subTest(response=response),
                patch.object(cloud, "_authorized_request", return_value=(200, response, {})),
            ):
                with self.assertRaises(HttpRequestError):
                    cloud.upload_usage_batch(token="fhpb_fixture", payload=payload)
        with patch.object(cloud, "_authorized_request", return_value=(200, valid, {})):
            cloud.upload_usage_batch(token="fhpb_fixture", payload=payload)

    def test_only_valid_sequence_conflicts_can_change_usage_batch_number(self) -> None:
        cloud = FilamentHubCloud("https://filamenthub.test", timeout=2, allow_insecure_http=False)
        payload = {"sequence": 3, "events": [{"event_id": "one"}]}
        for code, expected in (
            ("ERR_PRINTER_BRIDGE_BATCH_CONFLICT", True),
            ("ERR_PRINTER_BRIDGE_BATCH_CONFLICT", 3),
            ("ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER", 2**63),
            ("ERR_MATERIAL_ASSIGNMENT_CONFLICT", 12),
        ):
            body = {"detail": {"code": code, "params": {"expected_sequence": expected}}}
            with (
                self.subTest(code=code, expected=expected),
                patch.object(cloud, "_authorized_request", return_value=(409, body, {})),
                self.assertRaises(HttpRequestError) as error,
            ):
                cloud.upload_usage_batch(token="fhpb_fixture", payload=payload)
            self.assertIs(type(error.exception), HttpRequestError)
            self.assertEqual(error.exception.status_code, 409)

        body = {"detail": {
            "code": "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER",
            "params": {"expected_sequence": 12},
        }}
        with (
            patch.object(cloud, "_authorized_request", return_value=(409, body, {})),
            self.assertRaises(UsageBatchSequenceConflict) as error,
        ):
            cloud.upload_usage_batch(token="fhpb_fixture", payload=payload)
        self.assertEqual(error.exception.expected_sequence, 12)

    def test_recovery_targets_existing_source_and_rejects_another_node(self) -> None:
        cloud = FilamentHubCloud("https://filamenthub.test", timeout=2, allow_insecure_http=False)
        code = "FHR-" + "A" * 64
        response = {
            "bridge_token": "fhpb_recovered",
            "physical_printer_id": 10,
            "material_system_id": 20,
            "provider": "bambu",
            "transport": "edge_agent",
            "source_instance_id": "existing-source-1",
            "node_instance_id": "existing-node-001",
            "last_snapshot_sequence": 43,
            "last_usage_batch_sequence": 11,
        }
        settings = {
            "pairing_code": code,
            "provider": "bambu",
            "instance_id": "existing-source-1",
            "node_instance_id": "existing-node-001",
            "version": "0.1.0",
            "capabilities": ["read"],
            "previous_physical_printer_id": 10,
            "previous_material_system_id": 20,
        }

        with patch.object(cloud.http, "request", return_value=(200, response, {})) as request:
            recovered = cloud.pair(**settings)
        assert recovered.source_instance_id == "existing-source-1"
        assert recovered.last_snapshot_sequence == 43
        assert recovered.last_usage_batch_sequence == 11
        request.assert_called_once_with(
            "POST", "/api/v1/printer-bridge/recover",
            payload={
                "recovery_code": code,
                "provider": "bambu",
                "transport": "edge_agent",
                "node_instance_id": "existing-node-001",
                "plugin_version": "0.1.0",
                "physical_printer_id": 10,
                "material_system_id": 20,
                "source_instance_id": "existing-source-1",
            },
        )
        changed = {**response, "node_instance_id": "another-edge-node"}
        with (
            patch.object(cloud.http, "request", return_value=(200, changed, {})),
            self.assertRaises(HttpRequestError),
        ):
            cloud.pair(**settings)

    def test_cloud_origin_requires_https_by_default(self) -> None:
        with self.assertRaises(ConfigurationError):
            normalize_origin("http://filamenthub.test", allow_http=False)

    def test_credentials_and_paths_are_rejected(self) -> None:
        for value in (
            "https://user:secret@filamenthub.test",
            "https://filamenthub.test/private",
            "https://filamenthub.test?token=secret",
        ):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                normalize_origin(value, allow_http=False)

    def test_api_prefix_is_normalized_to_the_same_origin(self) -> None:
        self.assertEqual(
            normalize_origin("https://filamenthub.test/api/v1", allow_http=False),
            "https://filamenthub.test",
        )

    def test_home_assistant_options_feed_the_same_runtime_configuration(self) -> None:
        with TemporaryDirectory() as directory:
            options_path = Path(directory) / "options.json"
            options_path.write_text(
                """{
                    "filamenthub_url": "https://filamenthub.test",
                    "connections": [{
                        "id": "workshop",
                        "pairing_code": "FH-AAAAA-BBBBB",
                        "material_provider": "happy_hare",
                        "moonraker_url": "http://moonraker.local:7125",
                        "moonraker_api_key": "local-key"
                    }],
                    "sync_interval": 45,
                    "allow_insecure_cloud": false
                }""",
                encoding="utf-8",
            )
            with patch.dict(
                "os.environ",
                {
                    "FH_EDGE_OPTIONS_FILE": str(options_path),
                    "FH_EDGE_STATE_DIRECTORY": directory,
                },
                clear=True,
            ):
                config = NodeConfig.load()

        self.assertEqual(config.filamenthub_url, "https://filamenthub.test")
        connection = config.connections[0]
        self.assertEqual(connection.moonraker_url, "http://moonraker.local:7125")
        self.assertEqual(connection.sync_interval, 45)
        self.assertEqual(connection.pairing_code, "FH-AAAAA-BBBBB")
        self.assertNotIn("local-key", repr(config))


class RedirectTest(unittest.TestCase):
    def test_a_redirect_never_carries_the_bridge_token_to_another_address(self) -> None:
        # The printer's Moonraker, a captive portal or a hijacked router can
        # answer with a redirect. Following it would hand the token in the
        # request headers to whoever the redirect names.
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        from filamenthub_edge.http import JsonHttpClient

        seen_elsewhere: list[str | None] = []

        class Elsewhere(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                seen_elsewhere.append(self.headers.get("X-FilamentHub-Bridge-Token"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *_args) -> None:  # noqa: ANN002
                return

        elsewhere = HTTPServer(("127.0.0.1", 0), Elsewhere)

        class Redirecting(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{elsewhere.server_port}/stolen")
                self.end_headers()

            def log_message(self, *_args) -> None:  # noqa: ANN002
                return

        redirecting = HTTPServer(("127.0.0.1", 0), Redirecting)
        servers = [elsewhere, redirecting]
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for thread in threads:
            thread.start()
        try:
            client = JsonHttpClient(
                f"http://127.0.0.1:{redirecting.server_port}", allow_http=True, timeout=5,
            )
            with self.assertRaises(HttpRequestError) as refused:
                client.request(
                    "GET", "/api/v1/anything",
                    headers={"X-FilamentHub-Bridge-Token": "fhpb_fixture"},
                )
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=5)

        self.assertEqual(refused.exception.status_code, 302)
        self.assertEqual(seen_elsewhere, [])


if __name__ == "__main__":
    unittest.main()
