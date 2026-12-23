"""Printers that count nothing themselves are counted by the file they printed.

The Centauri printers and a Prusa name the layer or the percent of a job, never
its filament. Edge keeps a log of the readings and, when the job is over, plays
it through the plugin's books with the figures of the printer's own file.
"""

from __future__ import annotations

import http.server
import json
import random
import socket
import threading
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

from job_files import bgcode, settled

from filamenthub_edge import job_usage
from filamenthub_edge.errors import JobFileError, ProviderUnavailable
from filamenthub_edge.http import JsonHttpClient
from filamenthub_edge.job_usage import JobFileUsage
from filamenthub_edge.providers import job_file
from filamenthub_edge.providers._job_gcode import slicer_estimate_usage
from filamenthub_edge.providers._usage_books import capture_counter_usage, counter_usage_route
from filamenthub_edge.providers.base import ProviderSnapshot
from filamenthub_edge.state import EdgeState
from filamenthub_edge.usage import capture_pending_usage_event

START = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
UNAVAILABLE = {"reason": "print_file_unavailable"}


def at(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def lengths(layers: int = 100, per_layer: float = 10.0, changes: tuple[int, ...] = ()) -> dict:
    """A job of equal layers that changes its filament at the start of ``changes``."""
    return {
        "lengths": [round(per_layer * (index + 1), 1) for index in range(layers)],
        "switches": [
            sum(change <= index + 1 for change in changes) for index in range(layers)
        ],
        "total_mm": per_layer * layers,
        "source": "printer_job_file",
    }


def desired(*spools: int | None) -> dict[str, Any]:
    return {
        "slots": [
            {
                "index": index,
                "spool": {"id": spool} if spool else None,
                "usage_route_proof": f"proof-{spool}",
            }
            for index, spool in enumerate(spools)
        ]
    }


class Printer:
    """One connection: readings go in, usage events come out."""

    def __init__(self, file: dict[str, Any] | Exception | None = None) -> None:
        self.file = file or lengths()
        self.asked: list[Any] = []
        self.usage = JobFileUsage(self.read)
        self.state = EdgeState(desired_snapshot=desired(11, 12))
        self.events: list[dict[str, Any]] = []
        self.now = 0.0

    def read(self, file: Any) -> dict[str, Any]:
        self.asked.append(file)
        if isinstance(self.file, Exception):
            raise self.file
        return self.file

    def restart(self) -> None:
        """Edge stops and starts: only what was saved remains."""
        kept = json.loads(json.dumps(self.state.usage_tracker))
        self.state = EdgeState(
            desired_snapshot=self.state.desired_snapshot, usage_tracker=kept
        )
        self.usage = JobFileUsage(self.read)

    def reads(
        self,
        state: str,
        layer: int | None = None,
        *,
        job: str | None = "part.gcode",
        slot: int | None = 0,
        after: float = 30,
        total: int | None = 100,
        ended: str | None = None,
        run: str | None = None,
        wait: bool = True,
        **more: Any,
    ) -> list[dict[str, Any]]:
        self.now += after
        printer: dict[str, Any] = {"state": state, **more}
        if state != "idle":
            printer.update(job_name=job, total_layers=total, current_layer=layer)
        printer = {key: value for key, value in printer.items() if value is not None}
        slots = [
            {"provider_index": index, "active_feed": index == slot} for index in range(2)
        ]

        def read() -> list[dict[str, Any]]:
            self.usage.observed(
                ProviderSnapshot(printer, slots, True, []),
                file="/local/" + job if job and state != "idle" else None,
                run=run,
                ended_state=ended,
            )
            return self.usage.capture(self.state, observed_at=at(self.now))

        events = settled(self.usage, read) if wait else read()
        json.dumps(self.state.usage_tracker)
        self.events += events
        return events

    @property
    def open(self) -> bool:
        assert self.state.usage_tracker is not None
        return self.state.usage_tracker["terminal_emitted"] is not True

    def charged(self) -> dict[int, float]:
        result: dict[int, float] = {}
        for event in self.events:
            for item in event["items"]:
                result[item["spool_id"]] = result.get(item["spool_id"], 0) + item["used_length_mm"]
        return {spool: round(length, 1) for spool, length in result.items()}

    def ends(self) -> list[tuple[str, list[dict[str, Any]]]]:
        return [
            (event["outcome"], event.get("skipped", []))
            for event in self.events
            if event["event_type"] == "terminal"
        ]


class JobLogTest(unittest.TestCase):
    def test_a_finished_job_is_charged_by_the_file_the_printer_kept(self) -> None:
        printer = Printer()

        self.assertEqual(printer.reads("preparing", 0), [])
        self.assertEqual(printer.reads("printing", 40, after=1800), [])
        self.assertTrue(printer.open)
        self.assertEqual(printer.asked, [], "the file is not asked for while it prints")
        printer.reads("finished", 100, after=1800)

        self.assertEqual(printer.asked, ["/local/part.gcode"])
        self.assertEqual(printer.charged(), {11: 1000.0})
        self.assertEqual(printer.ends(), [("completed", [])])
        self.assertFalse(printer.open)
        (terminal,) = printer.events
        self.assertEqual(terminal["started_at"], at(30))
        self.assertEqual(terminal["observed_at"], at(3630))
        (item,) = terminal["items"]
        self.assertEqual(
            (item["consumption_kind"], item["estimate_source"], item["usage_route_proof"]),
            ("estimated", "printer_job_file", "proof-11"),
        )

    def test_a_cancelled_job_is_charged_through_the_layer_it_reached(self) -> None:
        printer = Printer()
        printer.reads("printing", 0)
        printer.reads("printing", 40)
        # The layer is back at 0 once the job is stopped.
        printer.reads("failed", 0)

        self.assertEqual(printer.charged(), {11: 400.0})
        self.assertEqual(printer.ends(), [("failed", [])])

    def test_a_printer_that_goes_straight_to_idle_still_closes_its_job(self) -> None:
        cases = [
            # The printer's own word, the time that was left, the last layer, none of them.
            ({"remaining_seconds": 900}, 60, "finished", "completed", 1000.0),
            ({"remaining_seconds": 40}, 60, None, "completed", 1000.0),
            ({"remaining_seconds": 900}, 100, None, "completed", 1000.0),
            ({"remaining_seconds": 900}, 60, None, "failed", 600.0),
        ]
        for more, layer, ended, outcome, length in cases:
            with self.subTest(outcome=outcome, layer=layer, ended=ended):
                printer = Printer()
                printer.reads("printing", 0, remaining_seconds=2000)
                printer.reads("printing", layer, **more)
                printer.reads("idle", ended=ended)
                self.assertEqual(printer.charged(), {11: length})
                self.assertEqual(printer.ends(), [(outcome, [])])

    def test_a_job_seen_from_the_middle_is_charged_from_there(self) -> None:
        printer = Printer()
        printer.reads("printing", 70)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 300.0})

    def test_each_spool_is_charged_for_the_stretch_it_fed(self) -> None:
        # One colour change at layer 51, seen between two readings.
        printer = Printer(lengths(changes=(51,)))
        printer.reads("printing", 0)
        printer.reads("printing", 50)
        printer.reads("printing", 52, slot=1)
        printer.reads("finished", 100, slot=1)
        # Layers 51 and 52 hold the change: nobody is charged for them.
        self.assertEqual(printer.charged(), {11: 500.0, 12: 480.0})

    def test_a_colour_change_and_back_between_readings_is_charged_to_nobody(self) -> None:
        printer = Printer(lengths(changes=(41, 43)))
        for layer in (0, 40, 45):
            printer.reads("printing", layer)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 950.0})

    def test_a_spool_put_in_on_the_site_during_the_print_is_charged_from_then(self) -> None:
        printer = Printer()
        printer.state.desired_snapshot = desired(None, 12)
        printer.reads("printing", 0)
        printer.reads("printing", 30)
        printer.state.desired_snapshot = desired(11, 12)
        printer.reads("printing", 40)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 600.0})
        self.assertEqual(
            printer.ends(),
            [("completed", [
                {"reason": "slot_without_spool", "slot_index": 0, "used_length_mm": 400.0}
            ])],
        )

    def test_without_a_spool_the_job_still_tells_how_much_it_used(self) -> None:
        printer = Printer()
        printer.state.desired_snapshot = desired(None, None)
        printer.reads("printing", 0)
        printer.reads("printing", 50)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {})
        self.assertEqual(
            printer.ends(),
            [("completed", [
                {"reason": "slot_without_spool", "slot_index": 0, "used_length_mm": 1000.0}
            ])],
        )

    def test_a_job_stopped_before_its_first_layer_used_nothing(self) -> None:
        printer = Printer()
        printer.reads("preparing", 0)
        printer.reads("failed", 0)
        self.assertEqual(printer.asked, [])
        self.assertEqual(printer.ends(), [("failed", [{"reason": "nothing_counted"}])])

    def test_what_was_printed_while_the_printer_did_not_answer_is_not_charged(self) -> None:
        printer = Printer()
        printer.reads("printing", 0)
        printer.reads("printing", 20)
        for _ in range(3):
            printer.now += 30
            self.assertEqual(
                capture_pending_usage_event(
                    printer.state, observed_at=at(printer.now), reason="disconnect"
                ),
                [],
            )
        printer.reads("printing", 30)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 900.0})
        self.assertEqual(
            printer.ends(),
            [("completed", [{"reason": "printer_unreachable", "used_length_mm": 100.0}])],
        )

    def test_a_job_is_counted_after_edge_was_off_and_the_printer_too(self) -> None:
        printer = Printer()
        printer.reads("printing", 0)
        printer.reads("printing", 50, remaining_seconds=3000)
        printer.restart()
        printer.reads("idle", after=20 * 3600)
        self.assertEqual(printer.charged(), {11: 1000.0})
        self.assertEqual(printer.ends(), [("completed", [])])

    def test_another_helper_counting_the_printer_leaves_the_job_alone(self) -> None:
        printer = Printer()
        assert printer.state.desired_snapshot is not None
        for slot in printer.state.desired_snapshot["slots"]:
            slot.pop("usage_route_proof")
        printer.reads("printing", 0)
        printer.reads("printing", 50)
        printer.reads("finished", 100)
        self.assertEqual((printer.events, printer.asked, printer.open), ([], [], False))

    def test_a_job_the_plugin_is_deducted_for_is_counted_in_reserve(self) -> None:
        printer = Printer()
        assert printer.state.desired_snapshot is not None
        for slot in printer.state.desired_snapshot["slots"]:
            slot["standby_route_proof"] = slot.pop("usage_route_proof")
        printer.reads("printing", 0)
        printer.reads("printing", 50)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 1000.0})

    def test_a_job_two_helpers_share_is_charged_only_where_edge_had_the_right(self) -> None:
        # The site gives the proofs to one helper at a time. The plugin counts to
        # layer 40 and from 70 on; between them OrcaSlicer is closed.
        printer = Printer()
        without = desired(11, 12)
        for slot in without["slots"]:
            slot.pop("usage_route_proof")
        for layer, ours in ((0, False), (40, False), (41, True), (70, True), (71, False)):
            printer.state.desired_snapshot = desired(11, 12) if ours else without
            printer.reads("printing", layer)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 290.0})

    def test_a_zero_or_a_step_back_in_mid_print_is_not_a_new_print(self) -> None:
        for run in (None, "8a1b"):
            for slip in (0, 39):
                with self.subTest(run=run, slip=slip):
                    printer = Printer()
                    for layer in (0, 40, slip, slip, 41):
                        printer.reads("printing", layer, run=run)
                    printer.reads("finished", 100, run=run)
                    self.assertEqual(printer.charged(), {11: 1000.0})
                    self.assertEqual(printer.ends(), [("completed", [])])

    def test_the_same_file_printed_again_unseen_is_two_prints(self) -> None:
        printer = Printer()
        printer.reads("printing", 0, run="one")
        printer.reads("printing", 60, run="one", remaining_seconds=600)
        # Edge was off for the night; the printer is at layer 70 of the next one.
        printer.reads("printing", 70, run="two", after=12 * 3600)
        printer.reads("finished", 100, run="two")
        printer.reads("idle")
        self.assertEqual(printer.charged(), {11: 1300.0})
        self.assertEqual(printer.ends(), [("completed", []), ("completed", [])])

    def test_without_a_number_a_new_print_is_told_by_its_layers(self) -> None:
        printer = Printer()
        for layer in (0, 90, 0, 1, 50):
            printer.reads("printing", layer)
        printer.reads("finished", 100)
        # What the first layer took between two readings is nobody's.
        self.assertEqual(printer.charged(), {11: 900.0 + 990.0})

    def test_a_reading_that_says_nothing_costs_nothing(self) -> None:
        printer = Printer()
        printer.reads("printing", 0)
        printer.reads("printing", 20)
        printer.reads("unknown", None, job=None)
        printer.reads("printing", 60, job=None)
        printer.reads("unknown", None)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 1000.0})
        self.assertEqual(printer.ends(), [("completed", [])])
        # Said nothing while the colour changed: the file knows.
        printer = Printer(lengths(changes=(40,)))
        printer.reads("printing", 0)
        printer.reads("printing", 20)
        printer.reads("unknown", None)
        printer.reads("printing", 60)
        printer.reads("finished", 100)
        self.assertEqual(printer.charged(), {11: 600.0})

    def test_a_job_counted_twice_after_a_failed_save_is_one_job_to_the_site(self) -> None:
        printer = Printer(lengths(changes=(40,)))
        printer.reads("printing", 0)
        printer.reads("printing", 39)
        printer.reads("printing", 41, slot=1)
        saved = json.loads(json.dumps(printer.state.usage_tracker))
        first = printer.reads("finished", 100, slot=1)
        printer.state.usage_tracker = saved
        self.assertEqual(printer.reads("finished", 100, slot=1, after=0), first)
        self.assertEqual({event["job_id"] for event in first}, {first[0]["job_id"]})
        self.assertEqual(len(first), 2)

    def test_a_log_grows_with_the_changes_not_with_the_readings(self) -> None:
        printer = Printer()
        for reading in range(2000):
            printer.reads("printing", reading // 100)
        self.assertLess(len(json.dumps(printer.state.usage_tracker)), 1500)

    def test_a_log_that_never_stops_growing_is_cut_and_says_so(self) -> None:
        printer = Printer()
        limit = job_usage.MAX_POINTS
        job_usage.MAX_POINTS = 50
        try:
            for reading in range(200):
                printer.reads("printing", reading % 90, slot=reading % 2)
            size = len(json.dumps(printer.state.usage_tracker))
            printer.reads("finished", 100)
        finally:
            job_usage.MAX_POINTS = limit
        self.assertLess(size, 6000)
        self.assertIn(UNAVAILABLE["reason"], [
            issue["reason"] for issue in printer.ends()[-1][1]
        ])


class JobFileRetryTest(unittest.TestCase):
    def finished(self, file: Exception) -> Printer:
        printer = Printer(file)
        printer.reads("printing", 0)
        printer.reads("printing", 60)
        printer.reads("finished", 100)
        return printer

    def test_a_busy_printer_is_asked_again_and_less_and_less_often(self) -> None:
        printer = self.finished(JobFileError("busy"))
        self.assertTrue(printer.open)
        for _ in range(20):
            printer.reads("idle")
        # Ten minutes: at once, after one minute, two and four.
        self.assertEqual(len(printer.asked), 4)
        self.assertEqual(printer.events, [])

        printer.file = lengths()
        printer.reads("idle", after=1000)
        self.assertEqual(printer.charged(), {11: 1000.0})
        # Reported with the time the job really ended at.
        self.assertEqual(printer.events[-1]["observed_at"], at(90))

    def test_a_file_that_never_comes_ends_the_job_with_the_reason(self) -> None:
        printer = self.finished(ProviderUnavailable("gone"))
        for _ in range(12):
            printer.reads("idle", after=2 * 3600)
        self.assertEqual(len(printer.asked), job_usage.MAX_FILE_ATTEMPTS)
        self.assertEqual(printer.charged(), {})
        self.assertEqual(printer.ends(), [("completed", [UNAVAILABLE])])
        self.assertFalse(printer.open)

    def test_a_file_that_cannot_help_is_not_asked_for_twice(self) -> None:
        printer = self.finished(JobFileError("no lengths in it", final=True))
        self.assertEqual(printer.ends(), [("completed", [UNAVAILABLE])])
        # Another file has taken the job's name: 80 layers instead of 100.
        printer = Printer(lengths(layers=80))
        printer.reads("printing", 60)
        printer.reads("finished", 100)
        self.assertEqual(printer.ends(), [("completed", [UNAVAILABLE])])

    def test_the_next_job_is_followed_while_the_last_one_waits_for_its_file(self) -> None:
        printer = self.finished(JobFileError("busy"))
        printer.file = lengths()
        printer.reads("printing", 0, job="next.gcode", after=300)
        printer.reads("printing", 50, job="next.gcode", after=300)
        self.assertEqual(len(printer.asked), 1, "a printing printer is left alone")
        printer.restart()
        printer.reads("finished", 100, job="next.gcode")
        printer.reads("idle")

        self.assertEqual(printer.asked[1:], ["/local/part.gcode", "/local/next.gcode"])
        self.assertEqual(printer.charged(), {11: 2000.0})
        self.assertEqual([event["file_name"] for event in printer.events],
                         ["part.gcode", "next.gcode"])

    def test_a_file_that_takes_minutes_does_not_stop_the_readings(self) -> None:
        printer = Printer()
        arrived = threading.Event()
        self.addCleanup(arrived.set)

        def slowly(file: Any) -> dict[str, Any]:
            printer.asked.append(file)
            arrived.wait(30)
            return lengths()

        printer.usage = JobFileUsage(slowly)
        printer.reads("printing", 0)
        printer.reads("printing", 60)
        self.assertEqual(printer.reads("finished", 100, wait=False), [])
        # The next job starts while the file is still on its way.
        for layer in (0, 40):
            self.assertEqual(printer.reads("printing", layer, job="next.gcode", wait=False), [])
        self.assertEqual(printer.asked, ["/local/part.gcode"])

        arrived.set()
        printer.reads("printing", 50, job="next.gcode")
        self.assertEqual([event["file_name"] for event in printer.events], ["part.gcode"])
        printer.reads("finished", 100, job="next.gcode")
        self.assertEqual(printer.charged(), {11: 2000.0})

    def test_a_file_edge_does_not_survive_is_not_tried_for_ever(self) -> None:
        printer = Printer()
        never = threading.Event()
        self.addCleanup(never.set)
        printer.reads("printing", 0)
        printer.reads("printing", 60)
        for _ in range(job_usage.MAX_FILE_ATTEMPTS):
            printer.usage = JobFileUsage(lambda file: never.wait(30) and {} or {})
            printer.reads("finished", 100, wait=False, after=3 * 3600)
            self.assertIsNotNone(printer.usage.reading)
            printer.restart()
        printer.reads("idle", after=3 * 3600)
        self.assertEqual(printer.asked, [])
        self.assertEqual(printer.ends(), [("completed", [UNAVAILABLE])])

    def test_a_profile_that_marks_each_layer_twice_is_the_same_file(self) -> None:
        printer = Printer(lengths(layers=200, per_layer=5.0))
        printer.reads("printing", 0)
        printer.reads("printing", 60)
        printer.reads("failed", 60)
        self.assertEqual(printer.charged(), {11: 600.0})

    def test_a_clock_set_back_does_not_put_the_file_off_for_years(self) -> None:
        printer = self.finished(JobFileError("busy"))
        printer.file = lengths()
        printer.reads("idle", after=-400 * 24 * 3600)
        self.assertEqual(printer.charged(), {11: 1000.0})


class SameAsThePluginTest(unittest.TestCase):
    def test_a_job_counted_at_its_end_costs_what_it_costs_counted_live(self) -> None:
        rng = random.Random(20261222)
        for number in range(400):
            file = lengths(changes=tuple(rng.sample(range(2, 100), rng.randint(0, 4))))
            printer = Printer(file)
            printer.state.desired_snapshot = desired(11, rng.choice([12, None]))
            live: dict[str, Any] = {}
            events: list[dict[str, Any]] = []
            layer, slot = rng.randint(0, 60), 0
            steps = [("printing", layer, slot)]
            for _ in range(rng.randint(1, 15)):
                layer = min(100, layer + rng.choice([0, 0, 1, 7, 20]))
                slot = rng.choice([0, 0, 0, 1, None])
                state = rng.choice(["printing", "printing", "paused", "unknown"])
                steps.append((state, rng.choice([layer] * 9 + [0]), slot))
            end = rng.choice(["finished", "failed"])
            steps.append((end, layer, slot))
            for state, layer, slot in steps:
                printer.reads(state, layer, slot=slot)
                reading = {"state": state, "job_name": "part.gcode", "current_layer": layer,
                           "total_layers": 100}
                usage, mark = slicer_estimate_usage(reading, file, live.get("tracker"))
                slots = [{"provider_index": i, "active_feed": i == slot} for i in range(2)]
                route, issue = counter_usage_route(slots, printer.state.desired_snapshot)
                route = {**route, "feed_mark": mark} if route else None
                events += capture_counter_usage(live, usage, route, at(printer.now), issue)

            def told(events: list[dict[str, Any]]) -> list[Any]:
                return [
                    {key: value for key, value in event.items() if key != "job_id"}
                    for event in events
                ]

            if printer.asked:
                self.assertEqual(told(printer.events), told(events), (number, steps))
            else:
                # Nobody to charge: the same ends, without asking for the file.
                self.assertEqual(printer.charged(), {})
                self.assertFalse(any(event["items"] for event in events), (number, steps))


GCODE = (
    b"; generated by ElegooSlicer\nM83\nT0\n"
    + b"".join(b";LAYER_CHANGE\nG1 X10 Y10 E1.5\n" for _ in range(20))
    + b"; filament used [mm] = 30.00\n; filament used [g] = 0.09\n"
)
PADDING = b"; " + b"x" * 61 + b"\n"


class Files:
    """A printer's web server that gives out one body."""

    def __init__(
        self, body: bytes = GCODE, *, status: int = 200, chunked: bool = False, cut: bool = False
    ) -> None:
        self.asked: list[str] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802
                outer.asked.append(self.path)
                self.send_response(status)
                # A Centauri Carbon 2 sends both headers.
                self.send_header("Content-Length", str(len(body)))
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for start in range(0, len(body) // (2 if cut else 1), 65536):
                        part = body[start : start + 65536]
                        if chunked:
                            part = b"%x\r\n%s\r\n" % (len(part), part)
                        self.wfile.write(part)
                    if chunked and not cut:
                        self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    pass
                self.close_connection = True

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self) -> Files:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    def read(self, *, stopping: Any = lambda: False, timeout: float = 3) -> dict[str, Any]:
        client = JsonHttpClient(
            f"http://127.0.0.1:{self.server.server_port}", allow_http=True, timeout=timeout
        )
        return job_file.read_job_lengths(client, "/local/part.gcode", stopping=stopping)


class JobFileTest(unittest.TestCase):
    def test_a_text_g_code_is_read_layer_by_layer(self) -> None:
        for chunked in (False, True):
            with self.subTest(chunked=chunked), Files(chunked=chunked) as printer:
                figures = printer.read()
                self.assertEqual(len(figures["lengths"]), 20)
                self.assertEqual((figures["lengths"][9], figures["total_mm"]), (15.0, 30.0))
                self.assertEqual(figures["source"], "printer_job_file")

    def test_a_large_file_passes_through_in_blocks(self) -> None:
        # The summary at the end is found though a block boundary may cut any line.
        with Files(PADDING * 20_000 + GCODE + PADDING * 3000) as printer:
            self.assertEqual(printer.read()["total_mm"], 30.0)

    def test_a_binary_g_code_gives_its_total_from_the_first_blocks(self) -> None:
        metadata = b"filament used [mm]=986.61\nfilament used [g]=3.01\n"
        for options in ({}, {"compressed": True}, {"crc": False}):
            with self.subTest(**options), Files(bgcode(metadata, **options)) as printer:
                self.assertEqual(
                    printer.read(),
                    {
                        "lengths": [986.6],
                        "switches": [0],
                        "total_mm": 986.6,
                        "source": "printer_job_file",
                    },
                )

    def test_a_binary_g_code_of_several_filaments_is_not_guessed_at(self) -> None:
        with Files(bgcode(b"filament used [mm]=986.61, 12.50\n")) as printer:
            with self.assertRaises(JobFileError) as caught:
                printer.read()
            self.assertTrue(caught.exception.final)
        # A tool that prints nothing is no second filament.
        with Files(bgcode(b"filament used [mm]=986.61, 0.00\n")) as printer:
            self.assertEqual(printer.read()["total_mm"], 986.6)

    def test_what_cannot_be_read_says_whether_to_ask_again(self) -> None:
        cases: list[tuple[str, dict[str, Any], bool]] = [
            ("no length in it", {"body": b"G28\nG1 X1 E1\n"}, True),
            ("empty", {"body": b""}, True),
            ("a web page", {"body": b"<html>" + b"x" * 2_000_000}, True),
            ("a broken binary file", {"body": b"GCDE\x01\0\0\0\x01\0" + b"\xff" * 40}, False),
            ("deleted", {"status": 404}, True),
            ("busy printing", {"status": 500}, False),
            ("cut short", {"body": PADDING * 9000 + GCODE, "cut": True}, False),
            ("cut short in pieces",
             {"body": PADDING * 9000 + GCODE, "cut": True, "chunked": True}, False),
        ]
        for name, options, final in cases:
            with self.subTest(name), Files(**options) as printer:
                with self.assertRaises(JobFileError) as caught:
                    printer.read()
                self.assertEqual(caught.exception.final, final)

    def test_a_printer_that_does_not_answer_is_not_waited_for(self) -> None:
        # A Centauri Carbon 2 takes the connection and stays silent while it prints.
        with socket.create_server(("127.0.0.1", 0)) as server:
            client = JsonHttpClient(
                f"http://127.0.0.1:{server.getsockname()[1]}", allow_http=True, timeout=0.3
            )
            with self.assertRaises(JobFileError) as caught:
                job_file.read_job_lengths(client, "/download", stopping=lambda: False)
            self.assertFalse(caught.exception.final)

    def test_a_stopping_edge_does_not_wait_for_the_rest_of_the_file(self) -> None:
        with Files(PADDING * 200_000 + GCODE) as printer:
            calls = iter([False, False, True])
            with self.assertRaisesRegex(JobFileError, "stopping"):
                printer.read(stopping=lambda: next(calls))


if __name__ == "__main__":
    unittest.main()
