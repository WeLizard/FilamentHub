# Copy of orca-plugin/filamenthub_usage_books.py. Do not edit: change that file and run
# edge-agent/scripts/mirror_plugin_modules.py.
# ruff: noqa
# mypy: ignore-errors
"""Usage books for a printer that reports one running filament counter.

A Flashforge printer gives the slicer's estimate scaled by progress; Klipper
gives the length its extruder has moved. Either way the plugin sees one number
that grows during a job and has to decide which spool each stretch of it is
charged to. This file keeps those books; it does not know which printer the
number came from.

A reading is a dictionary: ``state`` (``standby``, ``printing``, ``paused``,
``complete``, ``cancelled`` or ``error``; ``unclear`` for a printer that counts on
but does not say what it is doing), ``filament_used_mm``, and optionally
``file_name``, ``duration_s`` (time spent printing), ``clock_s`` (any clock
that runs while the job does, for a printer that reports no duration),
``layer`` (the layer the job is on), ``estimate_source`` (set when nothing
measured the figure), ``total_mm`` (what all of the job will use, for such a
figure) and ``uncounted`` (why a printer that reports the job does
not say how much it has used; such a reading leaves the counter where the last
one that told it put it).

A job that ends having charged nothing always says why, so the site never
shows a print that used no filament when it simply was not counted.

Two helpers may keep books on the same printer. Every amount therefore says
which stretch of the job it is and when that was printed, so the site charges
each stretch once, whoever reports it first.

FH Edge runs a copy of this file (edge-agent ``providers/_usage_books.py``,
made by ``edge-agent/scripts/mirror_plugin_modules.py``), so a job costs the
same whichever of the two watched it.

This file holds definitions only: no I/O, no module state and no reference
to the plugin. ``build_package.py`` merges it into the single installable
plugin file, where every name below becomes a plugin global.
"""

import uuid

# Refusals that judge what is already written down. Asking again cannot change
# them, and every later report would wait behind the refused one for ever.
FINAL_USAGE_REFUSALS = frozenset({
    "ERR_ACCESS_DENIED",
    "ERR_MATERIAL_ASSIGNMENT_CONFLICT",
    "ERR_MATERIAL_SLOT_NOT_FOUND",
    "invalid",
})


def refused_usage_event(answer, events):
    """The one event of a batch FilamentHub will never take: ``(index, reason)``.

    None when the answer does not name an event, or when a later try may pass.
    """
    detail = answer.get("detail") if isinstance(answer, dict) else None
    if isinstance(detail, dict) and detail.get("code") in FINAL_USAGE_REFUSALS:
        params = detail.get("params")
        event_id = params.get("event_id") if isinstance(params, dict) else None
        for index, event in enumerate(events):
            if event_id and event.get("event_id") == event_id:
                return index, detail["code"]
    for problem in detail if isinstance(detail, list) else ():
        place = problem.get("loc") if isinstance(problem, dict) else None
        if (
            isinstance(place, list)
            and len(place) > 2
            and place[:2] == ["body", "events"]
            and type(place[2]) is int
            and 0 <= place[2] < len(events)
        ):
            return place[2], "invalid"
    return None


_COUNTER_USAGE_OUTCOMES = {
    "complete": "completed",
    "cancelled": "cancelled",
    "error": "failed",
}
# A long print is charged in parts, so a lost end does not lose all of it.
COUNTER_USAGE_CHECKPOINT_S = 300.0
_COUNTER_USAGE_EPSILON_MM = 0.001
# The most filament a printer pulls back in the middle of a job to change it.
_COUNTER_USAGE_PULLED_BACK_MM = 2000.0
# How many slots and reasons the end of a job can tell uncharged filament for.
_COUNTER_USAGE_UNCLAIMED_LIMIT = 16
# The slot is known to have fed and only its spool is not.
_COUNTER_USAGE_NO_SPOOL = ("no_spool_assigned", "slot_without_spool")


def slot_route_proof(slot):
    """What the site gave this helper to report the slot's usage with, or None.

    A helper on standby gets it under another name: the site deducts someone
    else's reports and uses these for what that one leaves out.
    """
    return slot.get("usage_route_proof") or slot.get("standby_route_proof") or None


def counter_usage_route(slots, desired):
    """The spool the site put in the one slot that is feeding, and why not.

    Returns ``(route, issue)``; exactly one of them is None.
    """
    assignments = {}
    for slot in (desired.get("slots") if isinstance(desired, dict) else None) or []:
        if not isinstance(slot, dict):
            continue
        index = slot.get("index")
        spool = slot.get("spool")
        spool_id = spool.get("id") if isinstance(spool, dict) else None
        if type(index) is int and type(spool_id) is int and spool_id > 0:
            route = {"slot_index": index, "spool_id": spool_id}
            proof = slot_route_proof(slot)
            if proof is not None:
                route["usage_route_proof"] = proof
            if slot.get("assignment_revision") is not None:
                route["assignment_revision"] = slot["assignment_revision"]
            assignments[index] = route
    feeding = [
        slot["provider_index"] for slot in slots or [] if slot.get("active_feed") is True
    ]
    if len(feeding) == 1:
        if feeding[0] in assignments:
            return assignments[feeding[0]], None
        return None, {"reason": "slot_without_spool", "slot_index": feeding[0]}
    if not assignments:
        return None, {"reason": "no_spool_assigned"}
    # A printer whose feed could not be read still has one unambiguous spool
    # when the site knows of exactly one.
    if not slots and len(assignments) == 1:
        return next(iter(assignments.values())), None
    return None, {"reason": "active_slot_unknown"}


def counter_usage_counted_elsewhere(desired):
    """Whether the site deducts this printer's usage from someone else's reports.

    The site hands a slot's route proof to the helpers whose reports it can use.
    Spools in slots and no proof on any of them mean that it has no use for
    these: Moonraker itself deducts the print, or the site is an older one and
    listens to another helper. Counting here would deduct the print twice.
    """
    slots = [
        slot for slot in (desired.get("slots") if isinstance(desired, dict) else None) or []
        if isinstance(slot, dict)
        and isinstance(slot.get("spool"), dict)
        and type(slot["spool"].get("id")) is int
    ]
    return bool(slots) and not any(slot_route_proof(slot) for slot in slots)


def usage_on_standby(desired):
    """Whether the site deducts another helper's reports and keeps these in reserve."""
    return any(
        isinstance(slot, dict) and bool(slot.get("standby_route_proof"))
        for slot in (desired.get("slots") if isinstance(desired, dict) else None) or []
    )


def counter_usage_held(desired, queue_full):
    """Whether a reading cannot be charged by this helper, and why: ``(held, issue)``.

    A printer that another helper deducts loses nothing here, so it has no
    issue; missing assignments and a full queue lose the stretch, and say so
    at the job's end.
    """
    if desired is None:
        return True, {"reason": "assignments_unavailable"}
    if queue_full:
        return True, {"reason": "usage_queue_full"}
    if counter_usage_counted_elsewhere(desired):
        return True, None
    return False, None


def counter_usage_marked_route(route, issue, mark, can_switch):
    """Tie ``route`` to the printer's feed mark; return ``(route, issue)``.

    ``mark`` is whatever moves when the feed is switched, such as a count of
    tool changes, and ``can_switch`` says the printer can switch feeds between
    two readings. Such a printer without a mark cannot tell a gate that fed all
    along from one it left and came back to, so nothing is charged.
    """
    if route is None:
        return route, issue
    if mark is None and can_switch:
        return None, {"reason": "active_slot_unknown"}
    return dict(route, feed_mark=mark), issue


def _counter_usage_feed(route):
    """What must stay the same for a stretch to belong to one spool.

    ``feed_mark`` is whatever the printer offers that moves when the feed was
    switched, such as a count of tool changes: a switch away and back between
    two readings leaves the slot the same and the mark different. A new route
    proof or assignment revision starts a new stretch too: what was printed
    before it is reported under the proof it was printed with.
    """
    if route is None:
        return None
    return (
        route["slot_index"],
        route["spool_id"],
        route.get("feed_mark"),
        route.get("usage_route_proof"),
        route.get("assignment_revision"),
    )


def _counter_usage_spool(route):
    return None if route is None else (route["slot_index"], route["spool_id"])


def _counter_usage_unclaimed(tracker, issue, length_mm):
    """Remember filament the printer counted and no spool was charged for.

    The job's end tells how much it was, so the person can name the spool
    afterwards instead of the filament being lost.
    """
    if issue is None or length_mm <= _COUNTER_USAGE_EPSILON_MM:
        return
    entries = tracker.setdefault("unclaimed", [])
    for entry in entries:
        if _counter_usage_same_issue(entry, issue):
            entry["used_length_mm"] += length_mm
            return
    if len(entries) < _COUNTER_USAGE_UNCLAIMED_LIMIT:
        entries.append(dict(issue, used_length_mm=length_mm))


def _counter_usage_same_issue(one, other):
    return all(one.get(key) == other.get(key) for key in ("reason", "slot_index"))


def _counter_usage_place(tracker, length_mm):
    """Which stretch of the job the pending length is, and when it was printed.

    Books begun before this was kept know it from their next stretch on.
    """
    begin, since = tracker.get("pending_from_mm"), tracker.get("pending_since")
    if begin is None or since is None:
        return {}
    axis, whole = "print_mm", 1.0
    if tracker.get("estimate_source") and tracker.get("total_mm"):
        # Two helpers may have read different totals for the same file; how far
        # the job is they agree on.
        axis, whole = "print_share", tracker["total_mm"]
    return {
        "usage_started_at": since,
        "usage_ended_at": tracker["pending_until"],
        "position_axis": axis,
        "position_from": begin / whole,
        "position_to": (begin + length_mm) / whole,
    }


def _counter_usage_event(tracker, event_type, observed_at, route, length_mm, reason, outcome):
    sequence = tracker["segment_sequence"]
    tracker["segment_sequence"] = sequence + 1
    items = []
    if route is not None and length_mm > _COUNTER_USAGE_EPSILON_MM:
        proof = route.get("usage_route_proof")
        item = {
            "slot_index": route["slot_index"],
            "spool_id": route["spool_id"],
            "used_length_mm": length_mm,
            "evidence": "route_proof" if proof is not None else "current_assignment",
        }
        if proof is not None:
            item["usage_route_proof"] = proof
        if tracker.get("estimate_source"):
            # The printer computed this figure; nothing measured it.
            item["consumption_kind"] = "estimated"
            item["estimate_source"] = tracker["estimate_source"]
        item.update(_counter_usage_place(tracker, length_mm))
        items.append(item)
        tracker["charged"] = True
    event = {
        "contract_version": 2,
        "job_id": tracker["job_id"],
        "segment_sequence": sequence,
        "event_type": event_type,
        "reasons": [reason],
        "observed_at": observed_at,
        "started_at": tracker["started_at"],
        "items": items,
    }
    if tracker.get("file_name"):
        event["file_name"] = tracker["file_name"]
    if outcome is not None:
        event["outcome"] = outcome
    if tracker.get("duration_s") is not None:
        event["duration_s"] = tracker["duration_s"]
    return event


def flush_counter_usage(state, observed_at, reason):
    """Hand over what is already charged to a spool; nothing new is inferred."""
    tracker = state.get("tracker")
    if (
        not isinstance(tracker, dict)
        or tracker.get("terminal")
        or tracker.get("status") not in ("printing", "paused")
        or not isinstance(tracker.get("route"), dict)
        or tracker["pending_mm"] <= _COUNTER_USAGE_EPSILON_MM
    ):
        return []
    event = _counter_usage_event(
        tracker, "checkpoint", observed_at, tracker["route"], tracker["pending_mm"], reason, None
    )
    tracker["pending_mm"] = 0.0
    tracker["emitted_at_s"] = tracker["printed_s"]
    return [event]


def _counter_usage_goes_on(value, before):
    return (
        type(value) in (int, float) and type(before) in (int, float) and value >= before > 0
    )


def _counter_usage_fell(tracker, usage):
    """What a counter lower than before says of the job in the books.

    None: it is another job. The same file printed anew starts at its first
    layer and its first second, so a job whose layer or time goes on is the
    same one.

    ``"held"``: the counter stepped back, and nothing is charged until it is
    past the place it had reached. Filament pulled back is taken off a
    counter, a printer's estimate of its own progress wavers, and a printer may
    clear its counter together with the job it reports as over.

    ``"restarted"``: a printer that resumed the job counts from zero again.
    """
    if (
        tracker.get("terminal")
        or not tracker.get("file_name")
        or tracker["file_name"] != usage.get("file_name")
        or usage["filament_used_mm"] + _COUNTER_USAGE_EPSILON_MM >= tracker["counter_mm"]
    ):
        return None
    if usage["state"] in _COUNTER_USAGE_OUTCOMES:
        return "held"
    if not (
        _counter_usage_goes_on(usage.get("layer"), tracker.get("layer"))
        or _counter_usage_goes_on(usage.get("duration_s"), tracker.get("duration_s"))
    ):
        return None
    if usage.get("estimate_source"):
        return "held"
    fell = tracker["counter_mm"] - usage["filament_used_mm"]
    return "held" if (
        fell <= _COUNTER_USAGE_PULLED_BACK_MM and fell < tracker["counter_mm"] / 2
    ) else "restarted"


def capture_counter_usage(state, usage, route, observed_at, issue=None, job_prefix="job"):
    """Advance the books in ``state`` by one reading; return the usage that is certain.

    ``issue`` says why ``route`` is missing; a job that ends reports it with the
    length that went uncharged, instead of looking like a print that used less.
    ``job_prefix`` names the kind of printer in the identifier of a new job.

    A stretch of the job is charged only when the same spool was feeding at both
    ends of it and the feed was not switched in between (``feed_mark`` of the
    route); a printer that names no slot once the job is over keeps the last
    one. The stretch in which the feed changed, and any stretch without a
    reading, is charged to nobody. The books start at the first
    reading, so the part of a job printed before that is not charged either.
    A job that is gone at the next reading, its end unseen, still hands over
    what was counted for it. A counter that steps back inside the job stays
    where it was until it is past that place, and one that starts again costs
    the stretch in which it did, never what was counted before. A reading that
    tells no length (``uncounted``) leaves the counter where it was, so the next
    one that tells it charges the stretch when the same spool fed throughout. An
    ``unclear`` reading only tells that another spool feeds; the job goes on.
    """
    tracker = state.get("tracker")
    if isinstance(usage, dict) and usage["state"] == "unclear":
        if (
            not isinstance(tracker, dict)
            or tracker.get("terminal")
            or tracker.get("file_name") != usage.get("file_name")
            or _counter_usage_spool(route) == _counter_usage_spool(tracker.get("route"))
        ):
            return []
        usage = dict(usage, state=tracker["status"])
    if not isinstance(usage, dict):
        if isinstance(tracker, dict):
            tracker["suspended"] = True
            if issue is not None and not tracker.get("terminal"):
                # Why this stretch goes uncharged, should the printer count any.
                tracker.setdefault("held", issue)
        return []
    uncounted = usage.get("uncounted")
    restarted = []
    status = usage["state"]
    counter = usage["filament_used_mm"]
    if uncounted:
        # Nothing is known to have grown since the last reading that told it.
        live = isinstance(tracker, dict) and not tracker.get("terminal")
        counter = tracker["counter_mm"] if live else 0.0
    elif isinstance(tracker, dict):
        fell = _counter_usage_fell(tracker, usage)
        if fell == "held":
            counter = tracker["counter_mm"]
        elif fell == "restarted":
            # What was counted before is another stretch than what comes now.
            restarted = flush_counter_usage(state, observed_at, "disconnect")
            tracker["counter_mm"] = counter
            tracker["read_at"] = observed_at
    # Parts of a long job are told apart by the time printed; a printer that
    # reports none is given the reader's clock instead.
    printed_s = usage.get("duration_s") or usage.get("clock_s") or 0.0
    same_job = (
        isinstance(tracker, dict)
        and not (
            tracker.get("file_name")
            and usage.get("file_name")
            and tracker["file_name"] != usage["file_name"]
        )
        and counter + _COUNTER_USAGE_EPSILON_MM >= tracker["counter_mm"]
    )
    if isinstance(tracker, dict) and usage.get("estimate_source"):
        # Books written before the source was recorded take it from the reading.
        tracker["estimate_source"] = usage["estimate_source"]
        tracker["total_mm"] = usage.get("total_mm") or tracker.get("total_mm")
    if isinstance(tracker, dict) and tracker.get("suspended"):
        events = restarted + flush_counter_usage(state, observed_at, "disconnect")
        held = tracker.pop("held", None)
        if same_job:
            if uncounted:
                # Where the counter stands now is unknown: the next reading
                # that tells it starts the books afresh.
                tracker["rebase"] = True
                tracker.setdefault("missed", held or {"reason": uncounted})
            else:
                # The printer counted filament nobody charged: the job's end says why.
                _counter_usage_unclaimed(tracker, held, counter - tracker["counter_mm"])
            tracker.pop("suspended")
            tracker["counter_mm"] = counter
            tracker["read_at"] = observed_at
            tracker["printed_s"] = tracker["emitted_at_s"] = printed_s
            tracker["duration_s"] = usage.get("duration_s")
            tracker["layer"] = usage.get("layer")
            tracker["route"] = route
            tracker["issue"] = issue
        else:
            state["tracker"] = None
        return events + capture_counter_usage(
            state, usage, route, observed_at, issue, job_prefix
        )
    if status == "standby":
        events = flush_counter_usage(state, observed_at, "disconnect")
        state["tracker"] = None
        return events
    outcome = _COUNTER_USAGE_OUTCOMES.get(status)
    if not isinstance(tracker, dict) or tracker.get("terminal") or not same_job:
        events = flush_counter_usage(state, observed_at, "disconnect")
        state["tracker"] = {
            "job_id": job_prefix + ":" + uuid.uuid4().hex,
            "file_name": usage.get("file_name"),
            "started_at": observed_at,
            "status": status,
            "counter_mm": counter,
            "read_at": observed_at,
            "printed_s": printed_s,
            "emitted_at_s": printed_s,
            "duration_s": usage.get("duration_s"),
            "layer": usage.get("layer"),
            "route": route,
            "issue": issue,
            "estimate_source": usage.get("estimate_source"),
            "total_mm": usage.get("total_mm"),
            "segment_sequence": 1,
            "pending_mm": 0.0,
            # A job first seen finished has nothing left to charge.
            "terminal": outcome is not None,
        }
        if uncounted:
            # The counter of a job first seen without its length is unknown.
            state["tracker"]["rebase"] = True
        return events

    previous = tracker.get("route")
    if outcome is not None and issue is not None and issue["reason"] == "active_slot_unknown":
        # A printer that is done feeds from nowhere: its last stretch came from
        # the slot that fed until then.
        route, issue = previous, tracker.get("issue")
    pending = tracker["pending_mm"]
    changed = _counter_usage_feed(previous) != _counter_usage_feed(route)
    tracker["duration_s"] = usage.get("duration_s")
    grown = max(counter - tracker["counter_mm"], 0.0)
    if tracker.get("rebase") and not uncounted:
        # The first length told after an unknown stretch only sets the books.
        tracker.pop("rebase")
        grown = 0.0
    events = restarted
    if changed:
        if previous is not None and pending > _COUNTER_USAGE_EPSILON_MM:
            reason = "spool_change"
            if route is None:
                reason = "filament_change"
            elif previous.get("slot_index") != route.get("slot_index"):
                reason = "tool_change"
            events.append(_counter_usage_event(
                tracker, "checkpoint", observed_at, previous, pending, reason, None
            ))
        pending = 0.0
        tracker["emitted_at_s"] = printed_s
        for missing in (issue if route is None else None,
                        tracker.get("issue") if previous is None else None):
            # A spool chosen or taken away in the middle of the job: the
            # stretch around it came from the same slot and is told as well.
            if missing is not None and missing["reason"] in _COUNTER_USAGE_NO_SPOOL:
                _counter_usage_unclaimed(tracker, missing, grown)
        if uncounted and not tracker.get("rebase"):
            # The feed changed where the counter is unknown: what the next
            # reading tells cannot be split at the change.
            tracker["rebase"] = True
            tracker.setdefault("missed", {"reason": uncounted})
    elif route is not None:
        if grown > 0:
            if pending <= _COUNTER_USAGE_EPSILON_MM:
                tracker["pending_from_mm"] = tracker["counter_mm"]
                tracker["pending_since"] = tracker.get("read_at")
            tracker["pending_until"] = observed_at
        pending += grown
    else:
        # Filament the printer counted with no spool to charge it to.
        _counter_usage_unclaimed(tracker, issue, grown)

    def checkpoint(reason):
        nonlocal pending
        events.append(_counter_usage_event(
            tracker, "checkpoint", observed_at, route, pending, reason, None
        ))
        pending = 0.0
        tracker["emitted_at_s"] = printed_s

    if outcome is not None:
        events.append(_counter_usage_event(
            tracker,
            "terminal",
            observed_at,
            None if changed else route,
            0.0 if changed else pending,
            "terminal",
            outcome,
        ))
        skipped = [
            dict(entry, used_length_mm=round(entry["used_length_mm"], 3))
            for entry in tracker.get("unclaimed") or []
        ]
        for lost in (
            None if tracker.get("charged") else issue,
            # The end told no length, or a stretch before it did not.
            {"reason": uncounted} if uncounted else None,
            tracker.get("missed"),
        ):
            if lost is not None and not any(
                _counter_usage_same_issue(entry, lost) for entry in skipped
            ):
                skipped.append(lost)
        if not skipped and not tracker.get("charged"):
            skipped.append({"reason": "nothing_counted"})
        if skipped:
            events[-1]["skipped"] = skipped
        pending = 0.0
        tracker["terminal"] = True
    elif pending > _COUNTER_USAGE_EPSILON_MM:
        if status == "paused" and tracker.get("status") != "paused":
            checkpoint("paused")
        elif printed_s - tracker["emitted_at_s"] >= COUNTER_USAGE_CHECKPOINT_S:
            checkpoint("periodic")
    tracker["status"] = status
    tracker["counter_mm"] = counter
    if not uncounted:
        # A stretch begins at the last reading that told where the counter was.
        tracker["read_at"] = observed_at
    tracker["layer"] = usage.get("layer")
    tracker["printed_s"] = printed_s
    tracker["route"] = route
    tracker["issue"] = issue
    tracker["pending_mm"] = pending
    return events
