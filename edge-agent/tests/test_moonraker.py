from __future__ import annotations

import hashlib
import unittest
from typing import Any

from filamenthub_edge.errors import HttpRequestError, ProviderUnavailable
from filamenthub_edge.providers.moonraker import BYPASS_PROVIDER_INDEX, MoonrakerProvider
from filamenthub_edge.state import EdgeState
from filamenthub_edge.usage import capture_usage_events


class FakeHttp:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response

    def request(self, method: str, path: str, **kwargs):  # noqa: ANN003, ANN201
        if path == "/server/config":
            return 200, {"result": {"config": {}}}, {}
        if path == "/printer/objects/query":
            # As klippy/webhooks.py answers: an object the printer lacks comes
            # back too, with None in every field asked for.
            printer = self.response["result"]["status"]
            status = {
                name: dict(printer.get(name, {}))
                if fields is None
                else {field: printer.get(name, {}).get(field) for field in fields}
                for name, fields in kwargs["payload"]["objects"].items()
            }
            return 200, {"result": {"status": status}}, {}
        return 200, self.response, {}


class MoonrakerProviderTest(unittest.TestCase):
    def test_direct_feed_does_not_duplicate_native_or_unknown_spoolman_usage(self) -> None:
        for config, allowed in (
            ({}, True),
            ({"spoolman": {}}, False),
            (None, False),
            # Reporting to FilamentHub: Moonraker counts, Edge does not.
            ({"spoolman": {"server": "https://filamenthub.ru/api/v1/spool_compat/k"}}, False),
            # The person's own Spoolman gets Moonraker's usage; FilamentHub gets Edge's.
            ({"spoolman": {"server": "http://192.168.1.5:7912"}}, True),
        ):

            class ConfigHttp(FakeHttp):
                def request(self, method, path, config=config, **kwargs):
                    if path == "/server/config":
                        return 200, {"result": {"config": config}}, {}
                    return super().request(method, path, **kwargs)

            with self.subTest(config=config):
                provider = MoonrakerProvider(
                    "http://printer.test",
                    api_key=None,
                    material_provider="legacy",
                    timeout=2,
                    http_client=ConfigHttp(
                        {
                            "result": {
                                "status": {
                                    "print_stats": {
                                        "state": "printing",
                                        "filament_used": 100,
                                    }
                                }
                            }
                        }
                    ),
                )
                snapshot = provider.observe()
                self.assertEqual(snapshot.usage is not None, allowed)
                self.assertEqual("consumption" in snapshot.capabilities, allowed)

    def test_happy_hare_snapshot_reports_complete_topology_and_active_bypass(self) -> None:
        response = {
            "result": {
                "status": {
                    "print_stats": {
                        "state": "printing",
                        "filename": "part.gcode",
                        "filament_used": 123.5,
                        "total_duration": 400.0,
                        "print_duration": 360.0,
                    },
                    "display_status": {"progress": 0.42},
                    "extruder": {"temperature": 218.5, "target": 220},
                    "heater_bed": {"temperature": 59.5, "target": 60},
                    "mmu": {
                        "num_gates": 2,
                        "spoolman_support": "off",
                        "gate_status": [2, 0],
                        "gate_material": ["PLA", ""],
                        "gate_color": ["ff6a13cc", "invalid"],
                        "gate_spool_id": [101, -1],
                        "gate_spool_rfid": ["04:a1-b2:c3", ""],
                        "has_bypass": True,
                        "tool": -2,
                        "filament_pos": 8.0,
                    },
                }
            }
        }
        provider = MoonrakerProvider(
            "http://moonraker.local:7125",
            api_key=None,
            material_provider="happy_hare",
            timeout=2,
            http_client=FakeHttp(response),
        )

        snapshot = provider.observe()

        self.assertEqual(snapshot.printer["state"], "printing")
        self.assertEqual(snapshot.printer["progress_percent"], 42)
        self.assertTrue(snapshot.slot_topology_complete)
        self.assertEqual(
            snapshot.capabilities,
            ["read", "presence", "spool_identity", "consumption", "tag_read"],
        )
        self.assertEqual(snapshot.usage["filament_used_mm"], 123.5)
        self.assertEqual(snapshot.usage["duration_s"], 360.0)
        self.assertEqual(snapshot.slots[0]["material"], "PLA")
        self.assertEqual(snapshot.slots[0]["color_hex"], "FF6A13")
        self.assertEqual(snapshot.slots[0]["tag_uid"], "04A1B2C3")
        self.assertEqual(snapshot.slots[0]["tag_technology"], "unknown")
        self.assertTrue(snapshot.slots[0]["present"])
        self.assertFalse(snapshot.slots[1]["present"])
        bypass = snapshot.slots[-1]
        self.assertEqual(bypass["provider_index"], BYPASS_PROVIDER_INDEX)
        self.assertTrue(bypass["active_feed"])
        self.assertTrue(bypass["present"])

    def test_disagreeing_happy_hare_arrays_are_rejected(self) -> None:
        response = {
            "result": {
                "status": {
                    "print_stats": {"state": "standby"},
                    "mmu": {
                        "num_gates": 2,
                        "gate_status": [1],
                        "gate_material": ["PLA", "PETG"],
                    },
                }
            }
        }
        provider = MoonrakerProvider(
            "http://moonraker.local:7125",
            api_key=None,
            material_provider="happy_hare",
            timeout=2,
            http_client=FakeHttp(response),
        )

        with self.assertRaises(ProviderUnavailable):
            provider.observe()

    def test_invalid_happy_hare_tag_is_ignored_without_hiding_the_gate(self) -> None:
        response = {
            "result": {
                "status": {
                    "print_stats": {"state": "standby"},
                    "mmu": {
                        "num_gates": 1,
                        "gate_status": [1],
                        "gate_spool_rfid": ["not-a-tag"],
                        "spoolman_support": "off",
                    },
                }
            }
        }
        provider = MoonrakerProvider(
            "http://moonraker.local:7125",
            api_key=None,
            material_provider="happy_hare",
            timeout=2,
            http_client=FakeHttp(response),
        )

        snapshot = provider.observe()

        self.assertEqual(len(snapshot.slots), 1)
        self.assertTrue(snapshot.slots[0]["present"])
        self.assertNotIn("tag_uid", snapshot.slots[0])
        # Array presence advertises reader support even when one individual
        # value is malformed and must not be trusted as identity.
        self.assertIn("tag_read", snapshot.capabilities)

    def _happy_hare_with_spoolman(
        self, server: str, connected: bool | None = None
    ) -> MoonrakerProvider:
        asked: list[str] = []

        class NativeHttp:
            def request(self, method, path, **kwargs):
                asked.append(path)
                if path == "/server/spoolman/status":
                    if connected is None:
                        # Moonraker without its Spoolman component.
                        raise HttpRequestError("not found", status_code=404)
                    return 200, {"result": {"spoolman_connected": connected}}, {}
                if path == "/server/config":
                    return (
                        200,
                        {
                            "result": {
                                "config": {
                                    "spoolman": {
                                        "server": server,
                                    }
                                }
                            }
                        },
                        {},
                    )
                return (
                    200,
                    {
                        "result": {
                            "status": {
                                "mmu": {
                                    "num_gates": 2,
                                    "gate_status": [1, 1],
                                    "gate_spool_id": [42, -1],
                                    "gate": 1,
                                    "tool": 0,
                                    "filament_pos": 10,
                                    "spoolman_support": "pull",
                                },
                                "print_stats": {"state": "printing", "filament_used": 100},
                            }
                        }
                    },
                    {},
                )

        provider = MoonrakerProvider(
            "http://printer:7125",
            api_key=None,
            material_provider="happy_hare",
            timeout=2,
            http_client=NativeHttp(),
        )
        provider.asked = asked  # type: ignore[attr-defined]
        return provider

    def test_native_spoolman_owns_usage_and_tool_mapping_is_not_a_gate(self) -> None:
        provider = self._happy_hare_with_spoolman(
            "https://filamenthub.ru/api/v1/spool_compat/test-device-key"
        )
        snapshot = provider.observe()
        self.assertIsNone(snapshot.usage)
        self.assertNotIn("consumption", snapshot.capabilities)
        self.assertEqual(
            snapshot.inventory_key_digest, hashlib.sha256(b"test-device-key").hexdigest()
        )
        self.assertFalse(snapshot.slots[0]["active_feed"])
        self.assertTrue(snapshot.slots[1]["active_feed"])
        self.assertEqual(snapshot.slots[0]["spool_id"], 42)
        self.assertIsNone(snapshot.slots[1]["spool_id"])
        self.assertTrue(snapshot.slots[1]["present"])
        provider.filamenthub_url = "https://another-site.example"
        snapshot = provider.observe()
        self.assertIsNone(snapshot.inventory_key_digest)
        self.assertIsNone(snapshot.usage)

    def test_happy_hare_with_the_person_s_own_spoolman_is_counted_by_edge(self) -> None:
        # Happy Hare pushes usage to the person's Spoolman, not to FilamentHub.
        snapshot = self._happy_hare_with_spoolman("http://spoolman.local:7912").observe()
        self.assertIsNotNone(snapshot.usage)
        self.assertIn("consumption", snapshot.capabilities)

    def test_moonraker_link_to_filamenthub_is_reported_with_the_printer(self) -> None:
        site = "https://filamenthub.ru/api/v1/spool_compat/test-device-key"
        for connected in (True, False):
            with self.subTest(connected=connected):
                snapshot = self._happy_hare_with_spoolman(site, connected).observe()
                self.assertIs(snapshot.printer["spoolman_connected"], connected)
        # A Moonraker that cannot say leaves it unknown rather than broken.
        snapshot = self._happy_hare_with_spoolman(site).observe()
        self.assertNotIn("spoolman_connected", snapshot.printer)

    def test_the_person_s_own_spoolman_link_is_none_of_filamenthub_s_business(self) -> None:
        provider = self._happy_hare_with_spoolman("http://spoolman.local:7912", False)
        snapshot = provider.observe()
        self.assertNotIn("spoolman_connected", snapshot.printer)
        self.assertNotIn("/server/spoolman/status", provider.asked)  # type: ignore[attr-defined]


class HappyHareUsageTest(unittest.TestCase):
    """Happy Hare gates are charged the way the OrcaSlicer plugin charges them."""

    DESIRED = {
        "slots": [
            {"index": 0, "spool": {"id": 11}, "usage_route_proof": "proof-0"},
            {"index": 1, "spool": {"id": 12}, "usage_route_proof": "proof-1"},
        ]
    }

    def _reading(self, used: float, *, state: str = "printing", **mmu: Any) -> dict[str, Any]:
        return {
            "result": {
                "status": {
                    "print_stats": {
                        "state": state,
                        "filename": "part.gcode",
                        "filament_used": used,
                        "print_duration": used,
                    },
                    "mmu": {
                        "num_gates": 2,
                        "gate_status": [1, 1],
                        "gate": 0,
                        "tool": 0,
                        "filament_pos": 10,
                        "spoolman_support": "off",
                        **mmu,
                    },
                }
            }
        }

    def _run(
        self,
        readings: list[dict[str, Any]],
        desired: dict[str, Any],
        material_provider: str = "happy_hare",
    ) -> list[dict]:
        state = EdgeState(desired_snapshot=desired)
        events: list[dict] = []
        for index, response in enumerate(readings):
            snapshot = MoonrakerProvider(
                "http://printer:7125",
                api_key=None,
                material_provider=material_provider,
                timeout=2,
                http_client=FakeHttp(response),
            ).observe()
            events += capture_usage_events(
                state, snapshot, observed_at=f"2026-12-21T10:00:{index:02d}+00:00"
            )
        return events

    def test_a_gate_switched_away_and_back_between_readings_is_not_charged(self) -> None:
        events = self._run(
            [
                self._reading(0, num_toolchanges=0),
                self._reading(100, num_toolchanges=0),
                # Gate 0 again, but two tool changes happened in between.
                self._reading(250, num_toolchanges=2),
                self._reading(300, state="complete", num_toolchanges=2),
            ],
            self.DESIRED,
        )
        charged = [item["used_length_mm"] for event in events for item in event["items"]]
        # 100 before the changes, 50 after them; the 150 in between is nobody's.
        self.assertEqual(charged, [100, 50])
        self.assertTrue(all(item["evidence"] == "route_proof"
                            for event in events for item in event["items"]))

    def test_an_ordinary_klipper_printer_is_charged_to_its_only_spool(self) -> None:
        readings = [
            self._reading(0),
            self._reading(100),
            self._reading(150, state="complete"),
        ]
        for reading in readings:
            del reading["result"]["status"]["mmu"]
        events = self._run(readings, {"slots": self.DESIRED["slots"][:1]}, "legacy")
        self.assertEqual(
            [(item["spool_id"], item["used_length_mm"]) for e in events for item in e["items"]],
            [(11, 150)],
        )

    def test_several_gates_without_a_change_count_charge_nothing(self) -> None:
        events = self._run(
            [self._reading(0), self._reading(100), self._reading(150, state="complete")],
            self.DESIRED,
        )
        self.assertEqual([event["items"] for event in events], [[]])
        self.assertEqual(
            events[0]["skipped"], [{"reason": "active_slot_unknown", "used_length_mm": 150.0}]
        )

    def test_a_printer_the_site_deducts_through_another_helper_is_not_charged(self) -> None:
        # No route proof: the site deducts the reports of another helper.
        desired = {"slots": [{"index": 0, "spool": {"id": 11}}, {"index": 1, "spool": {"id": 12}}]}
        events = self._run(
            [
                self._reading(0, num_toolchanges=0),
                self._reading(100, num_toolchanges=0),
                self._reading(150, state="complete", num_toolchanges=0),
            ],
            desired,
        )
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
