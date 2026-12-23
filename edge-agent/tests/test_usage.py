from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from filamenthub_edge.providers.base import ProviderSnapshot
from filamenthub_edge.state import EdgeState, StateStore
from filamenthub_edge.usage import capture_pending_usage_event, capture_usage_events


def snapshot(
    *,
    state: str,
    filament_used: float,
    print_duration: float,
    active_slot: int | None,
) -> ProviderSnapshot:
    slots = []
    if active_slot is not None:
        slots = [
            {"provider_index": index, "active_feed": index == active_slot} for index in range(2)
        ]
    return ProviderSnapshot(
        printer={"state": state},
        slots=slots,
        slot_topology_complete=bool(slots),
        capabilities=["read", "presence", "consumption"],
        usage={
            "state": state,
            "file_name": "part.gcode",
            "filament_used_mm": filament_used,
            "duration_s": print_duration,
        },
    )


class UsageTrackerTest(unittest.TestCase):
    def test_route_generation_survives_restart_and_separates_same_spool_intervals(self) -> None:
        state = EdgeState(
            desired_snapshot={
                "slots": [
                    {
                        "index": 0,
                        "spool": {"id": 99},
                        "assignment_revision": 1,
                        "usage_route_proof": "route-a",
                    }
                ]
            }
        )
        for used in (0, 40):
            capture_usage_events(
                state,
                snapshot(state="printing", filament_used=used, print_duration=used, active_slot=0),
                observed_at="2026-09-05T00:00:00+00:00",
            )
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            store.save(state)
            state = store.load()
        state.desired_snapshot["slots"][0].update(
            assignment_revision=2, usage_route_proof="route-a-new-generation"
        )
        events = capture_usage_events(
            state,
            snapshot(state="printing", filament_used=60, print_duration=60, active_slot=0),
            observed_at="2026-09-05T00:01:00+00:00",
        )
        self.assertEqual(
            events[0]["items"],
            [
                {
                    "slot_index": 0,
                    "spool_id": 99,
                    "used_length_mm": 40,
                    "evidence": "route_proof",
                    "usage_route_proof": "route-a",
                    "usage_started_at": "2026-09-05T00:00:00+00:00",
                    "usage_ended_at": "2026-09-05T00:00:00+00:00",
                    "position_axis": "print_mm",
                    "position_from": 0,
                    "position_to": 40,
                }
            ],
        )
        terminal = capture_usage_events(
            state,
            snapshot(state="complete", filament_used=80, print_duration=80, active_slot=0),
            observed_at="2026-09-05T00:02:00+00:00",
        )
        self.assertEqual(
            terminal[0]["items"],
            [
                {
                    "slot_index": 0,
                    "spool_id": 99,
                    "used_length_mm": 20,
                    "evidence": "route_proof",
                    "usage_route_proof": "route-a-new-generation",
                    "usage_started_at": "2026-09-05T00:01:00+00:00",
                    "usage_ended_at": "2026-09-05T00:02:00+00:00",
                    "position_axis": "print_mm",
                    "position_from": 60,
                    "position_to": 80,
                }
            ],
        )

    def test_without_a_route_proof_another_helper_counts_and_nothing_is_retrofitted(
        self,
    ) -> None:
        # The site deducts another helper's reports of this printer: its
        # assignments come without a proof for Edge.
        state = EdgeState(desired_snapshot={"slots": [{"index": 0, "spool": {"id": 99}}]})
        for used in (0, 40):
            self.assertEqual(
                capture_usage_events(
                    state,
                    snapshot(
                        state="printing", filament_used=used, print_duration=used, active_slot=0
                    ),
                    observed_at="2026-09-05T00:00:00+00:00",
                ),
                [],
            )
        # Edge becomes the one that deducts: what it did not count stays uncounted.
        state.desired_snapshot["slots"][0]["usage_route_proof"] = "new-proof"
        self.assertEqual(
            capture_pending_usage_event(
                state, observed_at="2026-09-05T00:01:00+00:00", reason="shutdown"
            ),
            [],
        )
        for used in (60, 90):
            capture_usage_events(
                state,
                snapshot(state="printing", filament_used=used, print_duration=used, active_slot=0),
                observed_at="2026-09-05T00:02:00+00:00",
            )
        (event,) = capture_pending_usage_event(
            state, observed_at="2026-09-05T00:03:00+00:00", reason="shutdown"
        )
        self.assertEqual(event["items"][0]["used_length_mm"], 30)
        self.assertEqual(event["items"][0]["usage_route_proof"], "new-proof")

    def test_resuming_after_native_usage_does_not_debit_the_suppressed_interval(self) -> None:
        state = EdgeState(
            desired_snapshot={
                "slots": [{"index": 0, "spool": {"id": 99}, "usage_route_proof": "a"}]
            }
        )
        for used in (0, 40):
            capture_usage_events(
                state,
                snapshot(state="printing", filament_used=used, print_duration=used, active_slot=0),
                observed_at="2026-08-30T00:00:00+00:00",
            )
        capture_usage_events(
            state,
            ProviderSnapshot(
                printer={},
                slots=[],
                slot_topology_complete=False,
                capabilities=["read"],
                usage=None,
            ),
            observed_at="2026-08-30T00:01:00+00:00",
        )
        resumed = capture_usage_events(
            state,
            snapshot(state="printing", filament_used=900, print_duration=900, active_slot=0),
            observed_at="2026-08-30T00:15:00+00:00",
        )
        self.assertEqual(resumed[0]["items"][0]["used_length_mm"], 40)
        terminal = capture_usage_events(
            state,
            snapshot(state="complete", filament_used=950, print_duration=950, active_slot=0),
            observed_at="2026-08-30T00:16:00+00:00",
        )
        self.assertEqual(terminal[0]["items"][0]["used_length_mm"], 50)
        self.assertEqual(terminal[0]["job_id"], resumed[0]["job_id"])

    def setUp(self) -> None:
        self.state = EdgeState(
            desired_snapshot={
                "slots": [
                    {"index": 0, "spool": {"id": 99}, "usage_route_proof": "a"},
                    {"index": 1, "spool": {"id": 100}, "usage_route_proof": "b"},
                ]
            }
        )

    def test_periodic_and_terminal_events_use_one_stable_route(self) -> None:
        self.assertEqual(
            capture_usage_events(
                self.state,
                snapshot(state="printing", filament_used=0, print_duration=0, active_slot=0),
                observed_at="2026-01-01T00:00:00+00:00",
            ),
            [],
        )
        self.assertEqual(
            capture_usage_events(
                self.state,
                snapshot(state="printing", filament_used=100, print_duration=299, active_slot=0),
                observed_at="2026-01-01T00:04:59+00:00",
            ),
            [],
        )
        periodic = capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=120, print_duration=300, active_slot=0),
            observed_at="2026-01-01T00:05:00+00:00",
        )
        self.assertEqual(len(periodic), 1)
        self.assertEqual(periodic[0]["event_type"], "checkpoint")
        self.assertEqual(periodic[0]["items"][0]["spool_id"], 99)
        self.assertEqual(periodic[0]["items"][0]["used_length_mm"], 120)

        terminal = capture_usage_events(
            self.state,
            snapshot(state="complete", filament_used=150, print_duration=330, active_slot=0),
            observed_at="2026-01-01T00:05:30+00:00",
        )
        self.assertEqual(len(terminal), 1)
        self.assertEqual(terminal[0]["outcome"], "completed")
        self.assertEqual(terminal[0]["items"][0]["used_length_mm"], 30)
        self.assertEqual(
            capture_usage_events(
                self.state,
                snapshot(state="complete", filament_used=150, print_duration=330, active_slot=0),
                observed_at="2026-01-01T00:06:00+00:00",
            ),
            [],
        )

    def test_route_change_drops_only_the_ambiguous_polling_interval(self) -> None:
        capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=0, print_duration=0, active_slot=0),
            observed_at="2026-01-01T00:00:00+00:00",
        )
        capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=100, print_duration=100, active_slot=0),
            observed_at="2026-01-01T00:01:40+00:00",
        )
        changed = capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=120, print_duration=120, active_slot=1),
            observed_at="2026-01-01T00:02:00+00:00",
        )
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["reasons"], ["tool_change"])
        self.assertEqual(changed[0]["items"][0]["spool_id"], 99)
        self.assertEqual(changed[0]["items"][0]["used_length_mm"], 100)

        terminal = capture_usage_events(
            self.state,
            snapshot(state="cancelled", filament_used=150, print_duration=150, active_slot=1),
            observed_at="2026-01-01T00:02:30+00:00",
        )
        self.assertEqual(terminal[0]["outcome"], "cancelled")
        self.assertEqual(terminal[0]["items"][0]["spool_id"], 100)
        self.assertEqual(terminal[0]["items"][0]["used_length_mm"], 30)

    def test_single_desired_feed_supports_provider_without_slot_topology(self) -> None:
        state = EdgeState(
            desired_snapshot={
                "slots": [{"index": 7, "spool": {"id": 55}, "usage_route_proof": "c"}]
            }
        )
        capture_usage_events(
            state,
            snapshot(state="printing", filament_used=0, print_duration=0, active_slot=None),
            observed_at="2026-01-01T00:00:00+00:00",
        )
        event = capture_usage_events(
            state,
            snapshot(state="printing", filament_used=50, print_duration=300, active_slot=None),
            observed_at="2026-01-01T00:05:00+00:00",
        )[0]
        self.assertEqual(
            event["items"][0],
            {
                "slot_index": 7,
                "spool_id": 55,
                "used_length_mm": 50.0,
                "evidence": "route_proof",
                "usage_route_proof": "c",
                "usage_started_at": "2026-01-01T00:00:00+00:00",
                "usage_ended_at": "2026-01-01T00:05:00+00:00",
                "position_axis": "print_mm",
                "position_from": 0,
                "position_to": 50,
            },
        )

    def test_segments_are_versioned_and_ordered_across_restart(self) -> None:
        capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=0, print_duration=0, active_slot=0),
            observed_at="2026-01-01T00:00:00+00:00",
        )
        first = capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=40, print_duration=300, active_slot=0),
            observed_at="2026-01-01T00:05:00+00:00",
        )[0]
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            store.save(self.state)
            self.state = store.load()
        second = capture_usage_events(
            self.state,
            snapshot(state="complete", filament_used=60, print_duration=320, active_slot=0),
            observed_at="2026-01-01T00:05:20+00:00",
        )[0]

        self.assertEqual(first["contract_version"], 2)
        self.assertEqual(first["segment_sequence"], 1)
        self.assertEqual(second["segment_sequence"], 2)

    def test_books_kept_by_an_earlier_edge_continue_the_same_job(self) -> None:
        # Edge updated in the middle of a print: its saved books use the
        # earlier keys and must carry on, not start the job over.
        self.state.usage_tracker = {
            "job_id": "edge-old:job",
            "file_name": "part.gcode",
            "started_at": "2026-01-01T00:00:00+00:00",
            "last_state": "printing",
            "last_filament_used_mm": 40.0,
            "last_print_duration_s": 40.0,
            "last_total_duration_s": 50.0,
            "last_emitted_print_duration_s": 0.0,
            "route": {"slot_index": 0, "spool_id": 99, "usage_route_proof": "a"},
            "estimate_source": None,
            "next_segment_sequence": 3,
            "pending_length_mm": 40.0,
            "terminal_emitted": False,
        }
        (event,) = capture_usage_events(
            self.state,
            snapshot(state="complete", filament_used=70, print_duration=70, active_slot=0),
            observed_at="2026-01-01T00:01:10+00:00",
        )

        self.assertEqual(
            (event["job_id"], event["segment_sequence"], event["outcome"]),
            ("edge-old:job", 3, "completed"),
        )
        self.assertEqual(event["items"][0]["used_length_mm"], 70)

    def test_disconnect_flushes_only_previously_attributed_pending_usage(self) -> None:
        capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=0, print_duration=0, active_slot=0),
            observed_at="2026-01-01T00:00:00+00:00",
        )
        capture_usage_events(
            self.state,
            snapshot(state="printing", filament_used=40, print_duration=40, active_slot=0),
            observed_at="2026-01-01T00:00:40+00:00",
        )
        event = capture_pending_usage_event(
            self.state,
            observed_at="2026-01-01T00:00:45+00:00",
            reason="disconnect",
        )[0]

        self.assertEqual(event["reasons"], ["disconnect"])
        self.assertEqual(event["items"][0]["spool_id"], 99)
        self.assertEqual(event["items"][0]["used_length_mm"], 40)
        self.assertEqual(
            capture_pending_usage_event(
                self.state,
                observed_at="2026-01-01T00:00:50+00:00",
                reason="disconnect",
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()


class UncountedJobTest(unittest.TestCase):
    """A job that charged nothing must say why, not look like a clean print."""

    def _finish(self, state: EdgeState, active_slot: int) -> dict:
        capture_usage_events(
            state,
            snapshot(state="printing", filament_used=0, print_duration=0, active_slot=active_slot),
            observed_at="2026-01-01T00:00:00+00:00",
        )
        done = snapshot(
            state="complete", filament_used=90, print_duration=60, active_slot=active_slot
        )
        (event,) = capture_usage_events(state, done, observed_at="2026-01-01T00:01:00+00:00")
        return event

    def test_reason_is_reported_only_when_nothing_was_charged(self) -> None:
        assigned = {"slots": [{"index": 0, "spool": {"id": 99}, "usage_route_proof": "a"}]}
        self.assertEqual(
            self._finish(EdgeState(desired_snapshot={"slots": []}), 0)["skipped"],
            [{"reason": "slot_without_spool", "slot_index": 0, "used_length_mm": 90}],
        )
        self.assertEqual(
            self._finish(EdgeState(desired_snapshot=assigned), 1)["skipped"],
            [{"reason": "slot_without_spool", "slot_index": 1, "used_length_mm": 90}],
        )
        self.assertNotIn("skipped", self._finish(EdgeState(desired_snapshot=assigned), 0))
