"""Usage of a printer that counts no filament but keeps the file it prints.

Such a printer (Elegoo's Centauri printers, a Prusa) says which layer or percent
of a job it is on. How much filament that is, the job's own G-code says, and the
printer gives the file out: an Elegoo only once the print is over. So a job is
followed here from reading to reading in a compact log, and counted when it has
ended: the log is played through the plugin's usage books
(``providers/_usage_books.py``) with the figures of the file
(``providers/_job_gcode.py``), exactly as the plugin would have counted the same
readings with its own copy of the G-code.

The log is part of Edge's durable state. A job that ended while Edge was off or
the printer was busy with the next one waits for its file, and is reported with
the times and spools it was printed with. A file that cannot be had ends the job
as not counted, with the reason.

The file is fetched beside the readings, not between them. A large one takes
minutes from a slow printer; an Edge silent for that long would miss the start of
the next job and lose the right to charge this one to another helper.

A log is ``{"id", "job", "run", "file", "started_at", "unit", "total_layers",
"places", "runs", "points", "seen"}``. ``id`` names the job to the site, so a log
played twice is still one job there; ``run`` is the printer's own number of this
print, which tells the same file printed anew; ``places`` are the spools (or the
reasons there was none) the job was fed from; ``runs`` are ``[state, place, points]`` with one point
``[seconds since the start, layer or percent]`` for each change, so a day of
printing takes some tens of kilobytes; a point that later readings repeated has
the last of them as its third number; ``points`` is how many there are.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, wait
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any

from .errors import JobFileError, ProviderUnavailable
from .providers._job_gcode import slicer_estimate_ended_unseen, slicer_estimate_usage
from .providers._usage_books import (
    capture_counter_usage,
    counter_usage_held,
    counter_usage_route,
)
from .providers.base import ProviderSnapshot
from .state import EdgeState

logger = logging.getLogger("filamenthub_edge")

BOOKS_KIND = "job_files"
RUNNING_STATES = frozenset({"preparing", "printing", "paused", "attention"})
ENDED_STATES = frozenset({"finished", "failed"})
# A stretch nothing is known about; its place says why.
GAP = "gap"
# Filament was fed and only its spool is not known: its amount is told, so the
# person can name the spool afterwards.
UNNAMED_FEED = frozenset({"no_spool_assigned", "slot_without_spool", "active_slot_unknown"})
# A log this long has seen a change at nearly every reading for days.
MAX_POINTS = 10_000
MAX_WAITING_JOBS = 16
# One minute, two, four...: about two hours until a file is given up.
MAX_FILE_ATTEMPTS = 8
FIRST_RETRY_SECONDS = 60
FILE_UNAVAILABLE = {"reason": "print_file_unavailable"}


def run_id(document: Any, key: str) -> str | None:
    """The number a printer gives one print, or None where it tells none."""
    value = document.get(key) if isinstance(document, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    return str(value).strip()[:100] or None


def _epoch(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def _books(state: EdgeState) -> dict[str, Any]:
    books = state.usage_tracker
    if isinstance(books, dict) and books.get("kind") == BOOKS_KIND:
        return books
    return {"kind": BOOKS_KIND, "open": None, "ended": []}


def _keep(state: EdgeState, books: dict[str, Any]) -> None:
    # Read by the runtime, as for the other books: is a job still to be counted.
    books["terminal_emitted"] = books["open"] is None and not books["ended"]
    state.usage_tracker = books


def _place(log: dict[str, Any], route: dict[str, Any] | None, issue: dict[str, Any] | None) -> int:
    place = {"route": route, "issue": issue}
    places: list[dict[str, Any]] = log["places"]
    if place not in places:
        places.append(place)
    return places.index(place)


def _note(
    log: dict[str, Any], at: float, state: str, place: int, position: float | None
) -> None:
    """Add one reading to the log, unless it only repeats the one before."""
    runs: list[list[Any]] = log["runs"]
    last = runs[-1] if runs else None
    seconds = max(0, round(at - _epoch(log["started_at"])))
    if last is not None:
        # A clock set back must not reorder the log.
        point = last[2][-1]
        seconds = max(seconds, _last_seen(point))
        if last[:2] == [state, place]:
            if point[1] == position or (position is None and state != GAP):
                # What is printed next begins where the job still stood now.
                point[2:] = [seconds]
                return
            if log["points"] < MAX_POINTS:
                last[2].append([seconds, position])
                log["points"] += 1
                return
    if log["points"] >= MAX_POINTS and state not in ENDED_STATES:
        # Too long to keep: what follows is left uncounted, not guessed.
        state, place, position = GAP, _place(log, None, FILE_UNAVAILABLE), None
        if last is not None and last[:2] == [state, place]:
            return
    runs.append([state, place, [[seconds, position]]])
    log["points"] += 1


def _last_seen(point: list[Any]) -> int:
    return int(point[2] if len(point) > 2 else point[0])


def _last_position(log: dict[str, Any]) -> float:
    return max(
        (point[1] for run in log["runs"] for point in run[2] if point[1] is not None), default=0
    )


def _open(job: str, observed_at: str) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "job": job,
        "run": None,
        "file": None,
        "started_at": observed_at,
        "unit": None,
        "total_layers": None,
        "places": [],
        "runs": [],
        "points": 0,
        "seen": None,
    }


def _ended_unseen(log: dict[str, Any], ended_state: str | None, now: float) -> str:
    """How a job that is gone ended, by the plugin's rule: the last layer or percent
    seen stands for the filament used by then, the job's whole for its total."""
    whole = log["total_layers"] if log["unit"] == "current_layer" else 100
    books = {
        "seen": log["seen"],
        "tracker": {
            "file_name": log["job"],
            "status": "printing",
            "counter_mm": _last_position(log),
        },
        "estimate": {"job": log["job"], "total_mm": whole},
    }
    ended = slicer_estimate_ended_unseen(books, {"state": "idle"}, ended_state, now)
    return str(ended["state"])


def note_unreachable(state: EdgeState, observed_at: str) -> None:
    """The printer did not answer: what it prints meanwhile is charged to nobody."""
    books = state.usage_tracker
    if isinstance(books, dict) and books.get("kind") == BOOKS_KIND and books["open"]:
        log = books["open"]
        place = _place(log, None, {"reason": "printer_unreachable"})
        _note(log, _epoch(observed_at), GAP, place, None)


class FileReading:
    """The figures of one job's file, fetched in a thread of its own."""

    def __init__(self, log_id: str, read: Callable[[], dict[str, Any]]) -> None:
        self.log_id = log_id
        self._figures: Future[dict[str, Any]] = Future()
        threading.Thread(target=self._run, args=(read,), name="job-file", daemon=True).start()

    def _run(self, read: Callable[[], dict[str, Any]]) -> None:
        try:
            self._figures.set_result(read())
        except BaseException as exc:  # noqa: BLE001 - raised again where it is taken
            self._figures.set_exception(exc)

    def done(self, timeout: float = 0) -> bool:
        return bool(wait([self._figures], timeout).done)

    def figures(self) -> dict[str, Any]:
        return self._figures.result()


class JobFileUsage:
    """Follows the jobs of one printer and counts each by the file it kept.

    ``read_lengths(file)`` fetches the job's file from the printer and returns
    its figures (``gcode_length_profile``), or raises :class:`JobFileError`. It
    runs beside the readings of the printer, in another thread (``reading``).
    """

    def __init__(self, read_lengths: Callable[[Any], dict[str, Any]]) -> None:
        self._read_lengths = read_lengths
        self._snapshot: ProviderSnapshot | None = None
        self._file: Any = None
        self._run: str | None = None
        self._ended_state: str | None = None
        self.reading: FileReading | None = None

    def observed(
        self,
        snapshot: ProviderSnapshot,
        *,
        file: Any,
        run: str | None = None,
        ended_state: str | None = None,
    ) -> None:
        """Take in one reading: ``file`` is how the printer names the job's file, ``run``
        its number of this print (:func:`run_id`), and ``ended_state`` how an idle
        printer says its last job ended, where it does."""
        self._snapshot, self._file, self._run = snapshot, file, run
        self._ended_state = ended_state

    def capture(self, state: EdgeState, *, observed_at: str) -> list[dict[str, Any]]:
        """Advance the log by the last reading; return the usage of a job that is over."""
        snapshot, self._snapshot = self._snapshot, None
        if snapshot is None:
            return []
        books = _books(state)
        self._follow(books, snapshot, state.desired_snapshot, observed_at)
        events = self._settle(
            books, snapshot.printer.get("state") not in RUNNING_STATES, observed_at, state
        )
        _keep(state, books)
        return events

    def _follow(
        self,
        books: dict[str, Any],
        snapshot: ProviderSnapshot,
        desired: dict[str, Any] | None,
        observed_at: str,
    ) -> None:
        printer = snapshot.printer
        now = _epoch(observed_at)
        state = printer.get("state")
        log = books["open"]
        # A reading without a name is of the job that is followed.
        job = printer.get("job_name") or (log["job"] if log is not None else None)
        held, issue = counter_usage_held(desired, False)
        route: dict[str, Any] | None = None
        if not held:
            route, issue = counter_usage_route(snapshot.slots, desired)
        if log is not None and (
            state == "idle"
            or (
                state in RUNNING_STATES | ENDED_STATES
                and (job != log["job"] or (self._run and log["run"] and self._run != log["run"]))
            )
        ):
            # The end of the job in the log was not seen.
            ended = _ended_unseen(log, self._ended_state if state == "idle" else None, now)
            _note(log, now, ended, _place(log, route, issue), None)
            self._close(books)
            log = None
        if state in RUNNING_STATES and job and log is None and not held:
            log = books["open"] = _open(job, observed_at)
        if log is None:
            return
        if held and state not in ENDED_STATES:
            _note(log, now, GAP, _place(log, None, issue), None)
            return
        if state not in RUNNING_STATES | ENDED_STATES:
            # The printer does not say what it is doing: the job goes on.
            _note(log, now, "unknown", _place(log, route, issue), None)
            return
        if printer.get("current_layer") is not None and _last_position(log) == 0:
            log["unit"] = "current_layer"
        elif log["unit"] is None and printer.get("progress_percent") is not None:
            log["unit"] = "progress_percent"
        position = printer.get(log["unit"]) if log["unit"] else None
        log["total_layers"] = printer.get("total_layers") or log["total_layers"]
        log["file"] = self._file or log["file"]
        log["run"] = self._run or log["run"]
        _note(log, now, str(state), _place(log, route, issue), position)
        if state in ENDED_STATES:
            self._close(books)
        else:
            log["seen"] = {"at": now, "remaining_s": printer.get("remaining_seconds")}

    @staticmethod
    def _close(books: dict[str, Any]) -> None:
        log = books["open"]
        books["open"] = None
        log.update(attempts=0, retry_at=0.0)
        books["ended"].append(log)

    def _settle(
        self, books: dict[str, Any], printer_free: bool, observed_at: str, state: EdgeState
    ) -> list[dict[str, Any]]:
        """Count the oldest job that is over, once its file has been read."""
        if not books["ended"]:
            return []
        log = books["ended"][0]
        lengths = None
        needed = _needs_file(log)
        if needed and log["file"] and len(books["ended"]) <= MAX_WAITING_JOBS:
            now = _epoch(observed_at)
            reading = self.reading
            if reading is None or reading.log_id != log["id"]:
                # A retry further away than any wait there is was set by a wrong clock.
                waits = 0 < log["retry_at"] - now <= FIRST_RETRY_SECONDS * 2**MAX_FILE_ATTEMPTS
                if not printer_free or waits:
                    return []
                if log["attempts"] < MAX_FILE_ATTEMPTS:
                    # Counted before it is made: a file Edge does not survive is
                    # not tried for ever.
                    _next_attempt(log, now)
                    self.reading = FileReading(
                        log["id"], partial(self._read_lengths, log["file"])
                    )
                    return []
            elif not reading.done():
                return []
            else:
                self.reading = None
                try:
                    lengths = reading.figures()
                    _check_layers(log, lengths)
                except (JobFileError, ProviderUnavailable) as exc:
                    if not getattr(exc, "final", False) and log["attempts"] < MAX_FILE_ATTEMPTS:
                        log["retry_at"] = now + _retry_seconds(log)
                        return []
                    logger.warning("A finished print is not counted: %s", exc)
                    lengths = None
        books["ended"].pop(0)
        return _replay(log, lengths, needed, state.instance_id)


def _retry_seconds(log: dict[str, Any]) -> int:
    return int(FIRST_RETRY_SECONDS * 2 ** (log["attempts"] - 1))


def _next_attempt(log: dict[str, Any], now: float) -> None:
    log["attempts"] += 1
    log["retry_at"] = now + _retry_seconds(log)


def _needs_file(log: dict[str, Any]) -> bool:
    """Whether the file can tell how much some spool, or a slot without one, fed."""
    finished = log["runs"][-1][0] == "finished"
    return (finished or _last_position(log) > 0) and any(
        place["route"] is not None or (place["issue"] or {}).get("reason") in UNNAMED_FEED
        for place in (log["places"][run[1]] for run in log["runs"])
    )


def _check_layers(log: dict[str, Any], lengths: dict[str, Any]) -> None:
    """Another file may have taken the job's name since; its layers tell.

    A profile that marks each layer twice has two entries for each; they are
    spread over the printer's layers when the job is counted.
    """
    total, count = log["total_layers"], len(lengths["lengths"])
    if log["unit"] == "current_layer" and total and all(
        abs(count - marks * total) > marks for marks in (1, 2)
    ):
        raise JobFileError("the file on the printer is not the one it printed", final=True)


def _readings(points: list[list[Any]]) -> Iterator[tuple[int, Any]]:
    """When each point was first read, and when it was read last."""
    for point in points:
        yield point[0], point[1]
        if len(point) > 2:
            yield point[2], point[1]


def _replay(
    log: dict[str, Any], lengths: dict[str, Any] | None, needed: bool, job_prefix: str
) -> list[dict[str, Any]]:
    """The usage events of one job, as if each reading had been counted when it was made."""
    started = datetime.fromisoformat(log["started_at"]).astimezone(timezone.utc)
    books: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    furthest = 0
    for state, index, points in log["runs"]:
        place = log["places"][index]
        for seconds, position in _readings(points):
            observed_at = (started + timedelta(seconds=seconds)).isoformat()
            if state == GAP:
                events += capture_counter_usage(books, None, None, observed_at, place["issue"])
                continue
            printer = {
                "state": state,
                "job_name": log["job"],
                "total_layers": log["total_layers"],
            }
            if position is not None and log["unit"]:
                # The printer numbers its prints, so this is one: it does not go back.
                furthest = max(furthest, position) if log["run"] else position
                printer[log["unit"]] = furthest
            usage, mark = slicer_estimate_usage(printer, lengths, books.get("tracker"))
            route, issue = place["route"], place["issue"]
            if route is not None and lengths is not None:
                route = {**route, "feed_mark": mark}
            elif route is not None and needed:
                route, issue = None, FILE_UNAVAILABLE
            events += capture_counter_usage(books, usage, route, observed_at, issue, job_prefix)
    # Named after the log: Edge may have to play it again after a failed save.
    jobs: dict[str, str] = {}
    for event in events:
        name = f"{log['id']}/{len(jobs)}"
        event["job_id"] = jobs.setdefault(
            event["job_id"], f"{job_prefix}:{uuid.uuid5(uuid.NAMESPACE_URL, name).hex}"
        )
    return events
