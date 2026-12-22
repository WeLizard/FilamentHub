"""A job that ends having charged no filament always says why.

Every printer that reports one running counter (Flashforge, Klipper, and the
slicer's estimate for Creality, Anycubic, Elegoo, Prusa and Snapmaker) is
charged through the same books, and FH Edge runs a copy of them. Without a
reason the site would show a print that used nothing when it simply was not
counted, and the person would trust a spool that is lighter than it says.
"""

from __future__ import annotations

import importlib.util
import random
import re

import pytest

from .filamenthub_plugin_test_support import PLUGIN_ROOT

_SPEC = importlib.util.spec_from_file_location(
    "filamenthub_usage_books_under_test", PLUGIN_ROOT / "filamenthub_usage_books.py"
)
assert _SPEC is not None and _SPEC.loader is not None
books_module = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(books_module)

A = {"slot_index": 0, "spool_id": 11, "usage_route_proof": "proof-a"}
B = {"slot_index": 1, "spool_id": 12, "usage_route_proof": "proof-b"}
NO_SPOOL = {"reason": "no_spool_assigned"}
EMPTY_SLOT = {"reason": "slot_without_spool", "slot_index": 1}
UNREACHABLE = {"reason": "printer_unreachable"}
NO_ASSIGNMENTS = {"reason": "assignments_unavailable"}
QUEUE_FULL = {"reason": "usage_queue_full"}
NO_LENGTH = {"reason": "job_length_unknown"}
NOTHING = {"reason": "nothing_counted"}
# What the site accepts as a reason (backend/app/schemas/printer_usage.py).
SERVER_REASON = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


def told(state, used, route=A, issue=None):
    return ("reading", {"state": state, "filament_used_mm": used}, route, issue)


def untold(state, route=A, issue=None):
    """A reading of a job whose printer gives no length, as a Creator 5 does."""
    usage = {"state": state, "filament_used_mm": 0.0, "uncounted": "job_length_unknown"}
    return ("reading", usage, route, issue)


def lost(issue):
    """No reading: the printer did not answer, or nothing can be charged now."""
    return ("lost", None, None, issue)


def run(steps, file_name="part.gcode", books=None, minute=0):
    books = {} if books is None else books
    events = []
    for index, (_, usage, route, issue) in enumerate(steps):
        at = "2026-12-21T10:%02d:%02d+00:00" % divmod(minute + index, 60)
        if usage is not None:
            usage = dict(usage, file_name=file_name, duration_s=60.0 * (minute + index))
        events += books_module.capture_counter_usage(books, usage, route, at, issue, "test")
    return events


def charged(events):
    return sum(item["used_length_mm"] for event in events for item in event["items"])


CASES = [
    pytest.param(
        [told("printing", 0, None, NO_SPOOL), told("printing", 100, None, NO_SPOOL),
         told("complete", 200, None, NO_SPOOL)],
        0, [NO_SPOOL], id="no spool in the feeding slot",
    ),
    pytest.param(
        # SDCP cancelled before the first layer: the estimate never moved.
        [told("printing", 0), told("cancelled", 0)],
        0, [NOTHING], id="the counter never grew",
    ),
    pytest.param(
        [untold("printing"), untold("printing"), untold("complete")],
        0, [NO_LENGTH], id="the printer never tells the length",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), untold("printing"),
         told("printing", 300), told("complete", 400)],
        400, [], id="a length missing from one reading costs nothing",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), untold("complete")],
        100, [NO_LENGTH], id="the end tells no length",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(UNREACHABLE),
         told("printing", 300), told("complete", 400)],
        200, [UNREACHABLE], id="the printer printed while it did not answer",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(UNREACHABLE),
         told("printing", 100), told("complete", 200)],
        200, [], id="an outage while the printer stood still costs nothing",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(NO_ASSIGNMENTS),
         told("printing", 300), told("complete", 400)],
        200, [NO_ASSIGNMENTS], id="the site's assignments could not be read",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(QUEUE_FULL),
         told("printing", 300), told("complete", 400)],
        200, [QUEUE_FULL], id="the queue of unsent usage was full",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), told("printing", 200, None, EMPTY_SLOT),
         told("complete", 300, None, EMPTY_SLOT)],
        100, [EMPTY_SLOT], id="the feed moved to a slot without a spool",
    ),
    pytest.param(
        [lost(UNREACHABLE), told("printing", 0), lost(NO_ASSIGNMENTS), told("printing", 50),
         told("error", 50)],
        0, [NO_ASSIGNMENTS], id="everything printed was held back",
    ),
]


@pytest.mark.parametrize(("steps", "expected_mm", "expected_skipped"), CASES)
def test_a_job_that_lost_usage_says_why(steps, expected_mm, expected_skipped):
    events = run(steps)

    (terminal,) = [event for event in events if event["event_type"] == "terminal"]
    assert charged(events) == pytest.approx(expected_mm)
    assert terminal.get("skipped", []) == expected_skipped


def test_a_job_first_seen_without_its_length_charges_only_what_follows():
    # The counter of the first reading is unknown, so a later one that tells
    # it starts the books instead of charging what was printed before.
    events = run([untold("printing"), told("printing", 500), told("complete", 600)])

    assert charged(events) == pytest.approx(100)
    assert "skipped" not in events[-1]


def test_a_counter_cleared_with_the_job_keeps_what_it_showed_before():
    # A Kobra X on 2.0.2.8 reports the finished job with its counter back at 0.
    events = run([told("printing", 0), told("printing", 1500), told("complete", 0)])

    (terminal,) = [event for event in events if event["event_type"] == "terminal"]
    assert charged(events) == pytest.approx(1500)
    assert terminal["outcome"] == "completed" and "skipped" not in terminal


def test_a_counter_started_again_inside_a_job_does_not_split_the_print():
    # A Kobra 3 Max resumed after an interruption: layer 44, counter from zero again.
    at = "2026-12-22T10:%02d:00+00:00"
    books: dict = {}
    events = []
    for minute, (layer, used) in enumerate([(1, 0), (40, 900), (44, 87), (50, 187)]):
        usage = {"state": "printing", "filament_used_mm": used, "file_name": "a", "layer": layer}
        events += books_module.capture_counter_usage(books, usage, A, at % minute, None, "test")
    usage = {"state": "complete", "filament_used_mm": 287, "file_name": "a", "layer": 60}
    events += books_module.capture_counter_usage(books, usage, A, at % 9, None, "test")

    assert charged(events) == pytest.approx(900 + 100 + 100)
    assert len({event["job_id"] for event in events}) == 1


def test_the_same_file_printed_again_is_another_job():
    books: dict = {}
    events = []
    for minute, (layer, used) in enumerate([(1, 0), (40, 900), (1, 5), (9, 105)]):
        usage = {"state": "printing", "filament_used_mm": used, "file_name": "a", "layer": layer}
        events += books_module.capture_counter_usage(
            books, usage, A, "2026-12-22T10:%02d:00+00:00" % minute, None, "test"
        )
    events += books_module.flush_counter_usage(books, "2026-12-22T11:00:00+00:00", "shutdown")

    assert charged(events) == pytest.approx(900 + 100)
    assert len({event["job_id"] for event in events}) == 2


def test_a_printer_that_does_not_say_what_it_is_doing_loses_nothing():
    # A phase of a newer firmware: the printer counts on.
    events = run([told("printing", 0), told("printing", 100), told("unclear", 150),
                  told("printing", 300), told("complete", 400)])
    assert charged(events) == pytest.approx(400)
    assert "skipped" not in events[-1]
    # Another spool fed meanwhile: its stretch is not charged to the first one.
    events = run([told("printing", 0), told("printing", 100), told("unclear", 150, B),
                  told("printing", 300), told("complete", 400)])
    assert charged(events) == pytest.approx(200)
    # It is no job of its own.
    assert run([told("unclear", 50), told("standby", 0)]) == []


def test_no_job_ends_in_silence_whatever_the_printer_does():
    # Murphy's law: a thousand jobs of random readings, lost answers, held
    # stretches and switched feeds. Every end either charges a spool or says
    # why it charged none, never more than the printer counted.
    rng = random.Random(20261221)
    issues = [UNREACHABLE, NO_ASSIGNMENTS, QUEUE_FULL, None]
    steps: list[tuple]
    books = {}
    minute = 0
    for job in range(1000):
        used = 0.0
        steps = [told("printing", 0.0)]
        for _ in range(rng.randint(0, 12)):
            used += rng.choice([0.0, 0.0, 25.0, 100.0])
            route, issue = rng.choice([(A, None), (A, None), (B, None), (None, NO_SPOOL),
                                       (None, EMPTY_SLOT)])
            steps.append(rng.choice([
                told(rng.choice(["printing", "printing", "paused"]), used, route, issue),
                untold("printing", route, issue),
                lost(rng.choice(issues)),
            ]))
        used += rng.choice([0.0, 50.0])
        route, issue = rng.choice([(A, None), (B, None), (None, NO_SPOOL)])
        end = rng.choice(["complete", "cancelled", "error"])
        steps.append(rng.choice([told(end, used, route, issue), untold(end, route, issue)]))
        steps.append(told("standby", 0.0, None, None))

        events = run(steps, "job-%d.gcode" % job, books, minute)
        minute += len(steps)

        terminals = [event for event in events if event["event_type"] == "terminal"]
        assert len(terminals) == 1, (job, steps)
        (terminal,) = terminals
        # Usage may have gone out in a checkpoint before the end did.
        assert any(event["items"] for event in events) or terminal.get("skipped"), (job, steps)
        assert all(SERVER_REASON.match(entry["reason"]) for entry in terminal.get("skipped", []))
        assert charged(events) <= used + 0.001, (job, steps)
