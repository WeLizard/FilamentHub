from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

from filamenthub_edge.cloud import DesiredResult, FilamentHubCloud, ObservationResult, PairingResult
from filamenthub_edge.config import EdgeConfig
from filamenthub_edge.errors import (
    HttpRequestError,
    IdentityConflict,
    ProviderUnavailable,
    StateError,
    UsageBatchSequenceConflict,
    UsageEventConflict,
)
from filamenthub_edge.providers.base import ProviderSnapshot
from filamenthub_edge.runtime import EdgeRuntime
from filamenthub_edge.state import StateStore


class FakeCloud:
    def __init__(self) -> None:
        self.fail_upload = True
        self.fail_revoke = False
        self.pair_calls = 0
        self.pair_payloads: list[dict] = []
        self.uploads: list[dict] = []
        self.usage_uploads: list[dict] = []
        self.heartbeats: list[dict] = []
        self.revoked_tokens: list[str] = []

    def pair(self, **kwargs) -> PairingResult:  # noqa: ANN003
        self.pair_calls += 1
        self.pair_payloads.append(kwargs)
        return PairingResult("fhpb_fixture", 10, 20, "ab" * 32)

    def desired_snapshot(self, **kwargs) -> DesiredResult:  # noqa: ANN003
        return DesiredResult(
            True,
            '"revision-1"',
            {
                "revision": "revision-1",
                "physical_printer_id": 10,
                "material_system_id": 20,
                "system_name": "Happy Hare",
                "system_kind": "mmu",
                # The site hands the route proof to the one helper it deducts from.
                "slots": [{"index": 0, "spool": {"id": 99}, "usage_route_proof": "proof-0"}],
            },
        )

    def upload_observation(self, **kwargs) -> ObservationResult:  # noqa: ANN003
        if self.fail_upload:
            raise HttpRequestError("cloud unavailable")
        self.uploads.append(kwargs["payload"])
        return ObservationResult(True)

    def upload_usage_batch(self, **kwargs) -> None:  # noqa: ANN003
        if self.fail_upload:
            raise HttpRequestError("cloud unavailable")
        # Every sending says when it is made; the rest of a batch never changes.
        payload = dict(kwargs["payload"])
        assert datetime.fromisoformat(payload.pop("sent_at"))
        self.usage_uploads.append(payload)

    def heartbeat(self, **kwargs) -> None:  # noqa: ANN003
        self.heartbeats.append(kwargs["payload"])

    def revoke(self, **kwargs) -> None:  # noqa: ANN003
        if self.fail_revoke:
            raise HttpRequestError("cloud unavailable")
        self.revoked_tokens.append(kwargs["token"])


class FakeProvider:
    def observe(self) -> ProviderSnapshot:
        return ProviderSnapshot(
            printer={"state": "idle"},
            slots=[{"provider_index": 0, "present": True}],
            slot_topology_complete=True,
            capabilities=["read", "presence"],
        )

    def capabilities(self) -> list[str]:
        return ["read", "presence"]


class SequenceProvider:
    def __init__(self, snapshots: list[ProviderSnapshot | Exception]) -> None:
        self.snapshots = snapshots

    def observe(self) -> ProviderSnapshot:
        value = self.snapshots.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def capabilities(self) -> list[str]:
        return ["read", "presence", "consumption"]


class EdgeRuntimeTest(unittest.TestCase):
    def test_offline_proof_replay_after_reassignment_keeps_lost_ack_payload_and_next_batch(self):
        class RouteCloud(FakeCloud):
            assigned_spool = 99
            proof = "route-a"
            lose_ack = False

            def desired_snapshot(self, **kwargs):
                result = super().desired_snapshot(**kwargs)
                result.snapshot["slots"][0].update(
                    spool={"id": self.assigned_spool}, usage_route_proof=self.proof
                )
                return result

            def upload_usage_batch(self, **kwargs):
                super().upload_usage_batch(**kwargs)
                if self.lose_ack:
                    self.lose_ack = False
                    raise HttpRequestError("acknowledgement lost")

        def observed(state, used, duration):
            return ProviderSnapshot(
                printer={"state": state},
                slots=[{"provider_index": 0, "active_feed": True}],
                slot_topology_complete=True,
                capabilities=["read", "presence", "consumption"],
                usage={
                    "state": state,
                    "file_name": "offline.gcode",
                    "filament_used_mm": used,
                    "duration_s": duration,
                },
            )

        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            config = self._config(store.path)
            cloud = RouteCloud()
            cloud.fail_upload = False
            provider = SequenceProvider(
                [
                    observed("printing", 0, 0),
                    observed("printing", 120, 300),
                    observed("complete", 150, 330),
                    observed("complete", 150, 330),
                    observed("complete", 150, 330),
                ]
            )
            runtime = EdgeRuntime(
                config=config, cloud=cloud, provider=provider, store=store, state=store.load()
            )
            runtime.run_cycle()
            cloud.fail_upload = True
            for _ in range(2):
                with self.assertRaises(HttpRequestError):
                    runtime.run_cycle()
            original = deepcopy(store.load().usage_outbox)
            cloud.assigned_spool, cloud.proof = 100, "route-b"
            cloud.fail_upload = False
            cloud.lose_ack = True
            runtime = EdgeRuntime(
                config=config, cloud=cloud, provider=provider, store=store, state=store.load()
            )
            with self.assertRaises(HttpRequestError):
                runtime.run_cycle()
            self.assertEqual(store.load().usage_outbox, original)
            runtime = EdgeRuntime(
                config=config, cloud=cloud, provider=provider, store=store, state=store.load()
            )
            runtime.run_cycle()
            self.assertEqual(cloud.usage_uploads, [original[0], original[0], original[1]])
            self.assertEqual(store.load().usage_outbox, [])
            self.assertEqual(store.load().desired_snapshot["slots"][0]["spool"]["id"], 100)
            self.assertEqual(
                [batch["events"][0]["items"][0]["usage_route_proof"] for batch in original],
                ["route-a", "route-a"],
            )

    def test_replaced_device_cannot_debit_usage_and_rejected_queue_recovers(self) -> None:
        class IdentityCloud(FakeCloud):
            def upload_observation(self, **kwargs):
                identity = kwargs["payload"].get("device_identity")
                if self.uploads and identity != self.uploads[0].get("device_identity"):
                    raise IdentityConflict("different device", status_code=409)
                return super().upload_observation(**kwargs)

        def snapshot(identity, used):
            return ProviderSnapshot(
                printer={"state": "printing"},
                slots=[{"provider_index": 0, "active_feed": True}],
                slot_topology_complete=True,
                capabilities=["read", "consumption"],
                device_identity=("moonraker_instance", identity),
                usage={
                    "state": "printing",
                    "file_name": "same-name.gcode",
                    "filament_used_mm": used,
                    "duration_s": used,
                },
            )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "edge-state.json"
            store = StateStore(path)
            state = store.load()
            state.bridge_token, state.physical_printer_id, state.material_system_id = (
                "fhpb_fixture",
                10,
                20,
            )
            state.printer_discovery_key = "ab" * 32
            cloud = IdentityCloud()
            cloud.fail_upload = False
            runtime = EdgeRuntime(
                config=self._config(path),
                cloud=cloud,
                store=store,
                state=state,
                provider=SequenceProvider(
                    [
                        snapshot("a" * 32, 0),
                        snapshot("b" * 32, 5000),
                        snapshot("a" * 32, 100),
                    ]
                ),
            )
            runtime.run_cycle()
            baseline = dict(state.usage_tracker)
            with self.assertRaises(IdentityConflict):
                runtime.run_cycle()
            self.assertEqual(state.usage_tracker, baseline)
            self.assertEqual(cloud.usage_uploads, [])
            self.assertIsNone(store.load().pending_observation)
            self.assertIsNotNone(store.load().rejected_observation)
            runtime.shutdown()
            self.assertEqual(cloud.usage_uploads, [])
            runtime.run_cycle()
            self.assertIsNone(store.load().rejected_observation)
            self.assertEqual(state.usage_tracker["counter_mm"], 100)

    def test_stale_observation_cannot_confirm_a_new_device(self) -> None:
        class StaleCloud(FakeCloud):
            def upload_observation(self, **kwargs):
                return ObservationResult(False)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "edge-state.json"
            store = StateStore(path)
            state = store.load()
            state.bridge_token, state.physical_printer_id, state.material_system_id = (
                "fhpb_fixture",
                10,
                20,
            )
            state.printer_discovery_key = "ab" * 32
            snapshot = replace(
                FakeProvider().observe(), device_identity=("moonraker_instance", "a" * 32)
            )
            runtime = EdgeRuntime(
                config=self._config(path),
                cloud=StaleCloud(),
                store=store,
                state=state,
                provider=SequenceProvider([snapshot]),
            )
            with self.assertRaises(ProviderUnavailable):
                runtime.run_cycle()
            self.assertIsNone(state.confirmed_device_identity)
            self.assertIsNone(state.usage_tracker)

    @staticmethod
    def _config(state_path: Path) -> EdgeConfig:
        return EdgeConfig(
            filamenthub_url="http://filamenthub.test",
            pairing_code="FH-AAAAA-BBBBB",
            material_provider="happy_hare",
            moonraker_url="http://moonraker.test",
            moonraker_api_key=None,
            state_path=state_path,
            sync_interval=30,
            request_timeout=2,
            allow_insecure_cloud=True,
            run_once=True,
        )

    def test_what_only_a_reading_shows_is_declared_before_the_reading_is_sent(self) -> None:
        """A new Happy Hare printer was refused for ever: its gates name spools."""

        class StrictCloud(FakeCloud):
            declared: frozenset[str] = frozenset()

            def pair(self, **kwargs) -> PairingResult:  # noqa: ANN003
                self.declared = frozenset(kwargs["capabilities"])
                return super().pair(**kwargs)

            def heartbeat(self, **kwargs) -> None:  # noqa: ANN003
                self.declared = frozenset(kwargs["payload"]["capabilities"])
                super().heartbeat(**kwargs)

            def upload_observation(self, **kwargs) -> ObservationResult:  # noqa: ANN003
                if any(slot.get("spool_identity_known") for slot in kwargs["payload"]["slots"]):
                    if "spool_identity" not in self.declared:
                        raise HttpRequestError("capability required", status_code=409)
                return super().upload_observation(**kwargs)

        reading = ProviderSnapshot(
            printer={"state": "idle"},
            slots=[{"provider_index": 0, "present": True, "spool_identity_known": True}],
            slot_topology_complete=True,
            capabilities=["read", "presence", "spool_identity", "consumption"],
            device_identity=("moonraker_instance", "a" * 32),
        )
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "edge-state.json")
            cloud = StrictCloud()
            cloud.fail_upload = False
            EdgeRuntime(
                config=self._config(Path(directory) / "edge-state.json"),
                cloud=cloud,
                provider=SequenceProvider([reading]),
                store=store,
                state=store.load(),
            ).run_cycle()

        self.assertTrue(cloud.uploads)

    def test_pending_observation_survives_restart_and_is_flushed_first(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            store = StateStore(state_path)
            runtime = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=FakeProvider(),
                store=store,
                state=store.load(),
            )

            with self.assertRaises(HttpRequestError):
                runtime.run_cycle()

            persisted = store.load()
            self.assertIsNotNone(persisted.bridge_token)
            self.assertIsNotNone(persisted.desired_snapshot)
            self.assertIsNotNone(persisted.pending_observation)
            first_observed_at = persisted.pending_observation["observed_at"]
            self.assertEqual(persisted.pending_observation["sequence"], 1)
            self.assertEqual(persisted.last_snapshot_sequence, 1)

            cloud.fail_upload = False
            restarted = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=FakeProvider(),
                store=store,
                state=persisted,
            )
            restarted.run_cycle()

            self.assertEqual(cloud.pair_calls, 1)
            self.assertEqual(len(cloud.uploads), 2)
            self.assertEqual(cloud.uploads[0]["observed_at"], first_observed_at)
            self.assertEqual(cloud.uploads[0]["sequence"], 1)
            self.assertEqual(cloud.uploads[1]["sequence"], 2)
            self.assertIsNone(store.load().pending_observation)
            self.assertEqual(store.load().last_snapshot_sequence, 2)
            # What the kept report shows is declared again after the restart.
            self.assertEqual(len(cloud.heartbeats), 2)

    def test_the_same_print_segment_gets_the_same_event_id_after_a_rollback(self) -> None:
        # The server drops a usage event it has already counted by its id. A
        # node that lost power after reporting, and came back with the state it
        # had saved before, reports the same segment again: under a new id the
        # print would be charged twice.
        def reading(state: str, used: float, duration: float) -> ProviderSnapshot:
            return ProviderSnapshot(
                printer={"state": state},
                slots=[{"provider_index": 0, "active_feed": True}],
                slot_topology_complete=True,
                capabilities=["read", "presence", "consumption"],
                usage={
                    "state": state,
                    "file_name": "replayed.gcode",
                    "filament_used_mm": used,
                    "duration_s": duration,
                },
            )

        def finish_the_print(state_path: Path) -> list[dict]:
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            provider = SequenceProvider(
                [reading("printing", 120, 300), reading("complete", 150, 330)]
            )
            for _ in range(2):
                EdgeRuntime(
                    config=self._config(state_path),
                    cloud=cloud,
                    provider=provider,
                    store=store,
                    state=store.load(),
                ).run_cycle()
            return [event for batch in cloud.usage_uploads for event in batch["events"]]

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            EdgeRuntime(
                config=self._config(state_path),
                cloud=cloud,
                provider=SequenceProvider([reading("printing", 0, 0)]),
                store=store,
                state=store.load(),
            ).run_cycle()
            saved_before_the_print_went_on = state_path.read_bytes()

            reported = finish_the_print(state_path)
            state_path.write_bytes(saved_before_the_print_went_on)
            reported_again = finish_the_print(state_path)

            self.assertGreaterEqual(len(reported), 2)
            self.assertEqual(
                [event["event_id"] for event in reported_again],
                [event["event_id"] for event in reported],
            )
            # Two segments of one job still differ from each other.
            self.assertEqual(len({event["event_id"] for event in reported}), len(reported))

    def test_usage_batches_survive_cloud_outage_and_flush_in_order(self) -> None:
        def provider_snapshot(state: str, used: float, duration: float) -> ProviderSnapshot:
            return ProviderSnapshot(
                printer={"state": state},
                slots=[{"provider_index": 0, "active_feed": True}],
                slot_topology_complete=True,
                capabilities=["read", "presence", "consumption"],
                usage={
                    "state": state,
                    "file_name": "offline.gcode",
                    "filament_used_mm": used,
                    "duration_s": duration,
                },
            )

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            provider = SequenceProvider(
                [
                    provider_snapshot("printing", 0, 0),
                    provider_snapshot("printing", 120, 300),
                    provider_snapshot("complete", 150, 330),
                    provider_snapshot("complete", 150, 330),
                ]
            )

            EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=provider,
                store=store,
                state=store.load(),
            ).run_cycle()

            cloud.fail_upload = True
            offline = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=provider,
                store=store,
                state=store.load(),
            )
            with self.assertRaises(HttpRequestError):
                offline.run_cycle()
            with self.assertRaises(HttpRequestError):
                offline.run_cycle()

            persisted = store.load()
            self.assertEqual([batch["sequence"] for batch in persisted.usage_outbox], [1, 2])
            first_event_id = persisted.usage_outbox[0]["events"][0]["event_id"]
            self.assertRegex(first_event_id, r"^edge-[0-9a-f]{32}$")
            self.assertEqual(persisted.usage_outbox[1]["events"][0]["outcome"], "completed")
            self.assertIsNotNone(persisted.pending_observation)

            cloud.fail_upload = False
            EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=provider,
                store=store,
                state=persisted,
            ).run_cycle()

            self.assertEqual([batch["sequence"] for batch in cloud.usage_uploads], [1, 2])
            self.assertEqual(store.load().usage_outbox, [])
            self.assertIsNone(store.load().pending_observation)

    def test_a_job_counted_at_its_end_is_sent_in_batches_the_server_takes(self) -> None:
        class CountsAtTheEnd(FakeProvider):
            """Names a spool change every minute, and only when the print is over."""

            stopping = None

            def follow_stop(self, stopping) -> None:  # noqa: ANN001
                self.stopping = stopping

            def capture_usage(self, state, *, observed_at) -> list[dict]:  # noqa: ANN001
                return [
                    {
                        "contract_version": 2,
                        "job_id": "job-1",
                        "segment_sequence": number,
                        "observed_at": observed_at,
                        "items": [],
                        "outcome": None if number < 300 else "completed",
                    }
                    for number in range(1, 301)
                ]

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            provider = CountsAtTheEnd()
            EdgeRuntime(
                config=self._config(state_path),
                cloud=cloud,
                provider=provider,
                store=store,
                state=store.load(),
            ).run_cycle()

        self.assertIsNotNone(provider.stopping)
        self.assertEqual([len(batch["events"]) for batch in cloud.usage_uploads], [128, 128, 44])
        sent = [event for batch in cloud.usage_uploads for event in batch["events"]]
        self.assertEqual([event["segment_sequence"] for event in sent], list(range(1, 301)))
        self.assertEqual(len({event["event_id"] for event in sent}), 300)

    def test_rotation_preserves_binding_and_idle_reset_revokes_token(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            state = store.load()
            state.physical_printer_id = 10
            state.material_system_id = 20
            store.save(state)
            runtime = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=FakeProvider(),
                store=store,
                state=state,
            )

            runtime.run_cycle()

            self.assertEqual(cloud.pair_payloads[0]["previous_physical_printer_id"], 10)
            self.assertEqual(cloud.pair_payloads[0]["previous_material_system_id"], 20)
            status = runtime.diagnostic_status()
            self.assertTrue(status["paired"])
            self.assertNotIn("fhpb_fixture", str(status))

            runtime.reset_connection()

            reset_state = store.load()
            self.assertEqual(cloud.revoked_tokens, ["fhpb_fixture"])
            self.assertIsNone(reset_state.bridge_token)
            self.assertIsNone(reset_state.physical_printer_id)
            self.assertIsNone(reset_state.material_system_id)
            self.assertIsNone(reset_state.desired_snapshot)
            self.assertEqual(reset_state.last_snapshot_sequence, 0)

    def test_recovery_with_missing_state_resumes_server_sequences(self) -> None:
        class RecoveredCloud(FakeCloud):
            def pair(self, **kwargs) -> PairingResult:
                self.pair_payloads.append(kwargs)
                return PairingResult("fhpb_recovered", 10, 20, None, "canonical-source", 43, 11)

        for from_backup in (False, True):
            with self.subTest(from_backup=from_backup), tempfile.TemporaryDirectory() as directory:
                state_path = Path(directory) / "edge-state.json"
                config = replace(self._config(state_path), pairing_code="FHR-" + "A" * 64)
                cloud = RecoveredCloud()
                cloud.fail_upload = False
                store = StateStore(state_path)
                state = store.load()
                previous_printer_id = None
                if from_backup:
                    previous_printer_id = 10
                    state.physical_printer_id = previous_printer_id
                    state.material_system_id = 20
                    state.instance_id = "canonical-source"
                    state.last_snapshot_sequence = 4
                    state.last_usage_batch_sequence = 3
                runtime = EdgeRuntime(
                    config=config, cloud=cloud, provider=FakeProvider(), store=store, state=state,
                )

                runtime.run_cycle()

                restored = store.load()
                self.assertEqual(
                    cloud.pair_payloads[0]["previous_physical_printer_id"],
                    previous_printer_id,
                )
                self.assertEqual(restored.instance_id, "canonical-source")
                self.assertEqual([snapshot["sequence"] for snapshot in cloud.uploads], [44])
                self.assertEqual(cloud.uploads[0]["source_instance_id"], "canonical-source")
                self.assertEqual(restored.last_usage_batch_sequence, 11)

    def test_recovery_replays_old_receipts_and_preserves_a_rebased_mixed_batch(self) -> None:
        source = "recovered-edge-source"
        context = {
            "material_system_id": 20,
            "provider": "happy_hare",
            "transport": "edge_agent",
            "source_instance_id": source,
        }

        def event(sequence, position, job):
            return {"event_id": f"{source}:{sequence}:{position}", "job_id": job}

        def batch(sequence, *events):
            return {**context, "sequence": sequence, "events": list(events)}

        old_three = batch(3, event(3, 1, "old-three"))
        common = event(4, 1, "counted-four")
        old_four = batch(4, common, event(4, 2, "counted-other-job"))
        pending_four = batch(4, common, event(4, 2, "new-job"))
        old_five = batch(5, event(5, 1, "old-five"))
        fresh_event = {"job_id": "fresh-job"}

        class RecoveredCloud(FakeCloud):
            def __init__(self):
                super().__init__()
                self.fail_upload = False
                self.next_sequence = 12
                self.receipts = {3: old_three, 4: old_four, 5: old_five}
                self.events = {
                    item["event_id"]: item
                    for receipt in self.receipts.values()
                    for item in receipt["events"]
                }
                self.lose_ack = True
                self.client = FilamentHubCloud(
                    "https://filamenthub.test", timeout=2, allow_insecure_http=False,
                )
                self.client.http.request = Mock(side_effect=self.request)

            def pair(self, **kwargs):
                self.pair_calls += 1
                return PairingResult("fhpb_recovered", 10, 20, None, source, 43, 11)

            def upload_usage_batch(self, **kwargs):
                return self.client.upload_usage_batch(**kwargs)

            def request(self, method, path, *, payload, headers, expected_statuses):
                assert (method, path) == ("POST", "/api/v1/printer-bridge/usage-batches")
                assert headers == {"X-FilamentHub-Bridge-Token": "fhpb_recovered"}
                payload = deepcopy(payload)
                assert datetime.fromisoformat(payload.pop("sent_at"))
                assert payload.keys() == {**context, "sequence": None, "events": None}.keys()
                self.usage_uploads.append(payload)
                sequence = payload["sequence"]

                def conflict(code, **params):
                    detail = {"code": f"ERR_PRINTER_BRIDGE_{code}", "params": params}
                    return 409, {"detail": detail}, {}

                if self.receipts.get(sequence) == payload:
                    pass
                elif sequence < self.next_sequence:
                    return conflict("BATCH_CONFLICT", expected_sequence=self.next_sequence)
                elif sequence != self.next_sequence:
                    return conflict("BATCH_OUT_OF_ORDER", expected_sequence=self.next_sequence)
                else:
                    for item in payload["events"]:
                        existing = self.events.get(item["event_id"])
                        if existing is not None and existing != item:
                            return conflict(
                                "EVENT_CONFLICT", event_id=item["event_id"],
                                retry_with_new_event_id=True,
                            )
                    for item in payload["events"]:
                        self.events[item["event_id"]] = item
                    self.receipts[sequence] = payload
                    self.next_sequence += 1
                    if self.lose_ack:
                        self.lose_ack = False
                        raise HttpRequestError("lost usage acknowledgement")
                return 200, {
                    "accepted": True,
                    "ack_sequence": sequence,
                    "events": [{"event_id": item["event_id"]} for item in payload["events"]],
                }, {}

        class SampleProvider(FakeProvider):
            def capture_usage(self, state, *, observed_at):
                return [fresh_event]

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = replace(self._config(state_path), pairing_code="FHR-" + "A" * 64)
            store = StateStore(state_path)
            state = store.load()
            state.instance_id = source
            state.physical_printer_id = 10
            state.material_system_id = 20
            state.last_snapshot_sequence = 4
            state.pending_observation = {"sequence": 4, "printer": {"state": "offline"}}
            state.last_usage_batch_sequence = 5
            state.usage_outbox = [old_three, pending_four, old_five]
            store.save(state)
            cloud = RecoveredCloud()

            runtime = EdgeRuntime(
                config=config, cloud=cloud, provider=FakeProvider(), store=store,
                state=store.load(),
            )
            with self.assertRaisesRegex(HttpRequestError, "lost usage acknowledgement"):
                runtime.run_cycle()

            persisted = store.load()
            self.assertEqual(persisted.last_snapshot_sequence, 44)
            self.assertEqual(persisted.last_usage_batch_sequence, 12)
            self.assertEqual([item["sequence"] for item in persisted.usage_outbox], [4, 5])
            self.assertEqual([item["sequence"] for item in cloud.usage_uploads], [3, 4, 12, 12])
            self.assertEqual(cloud.usage_uploads[2]["events"], pending_four["events"])
            self.assertEqual(cloud.receipts[12]["events"][0], common)
            self.assertEqual(cloud.receipts[12]["events"][1]["job_id"], "new-job")
            self.assertNotEqual(cloud.receipts[12]["events"][1]["event_id"], f"{source}:4:2")

            EdgeRuntime(
                config=config, cloud=cloud, provider=SampleProvider(), store=store, state=persisted,
            ).run_cycle()

            self.assertEqual(cloud.pair_calls, 1)
            self.assertEqual(
                [item["sequence"] for item in cloud.usage_uploads], [3, 4, 12, 12, 12, 5, 13]
            )
            self.assertEqual(cloud.usage_uploads[4], cloud.usage_uploads[3])
            self.assertEqual(cloud.usage_uploads[5], old_five)
            self.assertEqual([item["sequence"] for item in cloud.uploads], [44, 45])
            self.assertEqual(cloud.uploads[0]["printer"], {"state": "idle"})
            self.assertEqual(cloud.receipts[13]["events"][0]["job_id"], "fresh-job")
            self.assertEqual(store.load().usage_outbox, [])
            self.assertCountEqual(
                [item["job_id"] for item in cloud.events.values()],
                [
                    "old-three", "old-five", "counted-four", "counted-other-job", "new-job",
                    "fresh-job",
                ],
            )

    def test_ambiguous_usage_survives_restart_and_other_events_are_delivered(self) -> None:
        ambiguous = {"event_id": "legacy-event", "job_id": "legacy-job", "items": ["evidence"]}
        unrelated = {"event_id": "unrelated-event", "job_id": "unrelated-job"}

        class DisputeCloud(FakeCloud):
            def upload_usage_batch(self, **kwargs):
                payload = kwargs["payload"]
                if payload["sequence"] == 3:
                    raise UsageBatchSequenceConflict(12)
                if ambiguous in payload["events"]:
                    raise UsageEventConflict(
                        "ERR_PRINTER_BRIDGE_EVENT_CONFLICT", ambiguous["event_id"],
                        retry_with_new_event_id=False,
                    )
                super().upload_usage_batch(**kwargs)

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = replace(self._config(state_path), pairing_code="")
            store = StateStore(state_path)
            state = store.load()
            state.bridge_token = "fhpb_fixture"
            state.physical_printer_id = 10
            state.material_system_id = 20
            state.last_usage_batch_sequence = 3
            state.usage_outbox = [{"sequence": 3, "events": [ambiguous, unrelated]}]
            store.save(state)
            cloud = DisputeCloud()
            cloud.fail_upload = False
            runtime = EdgeRuntime(
                config=config, cloud=cloud, provider=FakeProvider(), store=store,
                state=store.load(),
            )
            runtime.run_cycle()

            persisted = store.load()
            self.assertEqual(persisted.usage_outbox, [])
            self.assertEqual(cloud.usage_uploads, [{"sequence": 12, "events": [unrelated]}])
            self.assertEqual(persisted.disputed_usage_events, [{
                "source_instance_id": state.instance_id,
                "sequence": 3, "reason": "ERR_PRINTER_BRIDGE_EVENT_CONFLICT", "event": ambiguous,
            }])
            restarted = EdgeRuntime(
                config=config, cloud=cloud, provider=FakeProvider(), store=store, state=persisted,
            )
            self.assertEqual(restarted.diagnostic_status()["disputed_usage_events"], 1)
            with self.assertRaisesRegex(StateError, "disputed usage evidence"):
                restarted.reset_connection()
            self.assertEqual(cloud.revoked_tokens, [])

    def test_a_report_the_site_never_takes_does_not_hold_the_next_ones(self) -> None:
        orphan = {"event_id": "deleted-spool", "job_id": "old-job"}
        later = {"event_id": "next-print", "job_id": "new-job"}
        answers = {
            "named": (404, {"detail": {
                "code": "ERR_ACCESS_DENIED", "params": {"event_id": "deleted-spool"},
            }}),
            "invalid": (422, {"detail": [{"loc": ["body", "events", 0, "items"]}]}),
        }
        for name, (status, body) in answers.items():
            with self.subTest(answer=name), tempfile.TemporaryDirectory() as directory:
                delivered = []

                def request(
                    _method, _path, *, payload, refusal=(status, body, {}),
                    taken=delivered, **_kwargs,
                ):
                    if orphan in payload["events"]:
                        return refusal
                    taken.append(payload["events"])
                    return 200, {
                        "accepted": True, "ack_sequence": payload["sequence"],
                        "events": payload["events"],
                    }, {}

                client = FilamentHubCloud(
                    "https://filamenthub.test", timeout=2, allow_insecure_http=False
                )
                client.http.request = Mock(side_effect=request)
                cloud = FakeCloud()
                cloud.fail_upload = False
                cloud.upload_usage_batch = client.upload_usage_batch
                state_path = Path(directory) / "edge-state.json"
                store = StateStore(state_path)
                state = store.load()
                state.bridge_token = "fhpb_fixture"
                state.physical_printer_id = 10
                state.material_system_id = 20
                state.last_usage_batch_sequence = 4
                state.usage_outbox = [
                    {"sequence": 3, "events": [orphan]}, {"sequence": 4, "events": [later]},
                ]
                store.save(state)
                runtime = EdgeRuntime(
                    config=replace(self._config(state_path), pairing_code=""),
                    cloud=cloud, provider=FakeProvider(), store=store, state=store.load(),
                )
                runtime.run_cycle()

                persisted = store.load()
                self.assertEqual(delivered, [[later]])
                self.assertEqual(persisted.usage_outbox, [])
                self.assertEqual(
                    [item["event"] for item in persisted.disputed_usage_events], [orphan]
                )
                # Nothing is left to decide, so the printer can still be linked anew.
                self.assertNotIn("disputed usage evidence", runtime.connection_reset_blockers())

    def test_job_gap_waits_unless_its_missing_segment_is_already_preserved(self) -> None:
        predecessor = {"event_id": "first", "job_id": "same-job", "segment_sequence": 1}
        successor = {"event_id": "second", "job_id": "same-job", "segment_sequence": 2}
        unrelated = {"event_id": "third", "job_id": "another-job", "segment_sequence": 1}

        class GapCloud(FakeCloud):
            def upload_usage_batch(self, **kwargs):
                if successor in kwargs["payload"]["events"]:
                    raise UsageEventConflict(
                        "ERR_PRINT_JOB_REPLAY_CONFLICT", successor["event_id"],
                        retry_with_new_event_id=False, expected_job_sequence=1,
                    )
                super().upload_usage_batch(**kwargs)

        for has_preserved_predecessor in (False, True):
            with self.subTest(has_predecessor=has_preserved_predecessor):
                with tempfile.TemporaryDirectory() as directory:
                    state_path = Path(directory) / "edge-state.json"
                    config = replace(self._config(state_path), pairing_code="")
                    cloud = GapCloud()
                    cloud.fail_upload = False
                    store = StateStore(state_path)
                    state = store.load()
                    state.bridge_token = "fhpb_fixture"
                    state.physical_printer_id = 10
                    state.material_system_id = 20
                    state.last_usage_batch_sequence = 3
                    state.usage_outbox = [{"sequence": 3, "events": [successor, unrelated]}]
                    if has_preserved_predecessor:
                        state.disputed_usage_events = [{
                            "source_instance_id": state.instance_id,
                            "sequence": 2,
                            "reason": "ERR_PRINTER_BRIDGE_EVENT_CONFLICT",
                            "event": predecessor,
                        }]
                    store.save(state)
                    runtime = EdgeRuntime(
                        config=config, cloud=cloud, provider=FakeProvider(), store=store,
                        state=store.load(),
                    )

                    if has_preserved_predecessor:
                        runtime.run_cycle()
                        persisted = store.load()
                        self.assertEqual(persisted.usage_outbox, [])
                        self.assertEqual(cloud.usage_uploads, [{
                            "sequence": 3, "events": [unrelated],
                        }])
                        self.assertEqual(
                            [dispute["event"] for dispute in persisted.disputed_usage_events],
                            [predecessor, successor],
                        )
                    else:
                        with self.assertRaises(UsageEventConflict):
                            runtime.run_cycle()
                        self.assertEqual(store.load().usage_outbox, state.usage_outbox)
                        self.assertEqual(store.load().disputed_usage_events, [])
                        self.assertEqual(cloud.usage_uploads, [])

    def test_stale_snapshot_advances_sequence_without_another_recovery_code(self) -> None:
        class ExistingCloud(FakeCloud):
            def upload_observation(self, **kwargs):
                super().upload_observation(**kwargs)
                if kwargs["payload"]["sequence"] <= 43:
                    return ObservationResult(False, 43)
                return ObservationResult(True)

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = replace(self._config(state_path), pairing_code="")
            cloud = ExistingCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            state = store.load()
            state.bridge_token = "fhpb_fixture"
            state.physical_printer_id = 10
            state.material_system_id = 20
            state.last_snapshot_sequence = 4
            state.pending_observation = {"sequence": 4}
            store.save(state)

            EdgeRuntime(
                config=config, cloud=cloud, provider=FakeProvider(), store=store,
                state=store.load(),
            ).run_cycle()

            self.assertEqual([item["sequence"] for item in cloud.uploads], [4, 44])
            self.assertEqual(store.load().last_snapshot_sequence, 44)
            self.assertEqual(cloud.pair_calls, 0)

    def test_reset_refuses_to_discard_durable_usage_or_active_job(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            store = StateStore(state_path)
            state = store.load()
            state.bridge_token = "fhpb_fixture"
            state.physical_printer_id = 10
            state.material_system_id = 20
            state.last_usage_batch_sequence = 1
            state.usage_outbox = [{"sequence": 1, "events": [{"event_id": "event-1"}]}]
            state.usage_tracker = {"terminal_emitted": False}
            store.save(state)
            runtime = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=FakeProvider(),
                store=store,
                state=state,
            )

            with self.assertRaisesRegex(StateError, "usage outbox, active usage tracker"):
                runtime.reset_connection()

            self.assertEqual(cloud.revoked_tokens, [])
            self.assertEqual(store.load().usage_outbox[0]["sequence"], 1)

    def test_reset_keeps_binding_when_cloud_revoke_is_unconfirmed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            cloud.fail_revoke = True
            store = StateStore(state_path)
            state = store.load()
            state.bridge_token = "fhpb_fixture"
            state.physical_printer_id = 10
            state.material_system_id = 20
            store.save(state)
            runtime = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=FakeProvider(),
                store=store,
                state=state,
            )

            with self.assertRaises(HttpRequestError):
                runtime.reset_connection()

            persisted = store.load()
            self.assertEqual(persisted.bridge_token, "fhpb_fixture")
            self.assertEqual(persisted.physical_printer_id, 10)
            self.assertEqual(persisted.material_system_id, 20)

    def test_provider_disconnect_and_shutdown_flush_safe_checkpoints(self) -> None:
        def provider_snapshot(used: float, duration: float) -> ProviderSnapshot:
            return ProviderSnapshot(
                printer={"state": "printing"},
                slots=[{"provider_index": 0, "active_feed": True}],
                slot_topology_complete=True,
                capabilities=["read", "presence", "consumption"],
                usage={
                    "state": "printing",
                    "file_name": "lifecycle.gcode",
                    "filament_used_mm": used,
                    "duration_s": duration,
                },
            )

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "edge-state.json"
            config = self._config(state_path)
            cloud = FakeCloud()
            cloud.fail_upload = False
            store = StateStore(state_path)
            provider = SequenceProvider(
                [
                    provider_snapshot(0, 0),
                    provider_snapshot(40, 40),
                    ProviderUnavailable("moonraker offline"),
                    provider_snapshot(70, 70),
                    provider_snapshot(100, 100),
                ]
            )
            runtime = EdgeRuntime(
                config=config,
                cloud=cloud,
                provider=provider,
                store=store,
                state=store.load(),
            )
            runtime.run_cycle()
            runtime.run_cycle()

            with self.assertRaises(ProviderUnavailable):
                runtime.run_cycle()
            self.assertEqual(
                cloud.usage_uploads[-1]["events"][0]["reasons"],
                ["disconnect"],
            )
            self.assertEqual(
                cloud.usage_uploads[-1]["events"][0]["items"][0]["used_length_mm"],
                40,
            )

            # What the printer counted while it did not answer is charged to
            # nobody, as in the plugin: the feed may have switched meanwhile.
            runtime.run_cycle()
            runtime.run_cycle()
            runtime.shutdown()

            self.assertEqual(store.load().usage_outbox[-1]["events"][0]["reasons"], ["shutdown"])
            self.assertEqual(len(cloud.usage_uploads), 1)
            runtime.provider = FakeProvider()
            runtime.run_cycle()
            self.assertEqual(
                cloud.usage_uploads[-1]["events"][0]["items"][0]["used_length_mm"],
                30,
            )
            self.assertEqual(store.load().usage_outbox, [])


if __name__ == "__main__":
    unittest.main()
