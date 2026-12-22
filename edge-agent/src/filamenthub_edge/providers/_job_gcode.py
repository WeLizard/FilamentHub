# Copy of orca-plugin/filamenthub_job_gcode.py. Do not edit: change that file and run
# edge-agent/scripts/mirror_plugin_modules.py.
# ruff: noqa
# mypy: ignore-errors
"""What a job's G-code says about its filament, for the FilamentHub plugin.

A printer that counts no filament is charged the slicer's figure for the job
it prints. The slicer writes the job's total at the end of the G-code; the
extruder moves say how that total is spread over the layers, and the tool
commands say where the filament changes. This file reads all of it in one pass
over the text and turns a printer's report ("layer 48 of 130") into a reading
for the usage books (``filamenthub_usage_books.py``).

Where the text comes from is not its business. The plugin reads its own copy of
what OrcaSlicer sliced; FH Edge runs a copy of this file (edge-agent
``providers/_job_gcode.py``, made by
``edge-agent/scripts/mirror_plugin_modules.py``) and reads the job's file from
the printer, so a job costs the same whichever of the two watched it.

This file holds definitions only: no I/O, no module state and no reference
to the plugin. ``build_package.py`` merges it into the single installable
plugin file, where every name below becomes a plugin global.
"""

import io
import math
import re

_MAX_GCODE = 256 * 1024 * 1024
_WEIGHT_VECTOR_RE = re.compile(
    rb"^\s*;\s*filament\s+(?:used|weight)\s*\[g\]\s*[:=]\s*([^\r\n;]+)",
    re.IGNORECASE | re.MULTILINE,
)
# The same summary line in millimetres, which a counter of length is kept in.
_LENGTH_VECTOR_RE = re.compile(
    rb"^\s*;\s*filament\s+used\s*\[mm\]\s*[:=]\s*([^\r\n;]+)",
    re.IGNORECASE | re.MULTILINE,
)
_LAYER_CHANGE_RE = re.compile(
    rb"^\s*;\s*(?:(?:CHANGE_LAYER|LAYER_CHANGE)\b|layer\s+num/total_layer_count\s*:)",
    re.IGNORECASE,
)
_TOOL_COMMAND_RE = re.compile(rb"^\s*T(\d+)\b", re.IGNORECASE)
_MOVE_COMMAND_RE = re.compile(rb"^G(?:[01]|(92))(?:\s|$)", re.IGNORECASE)
_EXTRUSION_MODE_RE = re.compile(rb"^M8([23])(?:\s|$)", re.IGNORECASE)
_EXTRUSION_RE = re.compile(
    rb"(?:^|\s)E([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
)
# The figures are kept in the printer's usage books; a job with more layers
# than this is not counted rather than made to fill them.
SLICER_ESTIMATE_MAX_LAYERS = 20000
# More filaments than any printer feeds: such a file is broken or made to harm.
SLICER_ESTIMATE_MAX_TOOLS = 64
_SLICER_ESTIMATE_STATES = {
    "idle": "standby", "preparing": "printing", "printing": "printing",
    "paused": "paused", "attention": "paused", "finished": "complete", "failed": "error",
}


def _finite_positive(value: str) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def _weights_from_gcode(data: bytes, pattern=_WEIGHT_VECTOR_RE) -> dict[int, float] | None:
    match = pattern.search(data)
    if match is None:
        return None
    values: dict[int, float] = {}
    for index, raw in enumerate(re.split(rb"[,\s]+", match.group(1).strip())):
        value = _finite_positive(raw.decode("ascii", "ignore"))
        if value is not None:
            values[index] = value
            if len(values) > SLICER_ESTIMATE_MAX_TOOLS:
                return None
    return values or None


def _weights_from_gcode_stream(stream) -> dict[int, float] | None:
    scanned = 0
    for line in stream:
        scanned += len(line)
        if _WEIGHT_VECTOR_RE.match(line) is not None:
            return _weights_from_gcode(line)
        if scanned >= _MAX_GCODE:
            break
    return None


class _GcodeFilament:
    """The filament moves of one text G-code, layer by layer, read in one pass.

    The slicer's per-tool totals decide whose moves count, and they stand at the
    end of the file. So the moves are kept both ways: of the whole file, for a
    job with one filament whatever its tools are called, and of each tool.
    """

    def __init__(self):
        # The file's own summary in millimetres; the last one written stands.
        self.lengths = None
        self.oversized = False
        self._scanned = 0
        self._relative = True
        self._tool = None
        self._changes = 0
        self._changes_by_layer = {}
        self._layer = 0
        self._saw_layer = False
        self._whole = {}
        self._whole_at = None
        self._by_tool = {}
        self._tool_at = {}
        self._tools = set()

    def read(self, lines):
        """Take in the file's lines (bytes); returns the reader itself."""
        for raw_line in lines:
            self._scanned += len(raw_line)
            if self._scanned > _MAX_GCODE or self._layer > SLICER_ESTIMATE_MAX_LAYERS:
                self.oversized = True
            if self.oversized:
                break
            line = raw_line.strip()
            if not line:
                continue
            first = line[:1]
            if first == b";":
                self._comment(line)
            elif first in b"Gg":
                if b"E" in line:
                    self._move(line.split(b";", 1)[0])
            elif first in b"Tt":
                self._select(line.split(b";", 1)[0])
            elif first in b"Mm":
                mode = _EXTRUSION_MODE_RE.match(line.split(b";", 1)[0])
                if mode is not None:
                    self._relative = mode.group(1) == b"3"
        return self

    def _comment(self, line):
        if _LAYER_CHANGE_RE.match(line):
            if self._saw_layer:
                self._layer += 1
            else:
                self._saw_layer = True
        elif _LENGTH_VECTOR_RE.match(line):
            self.lengths = _weights_from_gcode(line, _LENGTH_VECTOR_RE) or self.lengths

    def _select(self, command):
        match = _TOOL_COMMAND_RE.match(command)
        if match is None:
            return
        tool = int(match.group(1))
        if self._tool is not None and tool != self._tool:
            self._changes += 1
            self._changes_by_layer[self._layer] = self._changes
        self._tool = tool
        self._tools.add(tool)
        if len(self._tools) > SLICER_ESTIMATE_MAX_TOOLS:
            self.oversized = True

    def _move(self, command):
        kind = _MOVE_COMMAND_RE.match(command)
        match = _EXTRUSION_RE.search(command) if kind is not None else None
        value = float(match.group(1)) if match is not None else math.nan
        if not math.isfinite(value):
            return
        tool = self._tool
        if kind.group(1):
            # G92: the position is only named anew.
            self._whole_at = value
            self._tool_at[tool] = value
            return
        if self._relative:
            whole = own = value
        else:
            before, own_before = self._whole_at, self._tool_at.get(tool)
            self._whole_at = self._tool_at[tool] = value
            whole = value - before if before is not None else 0.0
            own = value - own_before if own_before is not None else 0.0
        layer = self._layer
        if whole:
            self._whole[layer] = self._whole.get(layer, 0.0) + whole
        if own and tool is not None:
            moves = self._by_tool.setdefault(tool, {})
            moves[layer] = moves.get(layer, 0.0) + own

    def curves(self, totals, switches=None):
        """Share ``totals`` out over the layers: ``{tool: [used through each layer]}``.

        The totals may be grams or millimetres. When ``switches`` is a list it
        receives, for each layer, how many times the tool changed from the
        start through the end of that layer.
        """
        if not totals or self.oversized:
            return {}
        if len(totals) == 1:
            moves = {next(iter(totals)): self._whole}
        else:
            moves = {tool: self._by_tool.get(tool, {}) for tool in totals}
        layer_count = max((max(layers) + 1 for layers in moves.values() if layers), default=0)
        if not layer_count:
            return {}
        if switches is not None:
            running = 0
            for layer in range(layer_count):
                running = self._changes_by_layer.get(layer, running)
                switches.append(running)
        result = {}
        for tool, total in totals.items():
            cumulative = 0.0
            peak = 0.0
            advances = []
            for layer in range(layer_count):
                cumulative += moves[tool].get(layer, 0.0)
                peak = max(peak, cumulative)
                advances.append(peak)
            if not math.isfinite(peak) or peak <= 0:
                continue
            curve = [total * advance / peak for advance in advances]
            curve[-1] = total
            result[tool] = curve
        return result


def _layer_weights_from_gcode_stream(
    stream, weights: dict[int, float], switches: list | None = None
) -> dict[int, list[float]]:
    """Distribute declared slicer weights over layers using net E advance."""
    return _GcodeFilament().read(stream).curves(weights, switches) if weights else {}


def _layer_weights_from_gcode(data: bytes, weights: dict[int, float]) -> dict[int, list[float]]:
    return _layer_weights_from_gcode_stream(io.BytesIO(data), weights)


def gcode_length_profile(lines):
    """Millimetres used and tool changes made through each layer of one text G-code.

    ``lines`` are the file's lines as bytes. Returns ``{"lengths", "switches",
    "total_mm"}`` or None: a binary G-code, or one without the slicer's length
    summary, has no figures to give.
    """
    filament = _GcodeFilament().read(lines)
    switches = []
    curves = filament.curves(filament.lengths, switches)
    if not curves or len(switches) > SLICER_ESTIMATE_MAX_LAYERS:
        return None
    lengths = [
        round(sum(curve[layer] for curve in curves.values()), 1)
        for layer in range(len(switches))
    ]
    return {"lengths": lengths, "switches": switches, "total_mm": lengths[-1]}


def slicer_estimate_followed(tracker):
    """The job the usage books follow on the slicer's figures, or None."""
    if (
        isinstance(tracker, dict)
        and not tracker.get("terminal")
        and tracker.get("estimate_source")
    ):
        return tracker.get("file_name")
    return None


def slicer_estimate_usage(printer, estimate, tracker=None):
    """One reading for the usage books of a printer that counts no filament.

    ``printer`` is the provider-neutral state a bridge report carries and
    ``estimate`` the figures of its job (:func:`gcode_length_profile`), with a
    ``source`` where they are not the slicer's own copy of the G-code. The
    figure is the slicer's through the layer the printer is on, the job's
    total by progress where no layer is reported, and all of it once the job
    is finished. Returns ``(usage, feed_mark)``: ``feed_mark`` counts the tool
    changes the G-code has made by then, so a stretch with a change in it is
    charged to nobody. Without an estimate the job is still followed, with
    nothing to charge, so that its end says why.

    What the books (``tracker``) already charged by the slicer's figures stands
    while the printer does not say better: a reading without the job's name or
    with an unknown state is still of the job they follow, and one that falls to
    zero or a single step back is a slip of the printer, not the file printed
    anew. A new print of the file is told by its next layer.
    """
    printer = printer if isinstance(printer, dict) else {}
    followed = slicer_estimate_followed(tracker) if estimate is not None else None
    job = printer.get("job_name") or followed
    state = _SLICER_ESTIMATE_STATES.get(printer.get("state"))
    if state is None:
        if followed is None or job != followed:
            return None, None
        return _slicer_estimate_stands(tracker["status"], tracker)
    progress = printer.get("progress_percent")
    if printer.get("state") == "attention" and not progress and not (
        isinstance(tracker, dict)
        and not tracker.get("terminal")
        and tracker.get("file_name") == job
    ):
        # A question on the printer's screen before the first layer: the job
        # has not begun, and one cancelled there used nothing.
        state = "standby"
    if state == "standby":
        return {"state": state, "filament_used_mm": 0.0}, None
    if not job:
        return None, None
    counted = tracker["counter_mm"] if job == followed else 0.0
    usage = {"state": state, "file_name": job, "filament_used_mm": 0.0}
    if estimate is None:
        return usage, None
    usage["estimate_source"] = estimate.get("source") or "slicer_gcode"
    usage["total_mm"] = estimate["total_mm"]
    lengths, switches = estimate["lengths"], estimate["switches"]
    count = len(lengths)
    layer = printer.get("current_layer")
    total_layers = printer.get("total_layers")
    if state == "complete":
        position = count - 1
    elif type(layer) is int and layer >= 0:
        if layer == 0:
            if counted > 0:
                return _slicer_estimate_stands(state, tracker)
            return usage, 0
        if type(total_layers) is int and total_layers > 0 and total_layers != count:
            layer = round(layer * count / total_layers)
        position = min(max(layer, 1), count) - 1
        if lengths[position] < counted <= lengths[min(position + 1, count - 1)] + 0.05:
            return _slicer_estimate_stands(state, tracker)
    elif isinstance(progress, (int, float)) and 0 <= progress <= 100:
        used = estimate["total_mm"] * progress / 100.0
        if used < counted and (
            used <= 0 or counted <= estimate["total_mm"] * (progress + 1) / 100.0 + 0.05
        ):
            return _slicer_estimate_stands(state, tracker)
        usage["filament_used_mm"] = used
        reached = next((index for index, value in enumerate(lengths) if value >= used), count - 1)
        return usage, switches[reached]
    elif isinstance(tracker, dict) and tracker.get("file_name") == job:
        # A job that stopped without saying where.
        return _slicer_estimate_stands(state, dict(
            tracker, estimate_source=usage["estimate_source"]
        ))
    else:
        return None, None
    usage["filament_used_mm"] = float(lengths[position])
    return usage, switches[position]


def _slicer_estimate_stands(state, tracker):
    """A reading that leaves the job where the books have it."""
    route = tracker.get("route")
    usage = {
        "state": state,
        "file_name": tracker["file_name"],
        "filament_used_mm": tracker["counter_mm"],
        "estimate_source": tracker["estimate_source"],
        "total_mm": tracker.get("total_mm"),
    }
    return usage, route.get("feed_mark") if isinstance(route, dict) else None


# A job that could have ended since its last reading, give or take this much,
# is taken to have finished when the printer shows none.
SLICER_ESTIMATE_END_MARGIN_S = 60.0


def slicer_estimate_ended_unseen(books, printer, ended_state, now):
    """The printer state to count from, closing a job whose end no reading showed.

    Some printers go from printing straight to idle, and a short job can end
    between two readings. The job the books still follow is then closed with
    what is known: the printer's own word on how its last job ended
    (``ended_state``), else finished if the time it had left has passed or
    every layer was counted, else stopped where it was last seen. While a
    job runs, the time it has left is noted in ``books["seen"]`` for this.
    """
    printer = printer if isinstance(printer, dict) else {}
    state = printer.get("state")
    if state in ("preparing", "printing", "paused", "attention"):
        books["seen"] = {"at": now, "remaining_s": printer.get("remaining_seconds")}
        return printer
    seen = books.pop("seen", None)
    tracker = books.get("tracker")
    if (
        state != "idle"
        or not isinstance(tracker, dict)
        or tracker.get("terminal")
        or tracker.get("status") not in ("printing", "paused")
        or not tracker.get("file_name")
    ):
        return printer
    kept = books.get("estimate")
    kept = kept if isinstance(kept, dict) and kept.get("job") == tracker["file_name"] else None
    if ended_state not in ("finished", "failed"):
        ended_state = "failed"
        seen = seen if isinstance(seen, dict) else {}
        seen_at, remaining = seen.get("at"), seen.get("remaining_s")
        total = kept.get("total_mm") if kept else None
        if (
            isinstance(seen_at, (int, float)) and isinstance(remaining, (int, float))
            and now - seen_at + SLICER_ESTIMATE_END_MARGIN_S >= remaining >= 0
        ) or (
            isinstance(total, (int, float)) and tracker["counter_mm"] + 0.05 >= total
        ):
            ended_state = "finished"
    ended = {"state": ended_state, "job_name": tracker["file_name"]}
    if kept and kept.get("layers") is not None:
        ended["total_layers"] = kept["layers"]
    return ended
