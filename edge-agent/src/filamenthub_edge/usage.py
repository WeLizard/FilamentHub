"""Usage of a printer that reports one running filament counter.

The books themselves are the OrcaSlicer plugin's, copied into
``providers/_usage_books.py``: a job costs the same whichever of the two
watched it. This module keeps those books in Edge's durable state and feeds
them what a provider observed.

A provider's ``usage`` reading is what the books read (``state``,
``filament_used_mm`` and optionally ``file_name``, ``duration_s``,
``estimate_source``) plus two keys for the route: ``feed_mark``, whatever
moves when the printer switches feeds, and ``feed_switches``, whether it can
switch them between two readings.
"""

from __future__ import annotations

from typing import Any, Literal

from .job_usage import note_unreachable
from .providers._usage_books import (
    capture_counter_usage,
    counter_usage_held,
    counter_usage_marked_route,
    counter_usage_route,
    flush_counter_usage,
)
from .providers.base import ProviderSnapshot
from .state import EdgeState

LifecycleCheckpointReason = Literal["disconnect", "shutdown"]

# Books written by Edge before it shared the plugin's: their keys by new name.
_EARLIER_KEYS = {
    "job_id": "job_id",
    "file_name": "file_name",
    "started_at": "started_at",
    "last_state": "status",
    "last_filament_used_mm": "counter_mm",
    "last_print_duration_s": "printed_s",
    "last_emitted_print_duration_s": "emitted_at_s",
    "route": "route",
    "estimate_source": "estimate_source",
    "next_segment_sequence": "segment_sequence",
    "pending_length_mm": "pending_mm",
    "terminal_emitted": "terminal",
    "charged": "charged",
    "sampling_suspended": "suspended",
}


def _counter_books(state: EdgeState) -> dict[str, Any] | None:
    """The tracker of the counter books, or None when the state holds none.

    A provider that counts another way (Bambu, per slot) keeps its own books
    in the same place; those are not touched here.
    """
    tracker = state.usage_tracker
    if not isinstance(tracker, dict):
        return None
    if "last_filament_used_mm" in tracker:
        # The same job, segment numbers and pending stretch, under the new keys.
        tracker = {new: tracker[old] for old, new in _EARLIER_KEYS.items() if old in tracker}
        tracker.setdefault("printed_s", 0.0)
        tracker.setdefault("emitted_at_s", tracker["printed_s"])
        tracker.setdefault("segment_sequence", 1)
        tracker.setdefault("pending_mm", 0.0)
        tracker["duration_s"] = tracker["printed_s"]
        if not tracker.get("suspended"):
            tracker.pop("suspended", None)
        return tracker
    return tracker if "counter_mm" in tracker else None


def _keep(state: EdgeState, books: dict[str, Any]) -> None:
    tracker = books.get("tracker")
    if isinstance(tracker, dict):
        # Read by the runtime, as for the Bambu books: is a job still open.
        tracker["terminal_emitted"] = bool(tracker.get("terminal"))
    state.usage_tracker = tracker


def capture_usage_events(
    state: EdgeState, snapshot: ProviderSnapshot, *, observed_at: str
) -> list[dict[str, Any]]:
    """Advance the books by one observation; return the usage that is certain."""
    books: dict[str, Any] = {"tracker": _counter_books(state)}
    reading = snapshot.usage
    held, issue = counter_usage_held(state.desired_snapshot, False)
    if not isinstance(reading, dict) or held:
        # Nothing to read, no assignments yet, or the site deducts another
        # helper's reports of this printer: this stretch is not charged here.
        events = capture_counter_usage(books, None, None, observed_at, issue)
    else:
        desired = state.desired_snapshot
        route, issue = counter_usage_route(snapshot.slots, desired)
        route, issue = counter_usage_marked_route(
            route, issue, reading.get("feed_mark"), reading.get("feed_switches") is True
        )
        events = capture_counter_usage(
            books, reading, route, observed_at, issue, state.instance_id
        )
    _keep(state, books)
    return events


def capture_pending_usage_event(
    state: EdgeState,
    *,
    observed_at: str,
    reason: LifecycleCheckpointReason,
) -> list[dict[str, Any]]:
    """Hand over what an earlier observation already charged to a spool."""
    if reason == "disconnect":
        note_unreachable(state, observed_at)
    tracker = _counter_books(state)
    if tracker is None:
        return []
    books: dict[str, Any] = {"tracker": tracker}
    events = flush_counter_usage(books, observed_at, reason)
    if reason == "disconnect":
        # As in the plugin, the stretch nobody reads is charged to nobody
        # when the printer answers again, and the job's end says so.
        capture_counter_usage(books, None, None, observed_at, {"reason": "printer_unreachable"})
    _keep(state, books)
    return events
