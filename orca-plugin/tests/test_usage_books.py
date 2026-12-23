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


def uncharged(issue, length_mm):
    """What a job's end says of filament no spool was charged for."""
    return dict(issue, used_length_mm=length_mm)


def charged(events):
    return sum(item["used_length_mm"] for event in events for item in event["items"])


CASES = [
    pytest.param(
        [told("printing", 0, None, NO_SPOOL), told("printing", 100, None, NO_SPOOL),
         told("complete", 200, None, NO_SPOOL)],
        0, [uncharged(NO_SPOOL, 200)], id="no spool in the feeding slot",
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
        200, [uncharged(UNREACHABLE, 200)], id="the printer printed while it did not answer",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(UNREACHABLE),
         told("printing", 100), told("complete", 200)],
        200, [], id="an outage while the printer stood still costs nothing",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(NO_ASSIGNMENTS),
         told("printing", 300), told("complete", 400)],
        200, [uncharged(NO_ASSIGNMENTS, 200)], id="the site's assignments could not be read",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), lost(QUEUE_FULL),
         told("printing", 300), told("complete", 400)],
        200, [uncharged(QUEUE_FULL, 200)], id="the queue of unsent usage was full",
    ),
    pytest.param(
        [told("printing", 0), told("printing", 100), told("printing", 200, None, EMPTY_SLOT),
         told("complete", 300, None, EMPTY_SLOT)],
        100, [uncharged(EMPTY_SLOT, 200)], id="the feed moved to a slot without a spool",
    ),
    pytest.param(
        [lost(UNREACHABLE), told("printing", 0), lost(NO_ASSIGNMENTS), told("printing", 50),
         told("error", 50)],
        0, [uncharged(NO_ASSIGNMENTS, 50)], id="everything printed was held back",
    ),
    pytest.param(
        [told("printing", 0, None, NO_SPOOL), told("printing", 100, None, NO_SPOOL),
         told("printing", 150), told("complete", 400)],
        250, [uncharged(NO_SPOOL, 150)], id="the spool was chosen in the middle of the print",
    ),
    pytest.param(
        [told("printing", 0, None, EMPTY_SLOT), told("printing", 100, None, EMPTY_SLOT),
         told("printing", 150, None, {"reason": "active_slot_unknown"}),
         told("printing", 200, None, EMPTY_SLOT), told("complete", 240, None, EMPTY_SLOT)],
        0, [uncharged(EMPTY_SLOT, 190), uncharged({"reason": "active_slot_unknown"}, 50)],
        id="each reason has its own length",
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
    # The site reads a stretch as one run of the counter, so it is cut there.
    assert places(events) == [("print_mm", 0, 900), ("print_mm", 87, 287)]


@pytest.mark.parametrize(
    ("used", "extra", "expected_mm"),
    [
        # A Flashforge estimates its progress, and the figure wavers.
        ([0, 700, 690, 705, 1400, 1380, 2000], {"estimate_source": "slicer_progress"}, 2000),
        # An estimate that falls by half is still the same print's.
        ([0, 700, 300, 900, 2000], {"estimate_source": "slicer_progress"}, 2000),
        # Klipper takes filament pulled back at a pause off its counter.
        ([0, 2500, 2420, 2480, 5000], {}, 5000),
    ],
)
def test_a_counter_that_steps_back_does_not_cut_the_print_in_two(used, extra, expected_mm):
    """One print of five hours used to become eight, seven of them never ending."""
    states = ["printing"] * (len(used) - 1) + ["complete"]
    books, events = {}, []
    for minute, (state, length) in enumerate(zip(states, used)):
        usage = {"state": state, "filament_used_mm": length, "file_name": "a",
                 "duration_s": 400.0 * (minute + 1), **extra}
        at = "2026-12-23T10:%02d:00+00:00" % minute
        events += books_module.capture_counter_usage(books, usage, A, at, None, "test")
    assert len({event["job_id"] for event in events}) == 1
    assert [event["event_type"] for event in events].count("terminal") == 1
    assert charged(events) == pytest.approx(expected_mm)


@pytest.mark.parametrize(("route", "issue"), [(A, None), (None, EMPTY_SLOT)])
def test_the_last_stretch_belongs_to_the_slot_that_fed_until_the_end(route, issue):
    """A Flashforge names no slot once the job is over; its end used to be lost."""
    events = run([
        told("printing", 0, route, issue), told("printing", 900, route, issue),
        told("complete", 1000, None, {"reason": "active_slot_unknown"}),
    ])
    assert charged(events) == (1000 if route else 0)
    assert events[-1].get("skipped") == (None if route else [uncharged(EMPTY_SLOT, 1000)])


def test_the_same_file_started_over_is_another_job_by_its_clock():
    books, events = {}, []
    for minute, (used, duration) in enumerate([(0, 1), (900, 1800), (5, 60), (105, 900)]):
        usage = {"state": "printing", "filament_used_mm": used, "file_name": "a",
                 "duration_s": float(duration)}
        at = "2026-12-23T10:%02d:00+00:00" % minute
        events += books_module.capture_counter_usage(books, usage, A, at, None, "test")
    assert len({event["job_id"] for event in events}) == 2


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


def places(events):
    return [
        (item["position_axis"], round(item["position_from"], 6), round(item["position_to"], 6))
        for event in events for item in event["items"]
    ]


def times(events):
    return [
        (item["usage_started_at"][11:19], item["usage_ended_at"][11:19])
        for event in events for item in event["items"]
    ]


def test_every_amount_says_where_in_the_print_it_was_used_and_when():
    events = run([told("printing", 40), told("printing", 40), told("printing", 90),
                  told("paused", 100), told("paused", 100), told("printing", 100),
                  told("printing", 160), told("printing", 200, B), told("printing", 250, B),
                  untold("printing", B), told("complete", 300, B)])

    assert places(events) == [
        ("print_mm", 40, 100), ("print_mm", 100, 160), ("print_mm", 200, 300),
    ]
    # From the last reading before the filament moved to the one that saw it.
    assert times(events) == [
        ("10:00:01", "10:00:03"), ("10:00:05", "10:00:06"), ("10:00:07", "10:00:10"),
    ]


def test_an_estimate_is_placed_by_its_share_of_the_job():
    def estimated(state, used, total):
        kind, usage, route, issue = told(state, used)
        return kind, dict(usage, estimate_source="slicer_gcode", total_mm=total), route, issue

    # Two helpers with other figures for the same file agree on how far it is.
    for total in (1000.0, 1010.0):
        events = run([estimated("printing", 0, total), estimated("printing", total / 4, total),
                      estimated("complete", total, total)])
        assert places(events) == [("print_share", 0, 1)]


def test_a_helper_on_standby_counts_like_the_one_deducted():
    def desired(key):
        return {"slots": [{"index": 0, "assignment_revision": 1, "spool": {"id": 11},
                           key: "proof-a"}]}

    counts, waits = desired("usage_route_proof"), desired("standby_route_proof")
    assert books_module.counter_usage_held(waits, False) == (False, None)
    assert books_module.usage_on_standby(waits) and not books_module.usage_on_standby(counts)
    routes = [books_module.counter_usage_route([], source)[0] for source in (counts, waits)]
    # The same proof under both names: taking over does not cut a stretch.
    events = run([told("printing", 0, routes[1]), told("printing", 50, routes[0]),
                  told("printing", 90, routes[1]), told("complete", 120, routes[0])])
    assert places(events) == [("print_mm", 0, 120)]
    # An older site names no proof at all to a helper it does not deduct.
    bare = {"slots": [{"index": 0, "spool": {"id": 11}}]}
    assert books_module.counter_usage_held(bare, False) == (True, None)


def test_books_begun_by_an_older_plugin_go_on_without_a_guess():
    books = {}
    run([told("printing", 0), told("printing", 100)], books=books)
    for key in ("read_at", "pending_from_mm", "pending_since", "pending_until", "total_mm"):
        books["tracker"].pop(key)
    events = run([told("paused", 150), told("printing", 150), told("complete", 200)],
                 books=books, minute=2)
    (old,), (new,) = (event["items"] for event in events)
    assert old["used_length_mm"] == 150 and "position_axis" not in old
    assert (new["position_from"], new["position_to"]) == (150, 200)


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
        told_uncharged = sum(
            entry.get("used_length_mm", 0.0) for entry in terminal.get("skipped", [])
        )
        assert charged(events) + told_uncharged <= used + 0.001, (job, steps)
        # Each stretch is as long as what it charges and begins, in the print
        # and in time, no earlier than the one before it ended.
        reached, clock = 0.0, ""
        for event in events:
            for item in event["items"]:
                length = item["position_to"] - item["position_from"]
                assert length == pytest.approx(item["used_length_mm"]), (job, steps)
                assert item["position_from"] >= reached - 0.001, (job, steps)
                assert clock <= item["usage_started_at"] <= item["usage_ended_at"], (job, steps)
                assert item["usage_ended_at"] <= event["observed_at"], (job, steps)
                reached, clock = item["position_to"], item["usage_ended_at"]
