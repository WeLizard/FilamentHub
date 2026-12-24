"""Focused unit coverage for the Bambu consumption journal.

These tests deliberately use prepared LAN reports and mocked bridge calls.  No
printer, account, or network connection is involved.
"""

import json
import threading

import pytest

from .filamenthub_plugin_test_support import _bambu_report


def _report(state="RUNNING", *, remaining=995, job="job-1", file_name="part.gcode",
            mc_percent=None):
    report = _bambu_report(
        gcode_state=state,
        task_id=job,
        subtask_id=job + "-subtask",
        gcode_file=file_name,
        subtask_name=file_name,
        ams={
            "tray_now": "0",
            "tray_exist_bits": "1",
            "ams": [{"id": "0", "tray": [{
                "id": "0", "tray_type": "PLA", "remain_g": remaining,
                "remain": 100, "tray_uuid": "TAG-A",
            }]}],
        },
    )
    if mc_percent is not None:
        report["mc_percent"] = mc_percent
    return report


def _desired(spool_id=7, proof="proof-a", initial=1000, index=0):
    return {"slots": [{
        "index": index,
        "usage_route_proof": proof,
        "spool": {"id": spool_id, "initial_weight_g": initial},
    }]}


def _events(plugin_module, state, report, desired, when, estimate=None):
    return plugin_module.capture_bambu_usage(
        state, report, desired, estimate, when
    )


def _items(events):
    return [item for event in events for item in event["items"]]


def test_a_bambu_amount_says_where_in_the_print_it_was_used(plugin_module):
    estimate = {"weights": {"0": 50.0}, "sha256": "file"}
    state = {}
    events = []
    for minute, percent in enumerate((10, 20, 34, 100)):
        report = _report("FINISH" if percent == 100 else "RUNNING", mc_percent=percent)
        report["ams_mapping"] = [0]
        events += _events(plugin_module, state, report, _desired(),
                          "2026-12-22T10:%02d:00+00:00" % (minute * 4), estimate)

    first, last = _items(events)
    assert (first["position_axis"], first["position_from"], first["position_to"]) == (
        "slot_progress", pytest.approx(0.1), pytest.approx(0.34))
    assert (first["usage_started_at"][11:16], first["usage_ended_at"][11:16]) == ("10:00", "10:08")
    assert (last["position_from"], last["position_to"]) == (first["position_to"], 1)
    assert first["used_weight_g"] + last["used_weight_g"] == pytest.approx(45)


@pytest.mark.parametrize("file_known_at_once", (True, False))
def test_the_place_does_not_depend_on_when_the_plugin_began_to_watch(
    plugin_module, file_known_at_once,
):
    """Two helpers name one stretch alike, or the site charges it twice.

    One watched the printer heat up at 4 %, by percentage; the other joined at
    layer 10. The first one's books ran in a scale of their own ever after.
    """
    estimate = {"weights": {"0": 100.0}, "sha256": "file"}
    layered = {**estimate, "layer_weights": {"0": [5.0 * layer for layer in range(1, 21)]}}

    def layer_report(layer, percent, state="RUNNING"):
        report = _report(state, mc_percent=percent)
        report.update(ams_mapping=[0], layer_num=layer, total_layer_num=20)
        return report

    def watch(begin):
        state, events = {}, []
        for layer in range(begin, 21):
            known = file_known_at_once or layer > 2
            events += _events(
                plugin_module, state,
                layer_report(layer, 4 + layer * 4.8, "PREPARE" if not layer else "RUNNING"),
                _desired(), "2026-12-22T10:%02d:00+00:00" % (layer * 2),
                layered if known else estimate,
            )
        return _items(events)

    whole, joined = watch(0), watch(10)

    # The books of the late one begin at layer 10; from there both agree.
    assert joined and {item["position_axis"] for item in joined} == {"slot_share"}
    assert joined[0]["position_from"] == pytest.approx(0.5)
    by_layer = [item for item in whole if item["position_axis"] == "slot_share"]
    assert by_layer
    for item in by_layer + joined:
        assert item["usage_ended_at"] == "2026-12-22T10:%02d:00+00:00" % round(
            item["position_to"] * 40), item
    if file_known_at_once:
        # Heating used no filament: as much is charged as layers were printed.
        assert sum(item["used_weight_g"] for item in whole) == pytest.approx(
            whole[-1]["position_to"] * 100)


def test_a_bambu_stretch_has_no_holes(plugin_module):
    # The slot is reported empty for one reading: what was used meanwhile is
    # nobody's, and must not look as if it had been charged.
    state = {}
    events = []
    readings = [(1000, "1"), (996, "1"), (990, "0"), (986, "1"), (980, "1")]
    for minute, (remaining, present) in enumerate(readings):
        report = _report("RUNNING", remaining=remaining)
        report["ams"]["tray_exist_bits"] = present
        events += _events(plugin_module, state, report, _desired(),
                          "2026-12-22T10:%02d:00+00:00" % minute)
    events += _events(plugin_module, state, _report("FINISH", remaining=980), _desired(),
                      "2026-12-22T10:09:00+00:00")

    assert [
        (item["position_axis"], item["position_from"], item["position_to"], item["used_weight_g"])
        for item in _items(events)
    ] == [("slot_left_g", -1000, -996, 4), ("slot_left_g", -986, -980, 6)]


@pytest.mark.parametrize("standby", [True, False])
def test_a_plugin_on_standby_counts_and_leaves_the_notice_to_the_other(
    plugin_module, tmp_path, monkeypatch, standby,
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    desired = _desired()
    if standby:
        slot = desired["slots"][0]
        slot["standby_route_proof"] = slot.pop("usage_route_proof")
        slot["usage_route_proof"] = None
    monkeypatch.setattr(
        plugin, "http_get_bridge_json", lambda *_args: (200, json.dumps(desired).encode())
    )
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    sent, notices = [], []
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda _path, _token, payload: (
        sent.append(payload),
        (200, json.dumps({"accepted": True, "ack_sequence": payload["sequence"]}).encode(), 0),
    )[1])
    monkeypatch.setattr(plugin, "push_native_notification", lambda *args: notices.append(args))
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    runtime = plugin.BambuBridgeRuntime()
    for at, report in (
        ("09:00", _report("RUNNING", remaining=1000)), ("09:10", _report("FINISH", remaining=990)),
        # The next print tells nothing that could be counted.
        ("09:20", _report("RUNNING", remaining=None, job="job-2")),
        ("09:30", _report("FINISH", remaining=None, job="job-2")),
    ):
        for tray in report["ams"]["ams"][0]["tray"]:
            if tray["remain_g"] is None:
                tray.pop("remain_g"), tray.pop("remain")
        runtime._record_usage(config, "source", report, "2026-09-19T%s:00+00:00" % at)

    events = [event for batch in sent for event in batch["events"]]
    assert [item["used_weight_g"] for item in _items(events)] == [10]
    assert events[-1]["skipped"]
    assert len(notices) == (0 if standby else 1)


def test_the_observer_loop_charges_a_print_it_watched(plugin_module, monkeypatch, tmp_path):
    # The loop and the accounting were tested apart: every test of the loop
    # replaced the accounting, every test of the accounting called it directly.
    # The loop could stop calling it — a Bambu print charged to no spool — and
    # the whole suite stayed green.
    from .test_bambu_heartbeat import Harness

    harness = Harness(plugin_module, monkeypatch, tmp_path, passes=3, usage_is_recorded=True)
    monkeypatch.setattr(plugin_module, "read_bambu_consumption_file", lambda *_args: None)
    monkeypatch.setattr(
        plugin_module, "http_get_bridge_json",
        lambda path, *_args: (200, json.dumps(_desired()).encode())
        if path == "/printer-bridge/snapshot" else (404, b""),
    )
    reports = [_report("RUNNING", remaining=1000), _report("FINISH", remaining=985)]

    def observe(_config):
        return "SERIAL-2", reports.pop(0) if len(reports) > 1 else reports[0]

    harness.runtime._stream_observation = observe
    harness.run()

    charged = [
        (item["spool_id"], item["used_weight_g"])
        for path, _when, batch in harness.posts if path == "/printer-bridge/usage-batches"
        for event in batch["events"] for item in event["items"]
    ]
    assert charged[:1] == [(7, pytest.approx(15))]
    # The same batch is sent again until the server takes it; it never grows.
    assert all(entry == charged[0] for entry in charged)


def test_late_assignment_starts_at_observed_baseline_and_finishes(plugin_module):
    state = {}
    assert _events(plugin_module, state, _report(remaining=995), {"slots": []},
                   "2026-09-19T10:00:00+00:00") == []
    assert _events(plugin_module, state, _report(remaining=995), _desired(),
                   "2026-09-19T10:01:00+00:00") == []
    events = _events(plugin_module, state, _report("FINISH", remaining=985),
                     _desired(), "2026-09-19T10:02:00+00:00")
    assert len(events) == 1
    assert events[0]["outcome"] == "completed"
    assert events[0]["items"][0]["used_weight_g"] == pytest.approx(10)
    assert events[0]["items"][0]["spool_id"] == 7


def test_state_json_roundtrip_preserves_baseline_and_terminal_repeat_is_idempotent(
    plugin_module,
):
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    restarted = json.loads(json.dumps(state))
    first = _events(plugin_module, restarted, _report("FINISH", remaining=990),
                    _desired(), "2026-09-19T10:05:00+00:00")
    second = _events(plugin_module, restarted, _report("FINISH", remaining=990),
                     _desired(), "2026-09-19T10:06:00+00:00")
    assert first[0]["items"][0]["used_weight_g"] == pytest.approx(10)
    assert second == []


def test_new_job_or_file_does_not_mix_previous_interval(plugin_module):
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    assert _events(plugin_module, state, _report(remaining=900, job="job-2",
                                                 file_name="other.gcode"),
                   _desired(), "2026-09-19T10:01:00+00:00") == []
    events = _events(plugin_module, state, _report("FINISH", remaining=890,
                                                   job="job-2",
                                                   file_name="other.gcode"),
                     _desired(), "2026-09-19T10:02:00+00:00")
    assert events[0]["items"][0]["used_weight_g"] == pytest.approx(10)
    assert events[0]["file_name"] == "other.gcode"


@pytest.mark.parametrize("remaining", [None, 1010])
def test_unknown_or_upward_remaining_does_not_charge(plugin_module, remaining):
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    report = _report(remaining=1000, mc_percent=0)
    report["ams"]["ams"][0]["tray"][0]["remain_g"] = remaining
    assert _events(plugin_module, state, report, _desired(),
                   "2026-09-19T10:01:00+00:00") == []
    # Nothing is reported while the job runs whatever was collected, so the
    # amount is read where it is reported: at the end of the print.
    finished = _report("FINISH", remaining=1000)
    finished["ams"]["ams"][0]["tray"][0]["remain_g"] = remaining
    events = _events(plugin_module, state, finished, _desired(),
                     "2026-09-19T10:02:00+00:00")
    charged = [item["used_weight_g"] for event in events for item in event["items"]]
    assert charged == [] or charged == [pytest.approx(0)]


def test_a_reading_that_rose_mid_print_takes_nothing_back(plugin_module):
    # The spool sensor reads 990 g, then 995 g, then 985 g: fifteen grams left
    # the spool, not ten and not twenty.
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    for minute, remaining in ((1, 990), (2, 995)):
        assert _events(plugin_module, state, _report(remaining=remaining), _desired(),
                       "2026-09-19T10:0%d:00+00:00" % minute) == []
    events = _events(plugin_module, state, _report("FINISH", remaining=985), _desired(),
                     "2026-09-19T10:03:00+00:00")
    assert [item["used_weight_g"] for event in events for item in event["items"]] == [
        pytest.approx(15)
    ]


def test_tag_change_does_not_charge_interval_to_replacement_spool(plugin_module):
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    changed = _report(remaining=990)
    changed["ams"]["ams"][0]["tray"][0]["tray_uuid"] = "TAG-B"
    assert _events(plugin_module, state, changed, _desired(spool_id=8, proof="proof-b"),
                   "2026-09-19T10:01:00+00:00") == []
    events = _events(plugin_module, state, _report("FINISH", remaining=985),
                     _desired(spool_id=8, proof="proof-b"),
                     "2026-09-19T10:02:00+00:00")
    assert events == [] or all(not event["items"] for event in events)


def test_slicer_file_weights_follow_multispool_mapping(plugin_module):
    state = {}
    estimate = {"weights": {"0": 20, "1": 30}, "sha256": "slice-hash"}
    report = _report(remaining=1000, mc_percent=0)
    report["ams_mapping"] = [0, 1]
    report["ams"]["tray_exist_bits"] = "3"
    report["ams"]["ams"][0]["tray"].append({
        "id": "1", "tray_type": "PETG", "remain_g": 1000,
        "remain": 100, "tray_uuid": "TAG-B",
    })
    desired = {"slots": [
        {"index": 0, "usage_route_proof": "a", "spool": {"id": 7, "initial_weight_g": 1000}},
        {"index": 1, "usage_route_proof": "b", "spool": {"id": 8, "initial_weight_g": 1000}},
    ]}
    _events(plugin_module, state, report, desired, "2026-09-19T10:00:00+00:00", estimate)
    finish = _report("FINISH", remaining=1000, mc_percent=100)
    finish["ams"]["tray_exist_bits"] = "3"
    finish["ams"]["ams"][0]["tray"].append({
        "id": "1", "tray_type": "PETG", "remain_g": 1000,
        "remain": 100, "tray_uuid": "TAG-B",
    })
    events = _events(plugin_module, state, finish, desired,
                     "2026-09-19T10:01:00+00:00", estimate)
    by_spool = {item["spool_id"]: item["used_weight_g"] for item in events[0]["items"]}
    assert by_spool == {7: pytest.approx(20), 8: pytest.approx(30)}


def test_gcode_layer_curve_follows_extrusion_instead_of_linear_progress(plugin_module):
    gcode = b"""; filament used [g] = 10, 20
M83
T0
; CHANGE_LAYER
G1 X1 E2
T1
G1 X2 E4
; CHANGE_LAYER
T0
G1 X3 E3
T1
G1 X4 E1
"""
    estimate = plugin_module.parse_bambu_consumption_file(gcode)
    assert estimate["layer_weights"][0] == pytest.approx([4, 10])
    assert estimate["layer_weights"][1] == pytest.approx([16, 20])

    desired = {"slots": [
        {"index": 0, "usage_route_proof": "a", "spool": {"id": 7}},
        {"index": 1, "usage_route_proof": "b", "spool": {"id": 8}},
    ]}

    def layer_report(layer, progress):
        report = _report(remaining=1000, mc_percent=progress)
        report["layer_num"] = layer
        report["total_layer_num"] = 2
        report["ams_mapping"] = [0, 1]
        report["ams"]["tray_exist_bits"] = "3"
        report["ams"]["ams"][0]["tray"].append({
            "id": "1", "tray_type": "PETG", "remain_g": 1000,
            "remain": 100, "tray_uuid": "TAG-B",
        })
        return report

    state = {}
    assert _events(
        plugin_module, state, layer_report(1, 50), desired,
        "2026-09-19T10:00:00+00:00", estimate,
    ) == []
    events = _events(
        plugin_module, state, layer_report(2, 60), desired,
        "2026-09-19T10:05:00+00:00", estimate,
    )
    by_spool = {item["spool_id"]: item for item in events[0]["items"]}
    assert by_spool[7]["used_weight_g"] == pytest.approx(6)
    assert by_spool[8]["used_weight_g"] == pytest.approx(4)
    assert {item["estimate_source"] for item in by_spool.values()} == {"slicer_gcode"}


def test_gcode_layer_curve_does_not_count_retraction_twice(plugin_module):
    gcode = b"""; filament used [g] = 15
M83
; CHANGE_LAYER
G1 E10
G1 E-2
; CHANGE_LAYER
G1 E2
G1 E5
"""

    estimate = plugin_module.parse_bambu_consumption_file(gcode)

    assert estimate["layer_weights"][0] == pytest.approx([8, 15])


def test_switch_from_progress_to_layer_curve_does_not_double_charge(plugin_module):
    desired = {"slots": [{
        "index": 0,
        "usage_route_proof": "proof-a",
        "spool": {"id": 7},
    }]}
    state = {}
    progress_estimate = {"sha256": "job-a", "weights": {0: 10}}
    layer_estimate = {
        **progress_estimate,
        "layer_weights": {0: [4, 10]},
    }

    start = _report(remaining=1000, mc_percent=0)
    start["layer_num"] = 0
    start["total_layer_num"] = 2
    assert _events(
        plugin_module, state, start, desired,
        "2026-09-19T10:00:00+00:00", progress_estimate,
    ) == []

    progress = _report(remaining=1000, mc_percent=50)
    progress["layer_num"] = 1
    progress["total_layer_num"] = 2
    progress_events = _events(
        plugin_module, state, progress, desired,
        "2026-09-19T10:05:00+00:00", progress_estimate,
    )
    assert progress_events[0]["items"][0]["used_weight_g"] == pytest.approx(5)

    assert _events(
        plugin_module, state, progress, desired,
        "2026-09-19T10:06:00+00:00", layer_estimate,
    ) == []

    finished = _report(state="FINISH", remaining=1000, mc_percent=100)
    finished["layer_num"] = 2
    finished["total_layer_num"] = 2
    terminal = _events(
        plugin_module, state, finished, desired,
        "2026-09-19T10:10:00+00:00", layer_estimate,
    )
    assert terminal[0]["items"][0]["used_weight_g"] == pytest.approx(5)


def test_existing_estimate_recovers_unique_layer_curve_from_slice_cache(
    plugin_module, tmp_path, monkeypatch
):
    cache = tmp_path / "slices"
    cache.mkdir()
    two_layers = cache / "two.gcode"
    two_layers.write_bytes(b"""M83
; CHANGE_LAYER
G1 E2
; CHANGE_LAYER
G1 E3
; filament used [g] = 10
""")
    three_layers = cache / "three.gcode"
    three_layers.write_bytes(b"""M83
; CHANGE_LAYER
G1 E1
; CHANGE_LAYER
G1 E1
; CHANGE_LAYER
G1 E1
; filament used [g] = 10
""")
    index = tmp_path / "slices.json"
    index.write_text(json.dumps({
        "two": {"path": str(two_layers), "name": "two.gcode"},
        "three": {"path": str(three_layers), "name": "three.gcode"},
    }), encoding="utf-8")
    monkeypatch.setattr(plugin_module, "_SLICE_CACHE_DIR", str(cache))
    monkeypatch.setattr(plugin_module, "_SLICE_INDEX_FILE", str(index))

    enriched = plugin_module.enrich_bambu_estimate_from_slice_cache(
        {"total_layer_num": 2},
        {"weights": {"0": 10}, "sha256": "archive"},
    )

    assert enriched["layer_source_key"] == "two"
    assert enriched["layer_weights"][0] == pytest.approx([4, 10])


@pytest.mark.parametrize("move_to_native_storage", [False, True])
def test_runtime_retries_identical_outbox_after_lost_ack(
    plugin_module, tmp_path, monkeypatch, move_to_native_storage,
):
    config_file = tmp_path / "bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(config_file))
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    report = _report("FINISH", remaining=990)
    desired = _desired()
    monkeypatch.setattr(plugin_module, "http_get_bridge_json",
                        lambda *_args: (200, json.dumps(desired).encode()))
    monkeypatch.setattr(plugin_module, "read_bambu_consumption_file", lambda *_args: None)
    writes = []
    original_write = plugin_module.write_json_atomic
    monkeypatch.setattr(plugin_module, "write_json_atomic",
                        lambda path, payload, mode=0o600: (writes.append(json.loads(json.dumps(payload))),
                                                            original_write(path, payload, mode=mode))[1])
    posts = []
    monkeypatch.setattr(plugin_module, "http_post_bridge_json",
                        lambda path, token, payload: posts.append(json.loads(json.dumps(payload))) or (503, b"", 0))
    runtime = plugin_module.BambuBridgeRuntime()
    active = _report("RUNNING", remaining=1000)
    runtime._record_usage(config, "instance", active, "2026-09-19T09:59:00+00:00")
    runtime._record_usage(config, "instance", report, "2026-09-19T10:00:00+00:00")
    binding = next(iter(runtime._usage_states))
    if move_to_native_storage:
        monkeypatch.setattr(plugin_module, "fallback_plugin_storage_dir", lambda: str(tmp_path))
        native = tmp_path / "native"
        monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(native / "bambu.json"))
        runtime = plugin_module.BambuBridgeRuntime()
    else:
        runtime._usage_retry_at[binding] = 0
    runtime._record_usage(config, "instance", report, "2026-09-19T10:00:00+00:00")
    assert len(posts) == 2
    # Only the hour of sending is new.
    assert posts[0].pop("sent_at") <= posts[1].pop("sent_at")
    assert posts[0] == posts[1]
    assert posts[0]["sequence"] == 1
    if move_to_native_storage:
        assert (native / "bambu_usage" / (binding + ".json")).is_file()


def test_artifact_read_recovers_from_persisted_permission_denial(
    plugin_module, tmp_path, monkeypatch,
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda *_args: (200, b'{"slots": []}'))
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    observed_at = "2026-09-19T10:00:00+00:00"
    now = 1000
    monkeypatch.setattr(plugin.time, "time", lambda: now)
    calls = []
    granted = False

    def read_artifact(_config, report):
        calls.append(report["task_id"])
        if not granted:
            raise PermissionError("Printer network access denied")
        return {"weights": {"0": 10}, "layer_weights": {"0": [10]}}

    monkeypatch.setattr(plugin, "read_bambu_consumption_file", read_artifact)
    runtime = plugin.BambuBridgeRuntime()
    assert runtime._record_usage(config, "source", _report(), observed_at)
    journal = next((tmp_path / "bambu_usage").glob("*.json"))
    assert json.loads(journal.read_text())["file_permission_denied"] is True

    restarted = plugin.BambuBridgeRuntime()
    report = _report(job="job-2")
    now = 1599
    assert restarted._record_usage(config, "source", report, observed_at)
    assert calls == ["job-1"]

    now = 1600
    assert restarted._record_usage(config, "source", report, observed_at)
    assert calls == ["job-1", "job-2"]

    granted = True
    now = 2199
    assert restarted._record_usage(config, "source", report, observed_at)
    assert calls == ["job-1", "job-2"]

    now = 2200
    assert restarted._record_usage(config, "source", report, observed_at)
    assert calls == ["job-1", "job-2", "job-2"]
    recovered = json.loads(journal.read_text())
    assert "file_permission_denied" not in recovered
    assert recovered["estimate"]["weights"] == {"0": 10}
    assert recovered["next_sequence"] == 1


@pytest.mark.parametrize("rejected", ["snapshot", "usage-batches"])
def test_usage_auth_rejection_preserves_pending_outbox_and_stops_cloud_calls(
    plugin_module, tmp_path, monkeypatch, rejected
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    local = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    config = local["printers"][0]
    source = local["source_instance_id"]
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda *_args: (200, json.dumps(_desired()).encode()))
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda *_args: (503, b"", 0))
    runtime = plugin.BambuBridgeRuntime()
    runtime._record_usage(config, source, _report("RUNNING", remaining=1000), "2026-09-19T09:59:00+00:00")
    runtime._record_usage(config, source, _report("FINISH", remaining=990), "2026-09-19T10:00:00+00:00")
    journal = next((tmp_path / "bambu_usage").glob("*.json"))
    pending = json.loads(journal.read_text())["outbox"]
    assert pending is not None
    calls = []
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda path, _token: (
        calls.append(path) or (401 if rejected == "snapshot" else 200, json.dumps(_desired()).encode())))
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda path, *_args: (
        calls.append(path) or (401, b"", None)))
    restarted = plugin.BambuBridgeRuntime()
    assert restarted._record_usage(config, source, _report("FINISH", remaining=990), "2026-09-19T10:00:00+00:00") is False
    assert json.loads(journal.read_text())["outbox"] == pending
    assert calls == (["/printer-bridge/snapshot"] if rejected == "snapshot" else
                     ["/printer-bridge/snapshot", "/printer-bridge/usage-batches"])
    stored = plugin.load_bambu_config()["printers"][0]
    assert stored == dict(config, bridge_token="")
    calls.clear()
    assert restarted._record_usage(stored, source, _report(), "unused") is False
    assert calls == []


def test_a_colour_that_was_not_printed_yet_is_not_deducted(plugin_module):
    """The second colour starts at layer 100; a print cancelled at layer 40 used none of it."""
    first = [50.0 * (layer + 1) / 100 for layer in range(100)] + [50.0] * 100
    second = [0.0] * 100 + [50.0 * (layer + 1) / 100 for layer in range(100)]
    estimate = {
        "weights": {"0": 50.0, "1": 50.0},
        "layer_weights": {"0": first, "1": second},
        "sha256": "two-colours",
    }
    desired = {"slots": _desired()["slots"] + _desired(8, "proof-b", index=1)["slots"]}
    state, events = {}, []
    for minute, (status, layer) in enumerate(
        [("PREPARE", 0), ("RUNNING", 1), ("RUNNING", 20), ("RUNNING", 40), ("FAILED", 40)]
    ):
        report = _report(status, mc_percent=layer // 2)
        report.update(ams_mapping=[0, 1], layer_num=layer, total_layer_num=200)
        events += _events(
            plugin_module, state, report, desired, f"2026-12-23T10:0{minute}:00+00:00", estimate
        )

    charged = {}
    for item in _items(events):
        charged[item["spool_id"]] = charged.get(item["spool_id"], 0) + item["used_weight_g"]
    assert charged == {7: pytest.approx(20)}


@pytest.mark.parametrize("answer", [
    (404, {"detail": {"code": "ERR_ACCESS_DENIED", "params": {"event_id": "%s"}}}),
    (422, {"detail": [{"loc": ["body", "events", 0, "items", 0, "used_weight_g"]}]}),
])
def test_a_report_the_site_never_takes_does_not_hold_the_next_ones(
    plugin_module, tmp_path, monkeypatch, answer
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    local = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    config, source = local["printers"][0], local["source_instance_id"]
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    monkeypatch.setattr(
        plugin, "http_get_bridge_json", lambda *_args: (200, json.dumps(_desired()).encode())
    )
    delivered = []

    def post(path, _token, payload):
        if not path.endswith("usage-batches"):
            return 200, b"{}", None
        event = payload["events"][0]
        if not refused:
            refused.append(event["event_id"])
            status, body = answer
            return status, json.dumps(body).replace("%s", event["event_id"]).encode(), None
        delivered.append(event["event_id"])
        return 200, json.dumps(
            {"accepted": True, "ack_sequence": payload["sequence"]}
        ).encode(), None

    refused = []
    monkeypatch.setattr(plugin, "http_post_bridge_json", post)
    runtime = plugin.BambuBridgeRuntime()
    minute = 0
    for job in ("first", "second"):
        for status, remaining in (("RUNNING", 1000), ("FINISH", 990), ("FINISH", 990)):
            runtime._record_usage(
                config, source, _report(status, remaining=remaining, job=job),
                f"2026-12-23T10:{minute:02d}:00+00:00",
            )
            minute += 1

    assert len(refused) == 1
    assert len(delivered) == 1 and delivered != refused
    books = json.loads(next((tmp_path / "bambu_usage").glob("*.json")).read_text())
    assert books["outbox"] is None
    assert [item["event"]["event_id"] for item in books["refused"]] == refused


def test_remaining_rebound_does_not_charge_the_same_material_twice(plugin_module):
    state = {}
    for minute, remaining in enumerate([1000, 990, 995, 990]):
        _events(plugin_module, state, _report(remaining=remaining), _desired(),
                f"2026-09-19T10:0{minute}:00+00:00")
    events = _events(plugin_module, state, _report("FINISH", remaining=985), _desired(),
                     "2026-09-19T10:04:00+00:00")
    assert events[0]["items"][0]["used_weight_g"] == 15


def test_replacement_tag_cannot_inherit_the_previous_spool_assignment(plugin_module):
    state = {}
    _events(plugin_module, state, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    replacement = _report(remaining=990)
    replacement["ams"]["ams"][0]["tray"][0]["tray_uuid"] = "TAG-B"
    _events(plugin_module, state, replacement, _desired(), "2026-09-19T10:01:00+00:00")
    replacement["gcode_state"] = "FINISH"
    replacement["ams"]["ams"][0]["tray"][0]["remain_g"] = 980
    events = _events(plugin_module, state, replacement, _desired(),
                     "2026-09-19T10:02:00+00:00")
    assert events[0]["items"] == []


def test_stream_retains_cancel_before_idle_and_only_charges_partial_estimate(plugin_module):
    stream = {}
    for minute, status, progress in [(0, "RUNNING", 40), (1, "RUNNING", 60),
                                     (2, "FAILED", 70), (3, "IDLE", 70)]:
        plugin_module._buffer_bambu_usage_report(
            stream, _report(status, mc_percent=progress),
            f"2026-09-19T10:0{minute}:00+00:00",
        )
    state, events = {}, []
    for observation in stream["usage_reports"]:
        events.extend(plugin_module.capture_bambu_usage(
            state, observation["report"], _desired(),
            {"weights": {"0": 20}, "sha256": "slice"}, observation["observed_at"],
        ))
    assert len(events) == 1
    assert events[0]["outcome"] == "failed"
    assert events[0]["items"][0]["used_weight_g"] == pytest.approx(6)


def test_stream_journal_failure_preserves_unprocessed_reports(plugin_module, monkeypatch):
    runtime = plugin_module.BambuBridgeRuntime()
    config = {"host": "192.168.1.44", "serial": "LAB", "access_code": "code",
              "bridge_token": "token"}
    key = plugin_module._bambu_stream_key(config)
    stream = {"lock": threading.Lock()}
    runtime._streams[key] = stream
    for minute, status in enumerate(["RUNNING", "FAILED", "IDLE"]):
        plugin_module._buffer_bambu_usage_report(
            stream, _report(status), f"2026-09-19T10:0{minute}:00+00:00",
        )
    accepted = []

    def record(_config, _source, report, observed_at):
        if report["gcode_state"] == "FAILED":
            raise OSError("disk unavailable")
        accepted.append(report["gcode_state"])

    monkeypatch.setattr(runtime, "_record_usage", record)
    with pytest.raises(OSError):
        runtime._record_stream_usage(config, "source", _report("IDLE"), "unused")
    assert accepted == ["RUNNING"]
    assert [item["report"]["gcode_state"] for item in stream["usage_reports"]] == ["FAILED", "IDLE"]


def test_stream_queue_overflow_marks_gap_without_inventing_consumption(plugin_module):
    stream = {}
    for index in range(257):
        plugin_module._buffer_bambu_usage_report(
            stream, _report(remaining=1000-index), "2026-09-19T10:00:00+00:00",
        )
    assert len(stream["usage_reports"]) == 1
    assert stream["usage_reports"][0]["report"]["_fh_observation_gap"] is True


@pytest.mark.parametrize("disconnect_raises", [False, True])
def test_stream_reconnect_discards_stale_snapshot_and_preserves_terminal(
    plugin_module, monkeypatch, disconnect_raises,
):
    runtime = plugin_module.BambuBridgeRuntime()
    config = {"host": "192.168.1.44", "serial": "LAB", "access_code": "code",
              "bridge_token": "token"}
    disconnected = threading.Event()
    reconnecting = threading.Event()
    resume = threading.Event()
    send_full = threading.Event()
    full_received = threading.Event()
    send_delta = threading.Event()
    delta_received = threading.Event()
    release = threading.Event()
    calls = []

    def read(_config, *, timeout, on_report):
        calls.append(timeout)
        if len(calls) == 1:
            on_report("LAB", _report("FAILED", remaining=990))
            assert disconnected.wait(2)
            if disconnect_raises:
                raise ConnectionError("LAN stream closed")
            return
        reconnecting.set()
        assert resume.wait(2)
        on_report("LAB", {"nozzle_temper": 220})
        assert send_full.wait(2)
        on_report("LAB", _report("RUNNING", remaining=980))
        full_received.set()
        assert send_delta.wait(2)
        on_report("LAB", {"ams": {"ams": [{"id": "0", "tray": [
            {"id": "0", "remain_g": 975},
        ]}]}})
        delta_received.set()
        assert release.wait(2)

    def backoff(_timeout):
        reconnecting.set()
        return resume.wait(2)

    monkeypatch.setattr(plugin_module, "read_bambu_lan_snapshot", read)
    monkeypatch.setattr(plugin_module, "BAMBU_MQTT_TIMEOUT", 0.1)
    monkeypatch.setattr(runtime._stop, "wait", backoff)
    try:
        assert runtime._stream_observation(config)[1]["gcode_state"] == "FAILED"
        stream = runtime._streams[plugin_module._bambu_stream_key(config)]
        assert [item["report"]["gcode_state"] for item in stream["usage_reports"]] == ["FAILED"]
        disconnected.set()
        assert reconnecting.wait(2)
        with pytest.raises(TimeoutError, match="unavailable"):
            runtime._stream_observation(config)

        resume.set()
        partial = runtime._stream_observation(config)[1]
        assert partial == {"nozzle_temper": 220, "_fh_feed_ready": False}
        assert [item["report"].get("gcode_state") for item in stream["usage_reports"]] == [
            "FAILED", None,
        ]
        assert stream["usage_reports"][1]["report"]["_fh_observation_gap"] is True
        assert "_fh_observation_gap" not in partial

        send_full.set()
        assert full_received.wait(2)
        fresh = runtime._stream_observation(config)[1]
        assert fresh["gcode_state"] == "RUNNING"
        assert fresh["nozzle_temper"] == 220
        assert "_fh_observation_gap" not in fresh
        assert "_fh_observation_gap" not in stream["usage_reports"][2]["report"]

        send_delta.set()
        assert delta_received.wait(2)
        updated = runtime._stream_observation(config)[1]
        assert updated["gcode_state"] == "RUNNING"
        assert updated["nozzle_temper"] == 220
        assert updated["ams"]["ams"][0]["tray"][0]["remain_g"] == 975
        assert updated["ams"]["ams"][0]["tray"][0]["tray_uuid"] == "TAG-A"
        assert stream["usage_reports"][0]["report"]["gcode_state"] == "FAILED"
    finally:
        disconnected.set()
        resume.set()
        send_full.set()
        send_delta.set()
        release.set()
        runtime.stop()
        stream = runtime._streams.get(plugin_module._bambu_stream_key(config))
        if stream is not None:
            stream["thread"].join(2)
            assert not stream["thread"].is_alive()


def test_first_post_gap_sensor_reading_starts_a_new_baseline(
    plugin_module, tmp_path, monkeypatch,
):
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin_module, "read_bambu_consumption_file", lambda *_args: None)
    monkeypatch.setattr(plugin_module, "http_get_bridge_json", lambda *_args: (
        200, json.dumps(_desired()).encode(),
    ))
    uploads = []

    def post(_path, _token, payload):
        uploads.extend(payload["events"])
        return 200, json.dumps({"accepted": True, "ack_sequence": payload["sequence"]}).encode(), None

    monkeypatch.setattr(plugin_module, "http_post_bridge_json", post)
    runtime = plugin_module.BambuBridgeRuntime()
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    assert runtime._record_usage(config, "source", _report(remaining=1000),
                                 "2026-09-19T10:00:00+00:00") is True
    resumed = _report(remaining=950)
    resumed["_fh_observation_gap"] = True
    assert runtime._record_usage(config, "source", resumed,
                                 "2026-09-19T10:02:00+00:00") is True
    assert runtime._record_usage(config, "source", _report("FINISH", remaining=940),
                                 "2026-09-19T10:03:00+00:00") is True
    assert len(uploads) == 1
    assert uploads[0]["outcome"] == "completed"
    assert uploads[0]["items"][0]["used_weight_g"] == pytest.approx(10)


def test_serial_discovery_keeps_original_stream_and_binding_isolation(plugin_module, monkeypatch):
    runtime = plugin_module.BambuBridgeRuntime()
    original = {"host": "192.168.1.44", "serial": "", "bridge_token": "token",
                "physical_printer_id": 1, "material_system_id": 2}
    discovered = {**original, "serial": "LAB"}
    stream = {"lock": threading.Lock()}
    runtime._streams[plugin_module._bambu_stream_key(original)] = stream
    plugin_module._buffer_bambu_usage_report(stream, _report("FAILED"), "2026-09-19T10:00:00+00:00")
    processed = []
    monkeypatch.setattr(runtime, "_record_usage", lambda config, source, report, observed_at:
                        processed.append(report["gcode_state"]))
    runtime._record_stream_usage(discovered, "source", _report("IDLE"), "unused",
                                 stream_config=original)
    assert processed == ["FAILED"]
    assert stream["usage_reports"] == []
    assert plugin_module._bambu_stream_key(original) != plugin_module._bambu_stream_key(
        {**original, "material_system_id": 3}
    )


@pytest.mark.parametrize("changed_route", [False, True])
def test_desired_outage_defers_observation_and_rechecks_route_after_restart(
    plugin_module, tmp_path, monkeypatch, changed_route,
):
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin_module, "read_bambu_consumption_file", lambda *_: None)
    desired = _desired()
    status = 200
    monkeypatch.setattr(plugin_module, "http_get_bridge_json",
                        lambda *_: (status, json.dumps(desired).encode()))
    uploads = []
    monkeypatch.setattr(plugin_module, "http_post_bridge_json", lambda path, token, payload:
                        (uploads.append(payload) or 200,
                         json.dumps({"accepted": True, "ack_sequence": payload["sequence"]}).encode(), None))
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    runtime = plugin_module.BambuBridgeRuntime()
    assert runtime._record_usage(config, "source", _report(remaining=1000),
                                  "2026-09-19T10:00:00+00:00") is True
    stream = {"lock": threading.Lock()}
    runtime._streams[plugin_module._bambu_stream_key(config)] = stream
    terminal = _report("FINISH", remaining=990)
    plugin_module._buffer_bambu_usage_report(stream, terminal, "2026-09-19T10:02:00+00:00")
    status = 503
    runtime._record_stream_usage(config, "source", terminal, "unused")
    assert len(stream["usage_reports"]) == 1
    assert not uploads
    status = 200
    if changed_route:
        desired = _desired(spool_id=8, proof="new-proof")
    restarted = plugin_module.BambuBridgeRuntime()
    assert restarted._record_usage(config, "source", terminal,
                                    "2026-09-19T10:02:00+00:00") is True
    items = uploads[0]["events"][0]["items"]
    if changed_route:
        assert items == []
    else:
        assert items[0]["used_weight_g"] == 10
        assert items[0]["spool_id"] == 7


def test_runtime_keeps_usage_pending_when_journal_is_unavailable(
    plugin_module, tmp_path, monkeypatch,
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin, "http_get_bridge_json",
                        lambda *_args: (200, b'{"slots": []}'))
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    runtime = plugin.BambuBridgeRuntime()
    stream = {"lock": threading.Lock()}
    runtime._streams[plugin._bambu_stream_key(config)] = stream
    report = _report()
    plugin._buffer_bambu_usage_report(stream, report, "2026-09-19T10:00:00+00:00")
    log = []
    monkeypatch.setattr(plugin, "fh_log", log.append)
    original_write = plugin.write_json_atomic
    writable = False

    def save(path, payload, mode=None):
        if not writable:
            raise FileNotFoundError(2, "private printer details", path)
        original_write(path, payload, mode=mode)

    monkeypatch.setattr(plugin, "write_json_atomic", save)
    for _ in range(3):
        runtime._record_stream_usage(config, "source", report, "unused")
    assert len(stream["usage_reports"]) == 1
    assert not runtime._usage_states
    assert len([line for line in log if "journal write" in line]) == 1
    assert "FileNotFoundError" in " ".join(log)
    assert "private printer details" not in " ".join(log)
    assert str(tmp_path) not in " ".join(log)

    writable = True
    runtime._record_stream_usage(config, "source", report, "unused")
    assert not stream["usage_reports"]
    assert list((tmp_path / "bambu_usage").glob("*.json"))


def test_runtime_retries_same_batch_when_journal_ack_write_fails(
    plugin_module, tmp_path, monkeypatch,
):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin, "http_get_bridge_json",
                        lambda *_args: (200, json.dumps(_desired()).encode()))
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    uploads = []

    def post(_path, _token, payload):
        uploads.append(payload)
        return 200, b'{"accepted": true, "ack_sequence": 1}', None

    monkeypatch.setattr(plugin, "http_post_bridge_json", post)
    log = []
    monkeypatch.setattr(plugin, "fh_log", log.append)
    original_write = plugin.write_json_atomic
    ack_writable = False

    def save(path, payload, mode=None):
        if payload["next_sequence"] == 2 and not ack_writable:
            raise FileNotFoundError(2, "private path", path)
        original_write(path, payload, mode=mode)

    monkeypatch.setattr(plugin, "write_json_atomic", save)
    config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"}
    runtime = plugin.BambuBridgeRuntime()
    runtime._record_usage(config, "source", _report(remaining=1000), "2026-09-19T10:00:00+00:00")
    terminal = _report("FINISH", remaining=990)
    for _ in range(3):
        assert runtime._record_usage(config, "source", terminal, "2026-09-19T10:02:00+00:00")
    journal = next((tmp_path / "bambu_usage").glob("*.json"))
    assert all(payload.pop("sent_at") for payload in uploads)
    assert json.loads(journal.read_text())["outbox"] == uploads[0]
    assert len(uploads) == 3 and all(payload == uploads[0] for payload in uploads)
    assert len([line for line in log if "journal ack" in line]) == 1

    ack_writable = True
    runtime._record_usage(config, "source", terminal, "2026-09-19T10:02:00+00:00")
    committed = json.loads(journal.read_text())
    assert committed["outbox"] is None
    assert committed["next_sequence"] == 2


@pytest.fixture
def books(plugin_module, tmp_path, monkeypatch):
    """A runtime whose journal lives in a temporary folder and whose site answers as told."""
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin_module, "http_get_bridge_json",
                        lambda *_args: (200, json.dumps(_desired()).encode()))
    monkeypatch.setattr(plugin_module, "read_bambu_consumption_file", lambda *_args: None)
    site = {"answer": None, "posts": []}

    def post(_path, token, payload):
        site["posts"].append((token, json.loads(json.dumps(payload))))
        if site["answer"] is not None:
            return site["answer"]
        return 200, json.dumps({"accepted": True, "ack_sequence": payload["sequence"]}).encode(), 0

    monkeypatch.setattr(plugin_module, "http_post_bridge_json", post)

    def print_job(token, job, runtime=None):
        """One job seen running and finished through the link with this token."""
        runtime = runtime or plugin_module.BambuBridgeRuntime()
        config = {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": token}
        for state, remaining, minute in (("RUNNING", 1000, 0), ("FINISH", 990, 5)):
            runtime._record_usage(
                config, "instance", _report(state, remaining=remaining, job=job),
                "2026-09-19T10:%02d:00+00:00" % minute,
            )
        return runtime

    return site, print_job, tmp_path / "bambu_usage"


def test_linking_the_printer_again_goes_on_with_the_same_books(books):
    site, print_job, _folder = books

    print_job("first-link", "job-1")
    # "Change connection" pairs again: a new token for the same printer card,
    # while the server keeps numbering this connection's batches.
    print_job("second-link", "job-2")

    assert [(token, payload["sequence"]) for token, payload in site["posts"]] == [
        ("first-link", 1), ("second-link", 2),
    ]


def test_books_written_under_the_token_are_taken_over(books, plugin_module):
    site, print_job, folder = books
    # What an earlier plugin version left behind for the current link.
    old_name = plugin_module.hashlib.sha256(
        json.dumps([3, 5, "instance", "token"]).encode()
    ).hexdigest()
    folder.mkdir()
    (folder / (old_name + ".json")).write_text(
        json.dumps({"version": 1, "next_sequence": 7, "events": []}), encoding="utf-8"
    )

    print_job("token", "job-1")

    assert [payload["sequence"] for _token, payload in site["posts"]] == [7]


@pytest.mark.parametrize("code", [
    "ERR_PRINTER_BRIDGE_BATCH_CONFLICT", "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER",
])
def test_books_refused_for_their_number_go_on_from_the_servers(books, code):
    site, print_job, _folder = books
    # These books start at 1, but the server has already counted four batches
    # of this connection: the state a re-linked printer was left in before.
    site["answer"] = (409, json.dumps({
        "detail": {"code": code, "params": {"expected_sequence": 5}},
    }).encode(), 0)
    runtime = print_job("token", "job-1")
    site["answer"] = None
    runtime._usage_retry_at.clear()

    runtime._record_usage(
        {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"},
        "instance", _report("FINISH", remaining=990), "2026-09-19T10:06:00+00:00",
    )

    (_t1, refused), (_t2, accepted) = site["posts"]
    assert (refused["sequence"], accepted["sequence"]) == (1, 5)
    # The same events under the server's number: nothing is counted twice.
    assert accepted["events"] == refused["events"]


def test_prints_queued_while_the_site_was_away_all_arrive(books):
    site, print_job, folder = books
    site["answer"] = (503, b"", 0)
    runtime = print_job("token", "job-0")
    for number in range(1, 40):
        runtime = print_job("token", "job-%d" % number, runtime)

    site["answer"] = None
    site["posts"].clear()
    for _ in range(4):
        runtime._usage_retry_at.clear()
        runtime._record_usage(
            {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"},
            "instance", _report("FINISH", remaining=990, job="job-39"),
            "2026-09-19T10:06:00+00:00",
        )

    # A batch takes 32 events; what did not fit goes with the next one.
    delivered = [event["event_id"] for _token, payload in site["posts"] for event in payload["events"]]
    assert [len(payload["events"]) for _token, payload in site["posts"]] == [1, 32, 7]
    assert len(set(delivered)) == 40
    stored = json.loads(next(folder.glob("*.json")).read_text())
    assert (stored["outbox"], stored["events"]) == (None, [])


def test_an_answer_about_another_batch_does_not_close_this_one(books):
    site, print_job, folder = books
    site["answer"] = (200, b'{"accepted": true, "ack_sequence": 99}', 0)
    runtime = print_job("token", "job-1")
    stored = json.loads(next(folder.glob("*.json")).read_text())
    assert (stored["outbox"]["sequence"], stored["next_sequence"]) == (1, 1)

    site["answer"] = None
    runtime._usage_retry_at.clear()
    runtime._record_usage(
        {"physical_printer_id": 3, "material_system_id": 5, "bridge_token": "token"},
        "instance", _report("FINISH", remaining=990), "2026-09-19T10:06:00+00:00",
    )

    (_t1, first), (_t2, repeated) = site["posts"]
    assert repeated["events"] == first["events"]
    assert json.loads(next(folder.glob("*.json")).read_text())["outbox"] is None


def test_a_finished_print_is_charged_whole_when_its_last_layers_were_not_seen(plugin_module):
    # The printer said FINISH right after layer 12 of 20: the rest was printed too.
    estimate = {
        "weights": {"0": 100.0}, "sha256": "file",
        "layer_weights": {"0": [5.0 * layer for layer in range(1, 21)]},
    }
    state, events = {}, []
    for minute, (status, layer) in enumerate([("PREPARE", 0), ("RUNNING", 12), ("FINISH", 12)]):
        report = _report(status, mc_percent=layer * 5)
        report.update(ams_mapping=[0], layer_num=layer, total_layer_num=20)
        events += _events(plugin_module, state, report, _desired(),
                          "2026-12-23T10:%02d:00+00:00" % minute, estimate)

    assert sum(item["used_weight_g"] for item in _items(events)) == pytest.approx(100)


def test_a_colour_from_a_single_spool_unit_is_charged_to_the_spool_in_it(plugin_module):
    # A job names the slots of AMS HT units 16, 17…; the printer itself calls the same units 128, 129….
    estimate = {"weights": {"0": 40.0, "1": 60.0}, "sha256": "file"}
    desired = {"slots": _desired()["slots"] + _desired(8, "proof-ht", index=129)["slots"]}
    state, events = {}, []
    for minute, percent in enumerate((0, 100)):
        report = _report("FINISH" if percent == 100 else "RUNNING", mc_percent=percent)
        report["ams_mapping"] = [0, 17]
        events += _events(plugin_module, state, report, desired,
                          "2026-12-23T10:%02d:00+00:00" % minute, estimate)

    charged = {item["spool_id"]: item["used_weight_g"] for item in _items(events)}
    assert charged == {7: pytest.approx(40), 8: pytest.approx(60)}


def test_slicer_estimate_resumes_across_a_gap_but_sensor_reading_does_not(plugin_module):
    """A lost connection in mid-print must not lose the grams printed meanwhile."""
    estimate = {"weights": {"0": 100}, "sha256": "slice"}
    state = {}
    _events(plugin_module, state, _report(mc_percent=10), _desired(),
            "2026-09-19T10:00:00+00:00", estimate)
    plugin_module._bambu_keep_gap_safe_baselines(state["tracker"])
    events = _events(plugin_module, state, _report("FINISH", mc_percent=100), _desired(),
                     "2026-09-19T12:00:00+00:00", estimate)
    assert events[0]["items"][0]["used_weight_g"] == pytest.approx(90)
    assert "skipped" not in events[0]

    sensor = {}
    _events(plugin_module, sensor, _report(remaining=1000), _desired(),
            "2026-09-19T10:00:00+00:00")
    plugin_module._bambu_keep_gap_safe_baselines(sensor["tracker"])
    events = _events(plugin_module, sensor, _report("FINISH", remaining=900), _desired(),
                     "2026-09-19T12:00:00+00:00")
    assert events[0]["items"] == []


@pytest.mark.parametrize("desired, estimate, denied, expected", [
    ({"slots": []}, None, False, [{"reason": "no_spool_assigned"}]),
    # The slicer's figure goes along, so the spool can be named afterwards.
    ({"slots": []}, {"weights": {"0": 20}, "sha256": "s"}, False,
     [{"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 20.0}]),
    (_desired(index=1), {"weights": {"0": 20}, "sha256": "s"}, False,
     [{"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 20.0}]),
    (_desired(index=1), None, False, [{"reason": "print_file_unavailable"}]),
    (_desired(index=1), None, True, [{"reason": "print_file_access_denied"}]),
])
def test_job_that_charged_nothing_says_why(plugin_module, desired, estimate, denied, expected):
    state = {"file_permission_denied": True} if denied else {}
    _events(plugin_module, state, _report(mc_percent=10), desired,
            "2026-09-19T10:00:00+00:00", estimate)
    events = _events(plugin_module, state, _report("FINISH", mc_percent=100), desired,
                     "2026-09-19T10:30:00+00:00", estimate)
    assert events[0]["items"] == []
    assert events[0]["skipped"] == expected


def test_a_spool_chosen_and_taken_away_in_mid_print_loses_no_gram(plugin_module):
    """What was charged and what was not add up to the job, whoever chose what when."""
    estimate = {"weights": {"0": 100}, "sha256": "slice"}
    state, events = {}, []
    empty = {"slots": []}
    for minute, (percent, desired) in enumerate([
        (10, empty), (20, empty), (30, _desired()), (50, _desired()), (60, empty), (70, empty),
        (80, _desired()),
    ]):
        events += _events(plugin_module, state, _report(mc_percent=percent), desired,
                          "2026-09-19T10:%02d:00+00:00" % minute, estimate)
    events += _events(plugin_module, state, _report("FINISH", mc_percent=100), _desired(),
                      "2026-09-19T10:30:00+00:00", estimate)

    charged = sum(item["used_weight_g"] for event in events for item in event["items"])
    assert charged == pytest.approx(20 + 20)
    assert events[-1]["skipped"] == [
        {"reason": "slot_without_spool", "slot_index": 0, "used_weight_g": 60.0}
    ]


def _kept_slice(plugin_module, tmp_path, monkeypatch, layers=3):
    """One sliced G-code kept by the plugin: 12 g of filament 0 over `layers` layers."""
    monkeypatch.setattr(plugin_module, "_SLICE_INDEX_FILE", str(tmp_path / "slices.json"))
    monkeypatch.setattr(plugin_module, "_SLICE_CACHE_DIR", str(tmp_path / "slices"))
    lines = ["M83"]
    for layer in range(layers):
        lines += ["; CHANGE_LAYER", "G1 X%d E1" % (layer + 1)]
    lines += ["; filament used [g] = 12.00", ""]
    source = tmp_path / "plate_1.gcode"
    source.write_text("\n".join(lines), encoding="utf-8")
    return plugin_module._remember_slice_path(str(source))


def test_job_sent_from_orca_is_counted_from_the_kept_slice(plugin_module, tmp_path, monkeypatch):
    """The printer's file can be unreadable; a job this OrcaSlicer sent still has its weights."""
    key = _kept_slice(plugin_module, tmp_path, monkeypatch)
    assert plugin_module.remember_sent_print("Bracket", "01P00A000000001", now=1000.0)
    config = {"serial": "01P00A000000001"}
    report = {"subtask_name": "Bracket", "gcode_file": "Bracket.gcode.3mf", "total_layer_num": 3}

    estimate = plugin_module.bambu_estimate_from_sent_print(config, report, now=1600.0)
    assert estimate["weights"] == {0: pytest.approx(12.0)}
    assert estimate["layer_source_key"] == key
    assert estimate["layer_weights"][0][-1] == pytest.approx(12.0)

    # Anything that makes the match uncertain leaves the job uncounted.
    assert plugin_module.bambu_estimate_from_sent_print(
        config, {**report, "total_layer_num": 4}, now=1600.0) is None
    assert plugin_module.bambu_estimate_from_sent_print(
        config, {**report, "subtask_name": "Other", "gcode_file": "Other.3mf"}, now=1600.0) is None
    assert plugin_module.bambu_estimate_from_sent_print(
        {"serial": "01P00A000000002"}, report, now=1600.0) is None
    assert plugin_module.bambu_estimate_from_sent_print(
        config, report, now=1000.0 + 4 * 24 * 3600) is None


def test_a_job_sliced_again_before_it_was_sent_is_counted_from_the_newest_slice(
    plugin_module, tmp_path, monkeypatch
):
    """OrcaSlicer keeps every slice now; the host sends the one it made last."""
    _kept_slice(plugin_module, tmp_path, monkeypatch)
    newer = tmp_path / "plate_1_again.gcode"
    newer.write_text(
        "M83\n" + "; CHANGE_LAYER\nG1 X1 E1\n" * 3 + "; filament used [g] = 15.00\n",
        encoding="utf-8",
    )
    key = plugin_module._remember_slice_path(str(newer))
    assert plugin_module.remember_sent_print("Bracket", "01P00A000000001", now=1000.0)
    report = {"subtask_name": "Bracket", "gcode_file": "Bracket.gcode.3mf", "total_layer_num": 3}

    estimate = plugin_module.bambu_estimate_from_sent_print(
        {"serial": "01P00A000000001"}, report, now=1600.0
    )
    assert estimate["weights"] == {0: pytest.approx(15.0)}
    assert estimate["layer_source_key"] == key


def test_host_print_events_note_the_job_and_never_raise(plugin_module, tmp_path, monkeypatch):
    _kept_slice(plugin_module, tmp_path, monkeypatch)
    sent = object()
    monkeypatch.setattr(plugin_module, "_PRINT_SENT_EVENTS", frozenset({sent}))
    woken = []
    monkeypatch.setattr(plugin_module, "hurry_usage_watchers", lambda: woken.append(True))

    class Context:
        name = "Bracket.3mf"
        device_id = "01P00A000000001"

    plugin_module.note_host_print_event(sent, Context())
    assert plugin_module._load_sent_prints()[0]["name"] == "Bracket"
    assert woken == [True]

    monkeypatch.setattr(plugin_module, "hurry_usage_watchers", lambda: 1 / 0)
    plugin_module.note_host_print_event(object(), Context())


def test_job_seen_at_its_start_and_next_at_its_end_is_charged_in_full(plugin_module):
    """The first reading counts by percent, the last by layers; the rest must not vanish."""
    estimate = {"weights": {"0": 9}, "layer_weights": {"0": [3, 6, 9]}, "sha256": "slice"}
    state = {}
    start = _report(mc_percent=0)
    start["layer_num"] = 0
    _events(plugin_module, state, start, _desired(), "2026-09-19T10:00:00+00:00", estimate)
    finish = _report("FINISH", mc_percent=100)
    finish["layer_num"] = 3
    events = _events(plugin_module, state, finish, _desired(),
                     "2026-09-19T12:00:00+00:00", estimate)
    assert events[0]["outcome"] == "completed"
    assert events[0]["items"][0]["used_weight_g"] == pytest.approx(9)


def test_a_printer_orcaslicer_refused_is_asked_again_rarely_and_at_once_when_the_person_acts(
    plugin_module, monkeypatch,
):
    # Every connection attempt can put one more OrcaSlicer question on screen
    # while the first is still unanswered.
    assert [plugin_module.bambu_stream_retry_wait(denied, denied) for denied in (1, 2, 3, 9)] == [
        90.0, 300.0, 1800.0, 1800.0,
    ]
    assert [plugin_module.bambu_stream_retry_wait(0, failures) for failures in (1, 2, 5, 9)] == [
        5.0, 10.0, 60.0, 60.0,
    ]

    runtime = plugin_module.BambuBridgeRuntime()
    config = {"host": "192.168.1.44", "serial": "LAB", "access_code": "code",
              "bridge_token": "token"}
    errors = [PermissionError("denied"), PermissionError("denied"), ConnectionError("closed")]
    asked, waits, messages = [], [], []
    third_wait = threading.Event()
    connected_again = threading.Event()

    def read(_config, *, timeout, on_report):
        asked.append(timeout)
        if errors:
            raise errors.pop(0)
        connected_again.set()
        assert runtime._stop.wait(2)

    def wait_for(denied, failures):
        waits.append((denied, failures))
        if len(waits) == 3:
            third_wait.set()
            return 3600.0
        return 0.0

    monkeypatch.setattr(plugin_module, "read_bambu_lan_snapshot", read)
    monkeypatch.setattr(plugin_module, "bambu_stream_retry_wait", wait_for)
    monkeypatch.setattr(plugin_module, "BAMBU_MQTT_TIMEOUT", 0.1)
    monkeypatch.setattr(plugin_module, "fh_log", messages.append)
    try:
        with pytest.raises(TimeoutError, match="unavailable"):
            runtime._stream_observation(config)
        assert third_wait.wait(2)
        # Two refusals in a row, then a printer that merely did not answer.
        assert waits == [(1, 1), (2, 2), (0, 3)]
        assert "bambu_lan_host_permission" in messages
        # OrcaSlicer's refusal is not reported as a rejected access code.
        assert "bambu_lan_auth_rejected" not in messages
        assert len(asked) == 3 and not connected_again.is_set()

        # The person acts on a printer: the hour-long wait ends now.
        monkeypatch.setattr(runtime, "start", lambda: None)
        runtime.wake(person_acted=True)
        assert connected_again.wait(2)
    finally:
        runtime._stop.set()


def test_a_binding_follows_its_merged_card_and_keeps_its_books(plugin_module, tmp_path, monkeypatch):
    """Two cards of one printer were merged on the site; this OrcaSlicer's was dropped.

    The server answers the bridge token with the kept card. The local binding
    must move there, and the usage books must continue their numbering: books
    started again from batch one would be refused, and a lost outbox would
    lose the print.
    """
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    local = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_kept")
    config = local["printers"][0]
    source = local["source_instance_id"]
    monkeypatch.setattr(plugin, "read_bambu_consumption_file", lambda *_args: None)
    desired = _desired()
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda *_args: (200, json.dumps(desired).encode()))
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda *_args: (503, b"", 0))
    runtime = plugin.BambuBridgeRuntime()
    runtime._record_usage(config, source, _report("RUNNING", remaining=1000), "2026-09-19T09:59:00+00:00")
    runtime._record_usage(config, source, _report("FINISH", remaining=990), "2026-09-19T10:00:00+00:00")
    pending = json.loads(next((tmp_path / "bambu_usage").glob("*.json")).read_text())["outbox"]
    assert pending["sequence"] == 1

    desired.update(physical_printer_id=9, material_system_id=11)
    runtime._usage_retry_at.clear()
    runtime._record_usage(config, source, _report("FINISH", remaining=990), "2026-09-19T10:00:00+00:00")
    stored = plugin.load_bambu_config()["printers"][0]
    assert (stored["physical_printer_id"], stored["material_system_id"], stored["moved_from"]) == (9, 11, [3, 5])
    assert stored["bridge_token"] == "fhpb_kept" and stored["host"] == "printer.local"

    posts = []
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda path, token, payload: (
        posts.append(json.loads(json.dumps(payload))),
        (200, json.dumps({"accepted": True, "ack_sequence": payload["sequence"]}).encode(), 0),
    )[1])
    restarted = plugin.BambuBridgeRuntime()
    restarted._record_usage(stored, source, _report("FINISH", remaining=990), "2026-09-19T10:00:00+00:00")
    assert posts[0].pop("sent_at") and posts == [pending]
    moved = plugin.hashlib.sha256(json.dumps([9, 11, source]).encode()).hexdigest()
    books = json.loads((tmp_path / "bambu_usage" / (moved + ".json")).read_text())
    assert books["outbox"] is None and books["next_sequence"] == 2


def test_a_move_onto_a_card_another_binding_holds_is_left_to_the_person(plugin_module, tmp_path, monkeypatch):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    plugin.configure_bambu_bridge(9, 11, "kept.local", "secret", "SERIAL-1", "fhpb_kept")
    local = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    config = next(item for item in local["printers"] if item["physical_printer_id"] == 3)

    assert plugin.adopt_bambu_bridge_move(dict(config), {"physical_printer_id": 9, "material_system_id": 11}) is False
    assert sorted(item["physical_printer_id"] for item in plugin.load_bambu_config()["printers"]) == [3, 9]
