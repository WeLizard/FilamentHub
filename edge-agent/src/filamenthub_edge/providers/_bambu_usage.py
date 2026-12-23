# Copy of orca-plugin/filamenthub_plugin.py. Do not edit: change that file and run
# edge-agent/scripts/mirror_plugin_modules.py.
# ruff: noqa
# mypy: ignore-errors
"""Counting a Bambu job's filament, as the OrcaSlicer plugin does it.

Definitions taken from the plugin's main file; nothing here opens a
connection or touches a file on disk.
"""

import datetime
import hashlib
import io
import json
import math
import posixpath
import re
import uuid
import zipfile
from xml.etree import ElementTree

from ._bambu_report import BAMBU_WIDE_UNIT_BASE, _bambu_bits, _bambu_int, parse_bambu_feed
from ._job_gcode import (
    _MAX_GCODE,
    _finite_positive,
    _layer_weights_from_gcode,
    _layer_weights_from_gcode_stream,
    _weights_from_gcode,
    _weights_from_gcode_stream,
)
from ._usage_books import slot_route_proof


def _bambu_number(report, name):
    value = report.get(name)
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


_MAX_INPUT = 64 * 1024 * 1024


_MAX_METADATA = 1024 * 1024


_MAX_RATIO = 1_000


def _safe_zip_info(info: zipfile.ZipInfo, limit: int) -> bool:
    uncompressed = int(info.file_size)
    compressed = int(info.compress_size)
    if uncompressed < 0 or uncompressed > limit:
        return False
    if uncompressed and (compressed <= 0 or uncompressed > compressed * _MAX_RATIO):
        return False
    return True


def _normal_name(name: str) -> str:
    candidate = name.replace("\\", "/")
    if candidate.startswith("/") or any(part == ".." for part in candidate.split("/")):
        return ""
    normalized = posixpath.normpath(candidate)
    return "" if normalized in {"", "."} or normalized.startswith("../") else normalized


def _plate_number(path: str) -> int | None:
    match = re.fullmatch(r"metadata/plate_(\d+)\.gcode", _normal_name(path), re.IGNORECASE)
    return int(match.group(1)) if match else None


def _weights_from_slice_info(payload: bytes, plate_index: int) -> dict[int, float] | None:
    upper = payload.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return None
    for plate in root.findall(".//plate"):
        metadata = {
            item.get("key"): item.get("value")
            for item in plate.findall("metadata")
            if item.get("key")
        }
        try:
            current = int(metadata.get("index", ""))
        except (TypeError, ValueError):
            continue
        if current != plate_index:
            continue
        weights: dict[int, float] = {}
        for item in plate.findall("filament"):
            try:
                logical = int(item.get("id", "")) - 1
            except (TypeError, ValueError):
                continue
            if logical < 0:
                continue
            value = _finite_positive(item.get("used_g", ""))
            if value is not None:
                weights[logical] = value
        return weights or None
    return None


def parse_bambu_consumption_file(data: bytes, plate_path: str | None = None) -> dict | None:
    """Extract positive per-logical-filament slicer weights from G-code/3MF.

    A multi-plate 3MF requires ``plate_path``; no implicit plate 1 selection is
    made.  The function never treats printer telemetry as consumption evidence.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    payload = bytes(data)
    if not payload.startswith(b"PK\x03\x04"):
        if len(payload) > _MAX_GCODE:
            return None
        weights = _weights_from_gcode(payload)
        if not weights:
            return None
        result = {"source": "slicer_gcode", "weights": weights}
        layer_weights = _layer_weights_from_gcode(payload, weights)
        if layer_weights:
            result["layer_weights"] = layer_weights
        return result
    if len(payload) > _MAX_INPUT:
        return None

    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > 4096:
                return None
            names = [_normal_name(item.filename) for item in infos]
            if len(names) != len(set(names)) or "" in names:
                return None
            plates = [item for item in infos if _plate_number(item.filename) is not None]
            if not plates:
                return None
            requested = _normal_name(plate_path) if plate_path else None
            if requested is None and len(plates) != 1:
                return None
            selected = next(
                (item for item in plates if _normal_name(item.filename) == requested),
                plates[0] if requested is None else None,
            )
            if selected is None:
                return None
            metadata = next(
                (item for item in infos if _normal_name(item.filename).lower() == "metadata/slice_info.config"),
                None,
            )
            if metadata is not None and not _safe_zip_info(metadata, _MAX_METADATA):
                return None
            plate_index = _plate_number(selected.filename)
            if plate_index is None:
                return None
            metadata_bytes = archive.read(metadata) if metadata is not None else b""
            if b"<!DOCTYPE" in metadata_bytes.upper() or b"<!ENTITY" in metadata_bytes.upper():
                return None
            safe_gcode = _safe_zip_info(selected, _MAX_GCODE)
            weights = _weights_from_slice_info(metadata_bytes, plate_index)
            if weights is None:
                if not safe_gcode:
                    return None
                with archive.open(selected) as gcode_stream:
                    weights = _weights_from_gcode_stream(gcode_stream)
            if not weights:
                return None
            result = {
                "source": "slicer_3mf",
                "weights": weights,
                "plate_index": plate_index,
                "plate_path": _normal_name(selected.filename),
            }
            if safe_gcode:
                with archive.open(selected) as gcode_stream:
                    layer_weights = _layer_weights_from_gcode_stream(gcode_stream, weights)
                if layer_weights:
                    result["layer_weights"] = layer_weights
            return result
    except (OSError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile):
        return None


def _bambu_job_key(report):
    identifiers = [str(report.get(key) or "") for key in ("task_id", "subtask_id", "project_id")]
    keys = ("gcode_file",) if any(value not in {"", "0"} for value in identifiers) else (
        "gcode_file", "subtask_name"
    )
    fields = identifiers + [str(report.get(key) or "") for key in keys]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _bambu_file_candidates(report):
    candidates = set()
    for field in ("gcode_file", "subtask_name"):
        value = report.get(field)
        if not isinstance(value, str) or len(value) > 500:
            continue
        value = value.replace("\\", "/")
        if any(ord(char) < 32 for char in value) or ":" in value:
            continue
        if any(part == ".." for part in value.split("/")):
            continue
        if value.lower().startswith("metadata/"):
            continue
        name = posixpath.basename(value)
        if not name:
            continue
        if name.lower().endswith((".3mf", ".gcode")):
            candidates.add(name)
        else:
            candidates.update((name + ".3mf", name + ".gcode.3mf", name + ".gcode"))
    return candidates


def _bambu_usage_routes(desired):
    result = {}
    for slot in desired.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        spool = slot.get("spool")
        proof = slot_route_proof(slot)
        index = slot.get("index")
        if (isinstance(spool, dict) and isinstance(spool.get("id"), int)
                and isinstance(index, int) and isinstance(proof, str) and proof):
            result[index] = {
                "slot_index": index, "spool_id": spool["id"],
                "usage_route_proof": proof, "evidence": "route_proof",
                "initial_weight_g": spool.get("initial_weight_g"),
            }
    return result


def _bambu_progress(report):
    if report.get("gcode_state") == "FINISH":
        return 1.0
    percent = _bambu_number(report, "mc_percent")
    return min(max(percent / 100, 0), 1) if percent is not None else None


def _bambu_usage_counters(report, routes, estimate, issues=None):
    """Return comparable per-slot estimates with a source and physical identity.

    ``issues`` collects why a part of the job cannot be counted, so a print
    that charged nothing can say so instead of looking like a silent success.
    Where the slicer's figure is known, the issue carries what the job has used
    so far under ``counter``.
    """
    if issues is None:
        issues = []
    feed = parse_bambu_feed(report) or {}
    slots = {item["index"]: item for item in feed.get("slots") or []}
    progress = _bambu_progress(report)
    weights = (estimate or {}).get("weights") or {}
    layer_weights = (estimate or {}).get("layer_weights") or {}
    current_layer = _bambu_int(report.get("layer_num"))
    state = str(report.get("gcode_state") or "").upper()
    finished = state == "FINISH"
    # Heating and levelling move the percentage, but no filament yet. A printer
    # that never names its layers says 0 of 0 and is counted by percentage.
    before_first_layer = current_layer == 0 and (
        state == "PREPARE" or (_bambu_int(report.get("total_layer_num")) or 0) > 0
    )
    mapping = report.get("ams_mapping")
    totals = {}
    unclaimed = {}
    if routes and not weights:
        issues.append({"reason": "print_file_unavailable"})
    if weights and (progress is not None or current_layer is not None):
        for logical, weight in weights.items():
            logical = int(logical)
            index = None
            if isinstance(mapping, list) and logical < len(mapping):
                flat = _bambu_int(mapping[logical])
                # Bambu's task mapping uses flat 16..23 for HT units 128..135.
                if flat is not None:
                    index = BAMBU_WIDE_UNIT_BASE + flat - 16 if 16 <= flat < 24 else flat
                    if flat == -1 and len(weights) == 1 and feed.get("active_index") in {254, 255}:
                        index = feed["active_index"]
            elif len(weights) == 1:
                index = feed.get("active_index")
            if _finite_positive(weight) is None:
                continue
            curve = layer_weights.get(str(logical), layer_weights.get(logical))
            layer_point = None
            if isinstance(curve, list) and curve and (current_layer or finished):
                # Zero is an answer: this colour has not been printed yet.
                layer_point = float(
                    weight if finished
                    else curve[min(max(current_layer, 1), len(curve)) - 1]
                )
            elif isinstance(curve, list) and curve and before_first_layer:
                layer_point = 0.0
            if index not in routes:
                known = isinstance(index, int) and index >= 0
                reason = "slot_mapping_missing" if routes else "no_spool_assigned"
                issue = unclaimed.setdefault(index if known else None, {
                    "reason": "slot_without_spool" if known else reason,
                    **({"slot_index": index} if known else {}),
                    "counter": 0.0,
                })
                if layer_point is not None:
                    issue["counter"] += layer_point
                elif progress is not None:
                    issue["counter"] += float(weight) * progress
            else:
                entry = totals.setdefault(index, {
                    "counter": 0.0,
                    "total": 0.0,
                    "all_layer_based": True,
                })
                if layer_point is not None:
                    entry["counter"] += layer_point
                elif progress is not None:
                    entry["counter"] += float(weight) * progress
                    entry["all_layer_based"] = False
                else:
                    totals.pop(index, None)
                    continue
                entry["total"] += float(weight)
    issues.extend(unclaimed.values())
    if not routes and not unclaimed:
        issues.append({"reason": "no_spool_assigned"})
    result = {}
    for index, route in routes.items():
        slot = slots.get(index) or {}
        if slot.get("present") is False:
            continue
        identity = slot.get("provider_uid")
        if index in totals:
            total = totals[index]
            result[index] = {
                "counter": total["counter"],
                "source": "slicer_gcode" if total["all_layer_based"] else "slicer_progress",
                "identity": identity,
                "scale": [estimate.get("sha256"), total["total"]],
            }
        else:
            remaining = slot.get("remaining_g")
            if remaining is None:
                percent = slot.get("remaining_pct")
                capacity = _finite_positive(slot.get("reported_capacity_g"))
                if percent is not None and 0 <= percent <= 100 and capacity is not None:
                    remaining = capacity * percent / 100
            reading = _bambu_bits((report.get("ams") or {}).get("tray_reading_bits"))
            if (not reading and identity and remaining is not None
                    and math.isfinite(remaining) and remaining >= 0):
                result[index] = {
                    "counter": -remaining, "source": "ams_remaining",
                    "identity": identity, "scale": slot.get("reported_capacity_g"),
                }
    return result


def _bambu_usage_place(before, point):
    """Where in the job a slot's stretch lies: ``(axis, from, to)``.

    A slicer figure is a share of what the job takes from the slot, by the layer
    or by the printer's percentage; a sensor reading is what is left on the
    spool. Each grows as the job goes on. The place is what the printer showed,
    not where these books stand: another helper of the printer compares it with
    its own, and one that began later has books of another history.
    """
    if point["source"] == "ams_remaining":
        return "slot_left_g", float(before["counter"]), float(point["counter"])
    total = float(point["scale"][1])
    axis = "slot_share" if point["source"] == "slicer_gcode" else "slot_progress"
    begin, end = (item.get("shown", item["counter"]) for item in (before, point))
    return axis, begin / total, end / total


def _bambu_keep_gap_safe_baselines(tracker):
    """After an interval nobody watched, keep the baselines that cannot count twice.

    A slicer figure is a position in the job's own file: the same file, spool
    route and tag later in the job are further along one curve, so the missed
    interval is charged once when observation returns. A remaining-weight
    reading is a sensor value anything may have changed meanwhile, so it
    starts from a new baseline.
    """
    tracker["previous"] = {
        index: point for index, point in (tracker.get("previous") or {}).items()
        if isinstance(point, dict)
        and point.get("source") in {"slicer_progress", "slicer_gcode"}
    }


def _bambu_unclaimed(tracker, issues, counters):
    """Add up what each slot fed while no spool could be charged for it.

    A slot's figure is what the whole job has used of it. The part a spool was
    charged for before is left out: the count goes on from its last reading.
    """
    unclaimed = tracker.setdefault("unclaimed", {})
    points = {
        index: float(point["counter"]) for index, point in counters.items()
        if point["source"] != "ams_remaining"
    }
    named = set()
    for issue in issues:
        counter = issue.pop("counter", None)
        if counter is None:
            continue
        index = issue.get("slot_index")
        key = str(index)
        named.add(key)
        if index is None:
            # Not a slot: the same filament is told under its slot once known.
            unclaimed[key] = {"issue": dict(issue), "used_weight_g": counter}
            continue
        entry = unclaimed.setdefault(key, {"issue": dict(issue), "used_weight_g": 0.0})
        base = entry.get("counter")
        if base is None:
            before = tracker["previous"].get(key)
            if before is not None and before.get("source") != "ams_remaining":
                base = float(before.get("shown", before["counter"]))
            else:
                base = counter if index in (tracker.get("charged") or []) else 0.0
        entry["used_weight_g"] += max(counter - base, 0.0)
        entry["counter"] = max(counter, base)
    for key in [key for key in unclaimed if key not in named]:
        if key == "None":
            del unclaimed[key]
            continue
        # A spool was chosen: it is charged from this reading on, so what the
        # slot fed since the last one still belongs here.
        entry = unclaimed[key]
        base, entry["counter"] = entry.get("counter"), None
        if base is not None and int(key) in points:
            entry["used_weight_g"] += max(points[int(key)] - base, 0.0)


def _bambu_skipped_usage(tracker):
    """Why this job, or some of its slots, went uncounted; empty when all was counted."""
    charged = set(tracker.get("charged") or [])
    result = [
        {**entry["issue"], "used_weight_g": round(entry["used_weight_g"], 3)}
        for entry in (tracker.get("unclaimed") or {}).values()
        if entry["used_weight_g"] >= 0.001
    ]
    named = {(entry["reason"], entry.get("slot_index")) for entry in result}
    for issue in tracker.get("issues") or []:
        slot = issue.get("slot_index")
        if slot in charged or (slot is None and charged):
            continue
        if (issue["reason"], slot) not in named:
            named.add((issue["reason"], slot))
            result.append(issue)
    return result[:16]


def capture_bambu_usage(state, report, desired, estimate, observed_at):
    """Persistable deltas start at the observed spool binding, including late binds."""
    status = str(report.get("gcode_state") or "").upper()
    active = status in {"RUNNING", "PAUSE", "PREPARE"}
    terminal = status in {"FINISH", "FAILED"}
    key = _bambu_job_key(report)
    progress = _bambu_progress(report)
    tracker = state.get("tracker")
    new_run = (tracker is None or tracker.get("key") != key
               or (active and (tracker.get("terminal") or tracker.get("inactive")))
               or (active and progress is not None and tracker.get("progress") is not None
                   and progress + 0.02 < tracker["progress"]))
    events = []

    def emit(current, *, outcome=None, reason="periodic"):
        pending = current.get("pending") or {}
        if not pending and outcome is None:
            return
        sequence = current["segment_sequence"]
        events.append({
            "contract_version": 2,
            "event_id": current["job_id"] + ":%d" % sequence,
            "job_id": current["job_id"], "segment_sequence": sequence,
            "event_type": "terminal" if outcome is not None else "checkpoint",
            "reasons": ["terminal" if outcome is not None else reason],
            "started_at": current["started_at"], "observed_at": observed_at,
            "file_name": current.get("file_name"),
            "items": list(pending.values()),
            **({"outcome": outcome} if outcome is not None else {}),
        })
        skipped = _bambu_skipped_usage(current) if outcome is not None else []
        if skipped:
            events[-1]["skipped"] = skipped
        current["pending"] = {}
        current["segment_sequence"] += 1
        current["last_emit"] = observed_at

    if not active and not terminal:
        if tracker is not None:
            emit(tracker, reason="disconnect")
            tracker["previous"] = {}
            tracker["inactive"] = True
        return events
    if new_run:
        if tracker is not None and not tracker.get("terminal"):
            emit(tracker, reason="disconnect")
        tracker = {
            "key": key, "job_id": "bambu:" + uuid.uuid4().hex,
            "file_name": str(report.get("subtask_name") or report.get("gcode_file") or "")[:500],
            "started_at": observed_at, "last_emit": observed_at,
            "segment_sequence": 1, "previous": {}, "pending": {},
            "terminal": terminal,
        }
        state["tracker"] = tracker
    if tracker.get("terminal"):
        return events
    if isinstance(report.get("ams_mapping"), list):
        tracker["ams_mapping"] = report["ams_mapping"]
    elif tracker.get("ams_mapping") is not None:
        report = {**report, "ams_mapping": tracker["ams_mapping"]}
    routes = _bambu_usage_routes(desired)
    issues = []
    counters = _bambu_usage_counters(report, routes, estimate, issues)
    if state.get("file_permission_denied"):
        for issue in issues:
            if issue["reason"] == "print_file_unavailable":
                issue["reason"] = "print_file_access_denied"
    previous = tracker["previous"]
    proofs = {route["usage_route_proof"] for route in routes.values()}
    tag_bindings = {
        proof: identity for proof, identity in state.get("tag_bindings", {}).items()
        if proof in proofs
    }
    state["tag_bindings"] = tag_bindings
    current = {}
    for index, counter in counters.items():
        route = dict(routes[index])
        route.pop("initial_weight_g", None)
        proof = route["usage_route_proof"]
        identity = counter.get("identity")
        if identity is not None:
            bound = tag_bindings.setdefault(proof, identity)
            if bound != identity:
                # A replacement physical tag cannot inherit the old desired
                # spool merely because it occupies the same printer slot.
                issues.append({
                    "reason": "tag_mismatch", "slot_index": index,
                    **({"counter": counter["counter"]}
                       if counter["source"] != "ams_remaining" else {}),
                })
                continue
        point = {
            **counter, "shown": counter["counter"], "route": route, "observed_at": observed_at,
        }
        before = previous.get(str(index))
        remaps = tracker.setdefault("counter_remaps", {})
        remap = remaps.get(str(index))
        if (remap is not None and remap.get("source") == point["source"]
                and remap.get("scale") == point.get("scale")):
            raw_start = float(remap["raw_start"])
            adjusted_start = float(remap["adjusted_start"])
            total = float(remap["total"])
            raw = max(raw_start, float(point["counter"]))
            if total > raw_start:
                point["counter"] = min(total, adjusted_start + (
                    (raw - raw_start) * (total - adjusted_start) / (total - raw_start)
                ))
            else:
                point["counter"] = max(adjusted_start, raw)
        same_slicer_job = (
            before is not None
            and before.get("source") in {"slicer_progress", "slicer_gcode"}
            and point.get("source") in {"slicer_progress", "slicer_gcode"}
            and before.get("scale") == point.get("scale")
        )
        if same_slicer_job and before["counter"] == 0:
            # Nothing used is nothing by either way of counting.
            before = {**before, "source": point["source"], "shown": 0.0}
        if same_slicer_job and before["source"] != point["source"]:
            raw = float(counter["counter"])
            total = float(point["scale"][1])
            if raw >= total:
                # Both ways of counting end at the job's total. Nothing is left
                # to spread over later readings, so what remains is charged now
                # instead of being lost with the last observation of the job.
                point["source"] = before["source"]
            else:
                remaps[str(index)] = {
                    "source": point["source"],
                    "scale": point["scale"],
                    "raw_start": raw,
                    "adjusted_start": float(before["counter"]),
                    "total": total,
                }
                point["counter"] = float(before["counter"])
        elif before is not None and (
            before.get("route") != route
            or before.get("identity") != point.get("identity")
            or before.get("scale") != point.get("scale")
        ):
            remaps.pop(str(index), None)
        current[str(index)] = point
        if (before is None or before["route"] != route
                or before["source"] != point["source"]
                or before.get("identity") != point.get("identity")
                or before.get("scale") != point.get("scale")):
            continue
        delta = point["counter"] - before["counter"]
        if delta <= 0 or not math.isfinite(delta):
            if point["source"] == "ams_remaining" and delta < 0:
                # A sensor rebound must not charge the same decrease again.
                # A new tag, route or calibrated capacity has its own baseline.
                point["counter"] = before["counter"]
            continue
        pending_key = str(route["spool_id"])
        pending = tracker["pending"].get(pending_key)
        axis, begin, end = _bambu_usage_place(before, point)
        if end <= begin:
            # Less than a number of this size can tell: rounding, not filament.
            continue
        if pending is not None and (
            pending["estimate_source"] != point["source"] or pending["slot_index"] != index
            or pending["usage_route_proof"] != proof
            # A stretch says where it begins and ends, so it has no holes.
            or pending.get("position_axis") != axis or pending.get("position_to") != begin
        ):
            emit(tracker, reason="slot_change")
            pending = None
        if pending is None:
            pending = {
                **route, "used_weight_g": 0.0, "consumption_kind": "estimated",
                "estimate_source": point["source"],
                "usage_started_at": before["observed_at"],
                "position_axis": axis, "position_from": begin,
            }
            tracker["pending"][pending_key] = pending
        pending["used_weight_g"] += delta
        pending["usage_ended_at"], pending["position_to"] = observed_at, end
        if index not in tracker.setdefault("charged", []):
            tracker["charged"].append(index)
    _bambu_unclaimed(tracker, issues, counters)
    tracker["issues"] = issues
    tracker["previous"] = current
    tracker["progress"] = progress
    elapsed = (datetime.datetime.fromisoformat(observed_at)
               - datetime.datetime.fromisoformat(tracker["last_emit"])).total_seconds()
    if terminal:
        emit(tracker, outcome="completed" if status == "FINISH" else "failed")
        tracker["terminal"] = True
    elif elapsed >= 300 or status == "PAUSE":
        emit(tracker, reason="paused" if status == "PAUSE" else "periodic")
    return events


def _buffer_bambu_usage_report(stream, report, observed_at):
    """Keep accounting transitions until the journal has accepted them."""
    feed = parse_bambu_feed(report) or {}
    signature = json.dumps([
        _bambu_job_key(report), report.get("gcode_state"), _bambu_progress(report),
        report.get("ams_mapping"),
        [{name: slot.get(name) for name in (
            "index", "present", "provider_uid", "remaining_g", "remaining_pct",
            "reported_capacity_g",
        )} for slot in feed.get("slots", [])],
    ], sort_keys=True)
    if signature == stream.get("usage_signature") and not stream.get("usage_gap_pending"):
        return
    stream["usage_signature"] = signature
    pending = stream.setdefault("usage_reports", [])
    observation = {"report": json.loads(json.dumps(report)), "observed_at": observed_at}
    if stream.pop("usage_gap_pending", False):
        observation["report"]["_fh_observation_gap"] = True
    if len(pending) >= 256:
        # Do not infer consumption across a lost observation interval. Already
        # journaled deltas remain intact, and the newest point starts a baseline.
        pending.clear()
        observation["report"]["_fh_observation_gap"] = True
    pending.append(observation)
