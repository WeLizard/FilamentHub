"""Flashforge printers linked through OrcaSlicer's own connection settings."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from .filamenthub_plugin_test_support import PLUGIN_ROOT, set_host_attr

# One fixture and one expected reading are shared with FH Edge, which reads the
# same printer API with its own code.
EDGE_FIXTURES = PLUGIN_ROOT.parent / "edge-agent" / "tests" / "fixtures" / "flashforge"
DISCOVERY_KEY = "ab" * 32
SERIAL = "SNMQRB9400123"
CHECK_CODE = "a1b2c3d4"


def _detail():
    return json.loads((EDGE_FIXTURES / "detail_printing.json").read_text(encoding="utf-8"))["detail"]


def _connection(label="Creator 5 Pro 0.4", serial=SERIAL, check_code=CHECK_CODE):
    return {"label": label, "host": "192.168.1.40", "serial": serial, "check_code": check_code}


@pytest.fixture
def bridge(plugin_module, monkeypatch, tmp_path):
    """The plugin with its private storage, the printer and the site faked."""
    plugin = plugin_module
    calls = SimpleNamespace(
        paired=[], posted=[], revoked=[], reads=[], pair_ids=(7, 9), found={}, searches=0,
    )
    monkeypatch.setattr(plugin, "FLASHFORGE_CONFIG_FILE", str(tmp_path / ".fh_flashforge.json"))
    monkeypatch.setattr(plugin, "_FLASHFORGE_DISCOVERY", {"found": {}, "at": None})

    def search(duration=None):
        calls.searches += 1
        plugin._remember_flashforge_answers(dict(calls.found))
        return [], True

    # The person's printer search hears only what a test says is on the network.
    monkeypatch.setattr(plugin, "discover_lan_printers", search)
    monkeypatch.setattr(plugin, "plugin_source_instance_id", lambda: "desktop-source-instance")

    def read(connection):
        calls.reads.append(connection)
        return _detail(), None

    def pair(path, token, payload):
        calls.paired.append((path, token, payload))
        return 200, json.dumps({
            "bridge_token": "fhpb_" + "t" * 40,
            "physical_printer_id": calls.pair_ids[0],
            "material_system_id": calls.pair_ids[1],
            "printer_discovery_key": DISCOVERY_KEY,
        }).encode("utf-8")

    def post(path, token, payload):
        calls.posted.append((path, token, payload))
        return calls.__dict__.get("post_status", 200), calls.__dict__.get("post_body", b"{}"), None

    monkeypatch.setattr(plugin, "read_flashforge_detail", read)
    monkeypatch.setattr(plugin, "http_post_json", pair)
    monkeypatch.setattr(plugin, "http_post_bridge_json", post)
    monkeypatch.setattr(plugin, "revoke_fresh_bridge_token", calls.revoked.append)
    monkeypatch.setattr(
        plugin, "http_delete_bridge", lambda _path, token: calls.revoked.append(token) or 204
    )
    return plugin, calls, Path(plugin.FLASHFORGE_CONFIG_FILE)


def test_snapshot_matches_the_reading_shared_with_edge(plugin_module):
    expected = json.loads(
        (EDGE_FIXTURES / "detail_printing.expected.json").read_text(encoding="utf-8")
    )
    binding = {"material_system_id": 9, "device_identity": {"kind": "flashforge_serial", "token": "0" * 64}}

    snapshot = plugin_module.build_flashforge_bridge_snapshot(binding, "source", _detail())

    assert {key: snapshot[key] for key in expected} == expected
    assert (snapshot["provider"], snapshot["transport"]) == ("flashforge", "orca_plugin_lan")
    # The fixture is a Creator 5 Pro: it has a station whose slots can be set.
    assert snapshot["capabilities"] == ["read", "presence", "consumption", "write"]


def test_connections_come_from_orcas_flashforge_printer_presets(plugin_module, monkeypatch):
    def preset(name, user, **config):
        return SimpleNamespace(
            name=name, is_user=lambda: user, config_value=lambda key: config.get(key)
        )

    presets = [
        preset("Creator 5 Pro 0.4", True, host_type="flashforge", print_host="http://192.168.1.40:8898",
               flashforge_serial_number=" snmqrb9400123 ", printhost_apikey=CHECK_CODE),
        preset("Voron", True, host_type="moonraker", print_host="192.168.1.50",
               printhost_apikey="moonraker-key"),
        preset("Flashforge stock", False, host_type="flashforge", print_host="192.168.1.41"),
        # OrcaSlicer's own AD5X profile comes with the Octo/Klipper type.
        preset("AD5X 0.4", True, host_type="octoprint", print_host="192.168.1.42",
               printer_model="Flashforge AD5X"),
        # An older Flashforge that has no LAN API.
        preset("Adventurer 3", True, host_type="octoprint", print_host="192.168.1.43",
               printer_model="Flashforge Adventurer 3 Series"),
    ]
    printers = SimpleNamespace(size=lambda: len(presets), preset=lambda index: presets[index])
    set_host_attr(
        monkeypatch, plugin_module.orca.host, "preset_bundle",
        lambda: SimpleNamespace(printers=printers),
    )

    assert plugin_module._snapshot_local_flashforge_connections() == [
        {"label": "Creator 5 Pro 0.4", "host": "192.168.1.40", "route": "known",
         "serial": SERIAL, "check_code": CHECK_CODE},
        {"label": "AD5X 0.4", "host": "192.168.1.42", "route": "probe",
         "serial": "", "check_code": ""},
    ]


def test_linking_pairs_the_printer_and_keeps_its_credentials_out_of_storage(bridge):
    plugin, calls, store = bridge

    result = plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [_connection()])

    assert result == {"ok": True, "code": "ok"}
    _path, _token, pairing = calls.paired[0]
    assert (pairing["provider"], pairing["transport"]) == ("flashforge", "orca_plugin_lan")
    assert pairing["capabilities"] == ["read", "presence", "consumption", "write"]
    # The same account-scoped evidence FH Edge computes for this serial number.
    evidence = hmac.new(
        bytes.fromhex(DISCOVERY_KEY),
        ("device\0flashforge_serial\0" + SERIAL).encode(),
        hashlib.sha256,
    ).hexdigest()
    path, token, snapshot = calls.posted[0]
    assert path == "/printer-bridge/snapshot" and token.startswith("fhpb_")
    assert snapshot["device_identity"] == {"kind": "flashforge_serial", "token": evidence}
    stored = store.read_text(encoding="utf-8")
    assert CHECK_CODE not in stored and "192.168.1.40" not in stored
    # Neither the serial number nor the check code is sent to FilamentHub.
    sent = json.dumps([pairing, snapshot])
    assert SERIAL not in sent and CHECK_CODE not in sent


def test_linking_asks_which_printer_before_using_the_one_time_code(bridge):
    plugin, calls, store = bridge
    connections = [_connection(), _connection("AD5X", serial="SNADXA0000042")]

    result = plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", connections)

    assert result["code"] == "choose"
    assert [item["label"] for item in result["candidates"]] == ["Creator 5 Pro 0.4", "AD5X"]
    assert not calls.reads and not calls.paired and not store.exists()

    chosen = result["candidates"][1]["connectionRef"]
    assert plugin.configure_flashforge_bridge(
        7, 9, "FH-ABCDE-12345", chosen, connections
    ) == {"ok": True, "code": "ok"}
    assert calls.reads[0]["serial"] == "SNADXA0000042"


def test_linking_stops_before_pairing_when_nothing_tells_the_credentials(bridge):
    plugin, calls, _store = bridge

    # Only the person knows the check code: the page asks for it.
    assert plugin.configure_flashforge_bridge(
        7, 9, "FH-ABCDE-12345", "", [_connection(check_code="")]
    ) == {"ok": False, "code": "check_code"}
    # The printer did not answer the search, and the profile has no serial number.
    assert plugin.configure_flashforge_bridge(
        7, 9, "FH-ABCDE-12345", "", [_connection(serial="")]
    ) == {"ok": False, "code": "serial"}
    assert plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", []) == {
        "ok": False, "code": "notFound",
    }
    assert not calls.reads and not calls.paired


def test_the_serial_number_a_profile_lacks_comes_from_the_printer_on_the_network(bridge):
    plugin, calls, _store = bridge
    calls.found = {"192.168.1.40": SERIAL}

    result = plugin.configure_flashforge_bridge(
        7, 9, "FH-ABCDE-12345", "", [_connection(serial="")]
    )

    assert result == {"ok": True, "code": "ok"}
    assert calls.reads[0]["serial"] == SERIAL and calls.searches == 1
    # After OrcaSlicer restarts nothing has been heard, and the watcher does not
    # search: the link finds its profile by the address's fingerprint.
    plugin._FLASHFORGE_DISCOVERY.update(found={}, at=None)
    assert plugin.observe_flashforge_bindings([_connection(serial="")]) == {7: "ok"}
    assert calls.reads[-1]["serial"] == SERIAL and calls.searches == 1
    assert "192.168.1.40" not in _store.read_text(encoding="utf-8")


def test_a_profile_of_another_type_is_offered_only_once_the_printer_answers(bridge):
    plugin, calls, _store = bridge
    profile = dict(_connection(serial="", check_code=""), route="probe")

    # Nothing was heard: an Octo/Klipper profile is not taken for a Flashforge printer.
    assert plugin._flashforge_offered([profile]) == []
    assert plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [profile]) == {
        "ok": False, "code": "notFound",
    }
    assert calls.searches == 1
    # Asked again within half a minute: the last search stands.
    calls.found = {"192.168.1.40": SERIAL}
    plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [profile])
    assert calls.searches == 1

    plugin._remember_flashforge_answers(calls.found)
    offered = plugin._flashforge_offered([profile])
    assert [(item["serial"], item["route"]) for item in offered] == [(SERIAL, "probe")]


def test_a_check_code_typed_on_the_page_is_kept_here_and_never_sent(bridge):
    plugin, calls, store = bridge
    profile = _connection(check_code="")

    assert plugin.configure_flashforge_bridge(
        7, 9, "FH-ABCDE-12345", "", [profile], check_code=" 9f8e7d6c "
    ) == {"ok": True, "code": "ok"}
    assert calls.reads[0]["check_code"] == "9f8e7d6c"
    # OrcaSlicer does not have it, so the link keeps it, on this computer only.
    assert "9f8e7d6c" in store.read_text(encoding="utf-8")
    sent = json.dumps([payload for _path, _token, payload in calls.paired + calls.posted])
    assert "9f8e7d6c" not in sent

    assert plugin.observe_flashforge_bindings([profile]) == {7: "ok"}
    assert calls.reads[-1]["check_code"] == "9f8e7d6c"


def test_the_search_answer_is_read_as_orcaslicer_reads_it(plugin_module):
    answer = bytearray(0xC4)
    answer[0:9] = b"AD5X-Shop"
    answer[0x92:0x92 + len(SERIAL)] = SERIAL.encode("ascii")
    assert plugin_module.flashforge_discovery_serial(bytes(answer)) == SERIAL
    assert plugin_module.flashforge_discovery_serial(bytes(answer[:0xC3])) == ""
    assert plugin_module.flashforge_discovery_serial(bytes(0xC4)) == ""


def test_a_code_issued_for_another_printer_card_is_given_back(bridge):
    plugin, calls, store = bridge
    calls.pair_ids = (8, 9)

    result = plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [_connection()])

    assert result == {"ok": False, "code": "pairing"}
    assert calls.revoked == ["fhpb_" + "t" * 40]
    assert not store.exists() and not calls.posted


def test_one_printer_cannot_feed_two_printer_cards(bridge):
    plugin, calls, _store = bridge
    assert plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [_connection()])["ok"]
    calls.paired.clear()

    assert plugin.configure_flashforge_bridge(
        11, 12, "FH-ZZZZZ-99999", "", [_connection()]
    ) == {"ok": False, "code": "linked"}
    assert not calls.paired


def test_a_printer_the_account_knows_as_another_card_is_not_left_half_linked(bridge):
    plugin, calls, store = bridge
    calls.post_status = 409
    calls.post_body = b'{"detail": {"code": "ERR_PRINTER_IDENTITY_CONFLICT"}}'

    result = plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [_connection()])

    assert result == {"ok": False, "code": "linked"}
    assert calls.revoked == ["fhpb_" + "t" * 40]
    assert json.loads(store.read_text(encoding="utf-8"))["printers"] == []


def test_refresh_reports_the_printer_and_drops_a_link_the_server_revoked(bridge):
    plugin, calls, store = bridge
    assert plugin.configure_flashforge_bridge(7, 9, "FH-ABCDE-12345", "", [_connection()])["ok"]
    calls.posted.clear()

    assert plugin.observe_flashforge_bindings([_connection()]) == {7: "ok"}
    assert calls.posted[0][0] == "/printer-bridge/snapshot"

    # The preset lost its check code: say the printer is unreachable, keep the link.
    calls.posted.clear()
    assert plugin.observe_flashforge_bindings([_connection(check_code="")], 7, 9) == {
        7: "credentials",
    }
    path, _token, heartbeat = calls.posted[0]
    assert path == "/printer-bridge/heartbeat" and heartbeat["provider_reachable"] is False
    assert json.loads(store.read_text(encoding="utf-8"))["printers"]

    calls.post_status = 401
    assert plugin.observe_flashforge_bindings([_connection()]) == {7: "unpaired"}
    assert json.loads(store.read_text(encoding="utf-8"))["printers"] == []


def test_the_check_code_is_sent_only_to_a_private_address(plugin_module, monkeypatch):
    plugin = plugin_module
    opened = []

    def getaddrinfo(host, port, **_kwargs):
        address = {"printer.lan": "192.168.1.40", "printer.example": "8.8.8.8"}[host]
        return [(2, 1, 6, "", (address, port))]

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def getcode(self):
            return 200

        def read(self, _limit):
            return json.dumps({"code": 0, "message": "Success", "detail": _detail()}).encode()

    def urlopen(request, **_kwargs):
        opened.append(request)
        return Response()

    monkeypatch.setattr(plugin.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(plugin.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(plugin, "external_operation", lambda: Response())

    detail, failure = plugin.read_flashforge_detail(dict(_connection(), host="printer.example"))
    assert (detail, failure, opened) == (None, "unreachable", [])

    detail, failure = plugin.read_flashforge_detail(dict(_connection(), host="printer.lan"))
    assert failure is None and detail["status"] == "printing"
    assert opened[0].full_url == "http://192.168.1.40:8898/detail"
    assert json.loads(opened[0].data) == {"serialNumber": SERIAL, "checkCode": CHECK_CODE}

    # OrcaSlicer has not allowed this address yet: a distinct, actionable result.
    def denied(_request, **_kwargs):
        raise plugin.urllib.error.URLError(PermissionError("denied by the host"))

    monkeypatch.setattr(plugin.urllib.request, "urlopen", denied)
    assert plugin.read_flashforge_detail(dict(_connection(), host="printer.lan")) == (
        None, "permission",
    )


def _detail_with(overrides):
    """The fixture reading with some fields replaced; None removes a field."""
    detail = copy.deepcopy(_detail())
    for key, value in overrides.items():
        target = detail["matlStationInfo"] if key == "currentSlot" else detail
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value
    return detail


def test_usage_books_match_the_print_scenario_shared_with_edge(plugin_module):
    # FH Edge follows the same printer with its own tracker. One job, told
    # reading by reading, must cost the same whichever of the two watched it.
    scenario = json.loads((EDGE_FIXTURES / "usage_scenario.json").read_text(encoding="utf-8"))
    books = {}

    for step, expected in zip(scenario["steps"], scenario["expected"], strict=True):
        detail = _detail_with(step["detail"])
        slots, _complete = plugin_module.flashforge_slots(detail)
        route, issue = plugin_module.counter_usage_route(slots, scenario["desired"])
        events = plugin_module.capture_counter_usage(
            books, plugin_module.flashforge_usage(detail), route, step["at"], issue, "flashforge"
        )
        for event in events:
            event.pop("job_id")
            for item in event["items"]:
                item["used_length_mm"] = round(item["used_length_mm"], 3)
                for end in ("position_from", "position_to"):
                    item[end] = round(item[end], 6)
        assert events == expected, step["at"]


@pytest.fixture
def watched(bridge, monkeypatch):
    """A linked printer, its connection copied from OrcaSlicer, and a watcher driven by hand."""
    plugin, calls, _stored = bridge
    plugin.configure_flashforge_bridge(7, 9, "FH-AAAAA-BBBBB", "", [_connection()])
    calls.posted.clear()
    calls.reads.clear()
    calls.desired = []
    calls.reading = {"status": "ready"}
    calls.failure = None
    monkeypatch.setitem(plugin._FLASHFORGE_CONNECTIONS, "items", [_connection()])
    monkeypatch.setattr(plugin, "USAGE_WATCH_RETRY_SECONDS", 0.0)
    monkeypatch.setattr(plugin, "USAGE_WATCH_SNAPSHOT_MIN_SECONDS", 0.0)

    def read(connection):
        calls.reads.append(connection)
        if calls.failure:
            return None, calls.failure
        return _detail_with(calls.reading), None

    def desired(path, token):
        calls.desired.append(path)
        return 200, json.dumps({"slots": [{
            "index": 0, "usage_route_proof": "proof-slot-1", "spool": {"id": 11},
        }]}).encode("utf-8")

    monkeypatch.setattr(plugin, "read_flashforge_detail", read)
    monkeypatch.setattr(plugin, "http_get_bridge_json", desired)

    def batches():
        sent = [payload for path, _token, payload in calls.posted if path.endswith("usage-batches")]
        # Every sending says when it is made; the rest of a batch never changes.
        assert all(payload["sent_at"] for payload in sent)
        return [{key: payload[key] for key in payload if key != "sent_at"} for payload in sent]

    def at(status, progress):
        calls.reading = {"status": status, "printProgress": progress}

    return SimpleNamespace(plugin=plugin, calls=calls, batches=batches, at=at,
                           runtime=plugin.FlashforgeWatchRuntime())


def test_a_watched_print_is_charged_once_even_when_the_answer_is_lost(watched):
    plugin, calls = watched.plugin, watched.calls
    watched.at("printing", 0.10)
    assert watched.runtime.watch_once() == plugin.USAGE_WATCH_PRINTING_SECONDS
    watched.at("printing", 0.50)
    watched.runtime.watch_once()
    assert watched.batches() == []

    # The job ends, and the site's answer to the batch never arrives.
    calls.post_status = 0
    watched.at("completed", 0.99)
    assert watched.runtime.watch_once() == plugin.USAGE_WATCH_IDLE_SECONDS
    (lost,) = watched.batches()
    (event,) = lost["events"]
    (item,) = event["items"]
    assert (lost["provider"], lost["transport"], lost["sequence"]) == (
        "flashforge", "orca_plugin_lan", 1,
    )
    assert (event["event_type"], event["outcome"]) == ("terminal", "completed")
    # From the first reading (10 %) to the whole estimate of the fixture job.
    assert item["used_length_mm"] == pytest.approx(6170.0 * 0.9)
    assert (item["spool_id"], item["usage_route_proof"]) == (11, "proof-slot-1")
    assert (item["consumption_kind"], item["estimate_source"]) == ("estimated", "slicer_progress")

    # OrcaSlicer is restarted: the same batch is offered again, unchanged, and
    # once it is acknowledged nothing is sent a second time.
    calls.post_status = 200
    calls.post_body = json.dumps({"accepted": True, "ack_sequence": 1}).encode("utf-8")
    restarted = plugin.FlashforgeWatchRuntime()
    restarted.watch_once()
    assert watched.batches() == [lost, lost]
    restarted.watch_once()
    plugin.FlashforgeWatchRuntime().watch_once()
    assert watched.batches() == [lost, lost]


def test_a_printer_the_site_deducts_through_another_helper_is_not_charged(watched, monkeypatch):
    # The site gives the route proof only to the helper that deducts this
    # printer's filament (Edge, another computer): charging here too would
    # take the same print off the spool twice.
    plugin = watched.plugin

    def desired(path, token):
        watched.calls.desired.append(path)
        return 200, json.dumps({"slots": [{"index": 0, "spool": {"id": 11}}]}).encode("utf-8")

    monkeypatch.setattr(plugin, "http_get_bridge_json", desired)
    watched.at("printing", 0.10)
    watched.runtime.watch_once()
    watched.at("printing", 0.50)
    watched.runtime.watch_once()
    watched.at("completed", 0.99)
    watched.runtime.watch_once()
    assert watched.calls.desired
    assert watched.batches() == []


def test_a_job_the_printer_tells_no_length_of_ends_saying_why(watched, monkeypatch):
    # A real Creator 5 reports every job with estimatedRightLen 0. Nothing can
    # be charged, and the site must not show a print that used no filament.
    plugin, calls = watched.plugin, watched.calls
    creator5 = json.loads(
        (EDGE_FIXTURES / "creator5_detail_printing.json").read_text(encoding="utf-8")
    )["detail"]

    def read(connection):
        calls.reads.append(connection)
        return dict(copy.deepcopy(creator5), **calls.reading), None

    monkeypatch.setattr(plugin, "read_flashforge_detail", read)
    calls.reading = {}
    watched.runtime.watch_once()
    calls.reading = {"printProgress": 0.5, "printDuration": 1500}
    watched.runtime.watch_once()
    # After the end this model resets the progress to 0.
    calls.reading = {"status": "completed", "printProgress": 0.0}
    watched.runtime.watch_once()

    (batch,) = watched.batches()
    (event,) = batch["events"]
    assert (event["outcome"], event["items"]) == ("completed", [])
    # Four hot nozzles also leave the feeding slot in doubt.
    assert event["skipped"] == [{"reason": "active_slot_unknown"}, {"reason": "job_length_unknown"}]


def test_an_idle_printer_costs_the_site_nothing(watched):
    watched.runtime.watch_once()
    reports = len(watched.calls.posted)
    assert reports == 1  # what the printer says, once

    # Nothing changed but a nozzle cooling down.
    watched.calls.reading = {"status": "ready", "nozzleTemps": [31.0, 25.1, 24.9, 25.0]}
    watched.runtime.watch_once()

    assert len(watched.calls.posted) == reports
    assert watched.calls.desired == []


def test_a_printer_orcaslicer_has_not_allowed_is_left_alone_until_the_person_acts(
    watched, monkeypatch
):
    # Every attempt on an address OrcaSlicer has not allowed is another
    # permission question on the person's screen.
    watched.calls.failure = "permission"
    watched.runtime.watch_once()
    watched.runtime.watch_once()
    assert len(watched.calls.reads) == 1

    monkeypatch.setattr(watched.runtime, "start", lambda: None)
    watched.runtime.wake()
    watched.runtime.watch_once()
    assert len(watched.calls.reads) == 2


def test_books_that_fell_behind_the_server_take_its_number(watched):
    plugin, calls = watched.plugin, watched.calls
    watched.at("printing", 0.10)
    watched.runtime.watch_once()
    calls.post_status = 409
    calls.post_body = json.dumps({"detail": {
        "code": "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER", "params": {"expected_sequence": 5},
    }}).encode("utf-8")
    watched.at("completed", 1.0)
    watched.runtime.watch_once()

    calls.post_status = 200
    calls.post_body = json.dumps({"accepted": True, "ack_sequence": 5}).encode("utf-8")
    watched.runtime.watch_once()

    refused, accepted = watched.batches()
    assert (refused["sequence"], accepted["sequence"]) == (1, 5)
    # The same events under the server's number: nothing is counted twice.
    assert [event["event_id"] for event in accepted["events"]] == [
        event["event_id"] for event in refused["events"]
    ]


def test_a_link_the_site_revoked_is_dropped_by_the_watcher(watched, monkeypatch):
    plugin = watched.plugin
    watched.at("printing", 0.10)
    # Through monkeypatch: the plugin module is shared by the whole file, and a
    # plain assignment would leave every later test with a revoked link.
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda path, token: (401, b""))

    watched.runtime.watch_once()

    assert plugin._load_flashforge_bindings() == []
    # Nothing is linked any more, so the thread has nothing to stay for.
    assert watched.runtime.watch_once() is None


def test_a_spool_is_described_in_the_printers_own_materials_and_swatches(plugin_module):
    plugin = plugin_module
    creator, ad5x, single = _detail(), _detail_with({"pid": "0026"}), _detail_with({"pid": 35})

    # Published CIEDE2000 reference pairs: the measure of "looks most like".
    assert plugin.flashforge_color_difference(
        (50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485)
    ) == pytest.approx(2.0425, abs=1e-4)
    assert plugin.flashforge_color_difference(
        (50.0, 2.5, 0.0), (73.0, 25.0, -18.0)
    ) == pytest.approx(27.1492, abs=1e-4)

    # The same red is a different swatch on each printer. The Creator 5 stores
    # white for anything that is not exactly its own, so the exact text matters.
    assert plugin.flashforge_palette_color(creator, "ff0000") == "#F82D29"
    assert plugin.flashforge_palette_color(ad5x, "#FF0000") == "#F72224"
    assert plugin.flashforge_palette_color(creator, "not a colour") is None
    assert plugin.flashforge_material_name(creator, "pla silk") == "SILK"
    assert plugin.flashforge_material_name(creator, "TPU 95A") == "TPU-95A"
    # A name the printer does not list is not invented.
    assert plugin.flashforge_material_name(creator, "TPU") is None
    assert plugin.flashforge_material_name(ad5x, "TPU") == "TPU"
    assert plugin.flashforge_material_name(creator, "PLA+") is None

    # Slots are numbered from 1 on the wire.
    assert plugin.flashforge_slot_command(SERIAL, CHECK_CODE, 1, "PETG", "#F82D29") == {
        "serialNumber": SERIAL,
        "checkCode": CHECK_CODE,
        "payload": {"cmd": "msConfig_cmd", "args": {"slot": 2, "mt": "PETG", "rgb": "#F82D29"}},
    }
    assert "write" in plugin.flashforge_capabilities(creator)
    assert "write" not in plugin.flashforge_capabilities(single)


@pytest.fixture
def station(plugin_module, monkeypatch):
    """A printer whose station does with a command what the test tells it to."""
    plugin = plugin_module
    printer = SimpleNamespace(detail=_detail_with({"status": "ready"}), commands=[], obeys=True,
                              also_changes=None)

    def read(_connection):
        return copy.deepcopy(printer.detail), None

    def send(_connection, provider_index, material, color):
        printer.commands.append((provider_index, material, color))
        if printer.obeys:
            slots = printer.detail["matlStationInfo"]["slotInfos"]
            for index in filter(lambda item: item is not None, (provider_index, printer.also_changes)):
                slots[index].update(materialName=material, materialColor=color)
        return None

    monkeypatch.setattr(plugin, "read_flashforge_detail", read)
    monkeypatch.setattr(plugin, "send_flashforge_slot_command", send)
    return plugin, printer


def test_a_slot_is_called_set_only_when_the_printer_read_again_says_so(station):
    plugin, printer = station

    def apply(material="PETG", color="FF0000", index=1):
        return plugin.apply_flashforge_slot_material(
            _connection(), index, material, color, wait=lambda _seconds: None
        )[0]

    assert apply() is None
    assert printer.commands == [(1, "PETG", "#F82D29")]
    # It already says so: nothing is sent again.
    assert apply() is None
    assert len(printer.commands) == 1

    # The firmware answers "Success" to commands it ignores.
    printer.obeys = False
    assert apply(color="0000FF") == "not_applied"

    # A command that also rewrote a slot it was not addressed to is not a success.
    printer.obeys, printer.also_changes = True, 0
    assert apply(color="00FF00") == "verification_failed"

    # Nothing is sent for a material the printer cannot name or during a job.
    printer.also_changes = None
    sent = len(printer.commands)
    assert apply(material="PLA+") == "material_unsupported"
    printer.detail["status"] = "printing"
    assert apply(color="FFFFFF") == "printer_busy"
    assert len(printer.commands) == sent


def test_a_saved_assignment_reaches_the_slot_and_a_stale_one_does_not(station, bridge, monkeypatch):
    plugin, printer = station
    _same_plugin, calls, _stored = bridge
    monkeypatch.setattr(plugin, "read_flashforge_detail", lambda _c: (copy.deepcopy(printer.detail), None))
    plugin.configure_flashforge_bridge(7, 9, "FH-AAAAA-BBBBB", "", [_connection()])
    calls.posted.clear()
    commit = {
        "materialSlotId": 501, "providerIndex": 1, "assignmentRevision": 4,
        "desired": {"presetId": None, "spoolId": 12, "sourceTs": None},
    }
    monkeypatch.setattr(
        plugin, "_material_commit_context", lambda *_args: (None, None, None, None)
    )
    revision = {"value": 4}
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda _path, _token: (200, json.dumps({
        "slots": [{
            "material_slot_id": 501, "index": 1, "assignment_revision": revision["value"],
            "spool": {"id": 12, "material_type": "PETG", "color_hex": "FF0000"},
        }],
    }).encode("utf-8")))
    monkeypatch.setattr(plugin.time, "sleep", lambda _seconds: None)

    def assign():
        return plugin.assign_flashforge_slot(
            7, 9, "page-token", commit, [_connection()], plugin.time.monotonic() + 20
        )

    assert assign() == {"ok": True, "code": "ok"}
    assert printer.commands == [(1, "PETG", "#F82D29")]
    (_path, _token, report), = calls.posted
    assert report["slots"][1]["material"] == "PETG"
    assert report["slots"][1]["color_hex"] == "F82D29"

    # The assignment changed on the site while the request was on its way.
    revision["value"] = 5
    assert assign() == {"ok": False, "code": "stale_assignment"}
    assert len(printer.commands) == 1


def test_the_printer_search_asks_flashforge_printers_as_orcaslicer_does(plugin_module, monkeypatch):
    plugin = plugin_module
    answer = bytearray(0xC4)
    answer[0x92:0x92 + len(SERIAL)] = SERIAL.encode("ascii")
    opened = []

    class FakeSocket:
        def __init__(self, *_args):
            self.sent, self.inbox, self.bound = [], [], None
            opened.append(self)

        def setsockopt(self, *_args):
            pass

        def bind(self, address):
            self.bound = address

        def setblocking(self, _flag):
            pass

        def sendto(self, data, address):
            self.sent.append((data, address))
            if address[1] == plugin.FLASHFORGE_DISCOVERY_PORT and address[0] == "192.168.1.255":
                self.inbox.append((bytes(answer), ("192.168.1.40", 48899)))

        def recvfrom(self, _size):
            if self.inbox:
                return self.inbox.pop(0)
            raise BlockingIOError

        def close(self):
            pass

    monkeypatch.setattr(plugin.socket, "socket", FakeSocket)
    monkeypatch.setattr(
        plugin.socket, "getaddrinfo",
        lambda *_args, **_kwargs: [(2, 2, 17, "", ("192.168.1.10", 0))],
    )
    monkeypatch.setattr(
        plugin.select, "select", lambda read, _w, _x, _t: ([item for item in read if item.inbox], [], [])
    )
    monkeypatch.setattr(plugin, "_FLASHFORGE_DISCOVERY", {"found": {}, "at": None})

    plugin.discover_lan_printers(0.3)

    listener = next(
        item for item in opened if item.bound == ("0.0.0.0", plugin.FLASHFORGE_DISCOVERY_LISTEN_PORT)
    )
    assert {data for data, _address in listener.sent} == {plugin.FLASHFORGE_DISCOVERY_MESSAGE}
    assert {address for _data, address in listener.sent} == {
        ("255.255.255.255", 48899), ("192.168.0.255", 48899), ("192.168.1.255", 48899),
    }
    assert plugin._FLASHFORGE_DISCOVERY["found"] == {"192.168.1.40": SERIAL}


def test_using_one_printers_card_does_not_ask_orcaslicer_about_the_others_again(
    plugin_module, monkeypatch,
):
    runtime = plugin_module.FlashforgeWatchRuntime()
    monkeypatch.setattr(runtime, "start", lambda: None)
    used, other = (7, 9), (8, 10)
    runtime._block(used, 100.0)
    runtime._block(other, 100.0)

    runtime.wake(used)

    assert not runtime._blocked(used, 101.0)
    assert runtime._blocked(other, 101.0)


def test_the_5m_series_pause_status_is_a_pause(plugin_module):
    # The 5M series reports "pause"; "paused" is not in its status list.
    assert plugin_module.flashforge_printer({"status": "pause"})["state"] == "paused"


def test_a_printer_without_a_chamber_sensor_shows_no_chamber_temperature(plugin_module):
    # The 5M series and AD5X send chamberTemp 0; that is no reading.
    assert "chamber_temperature" not in plugin_module.flashforge_printer({"chamberTemp": 0})
    assert plugin_module.flashforge_printer({"chamberTemp": 41.5})["chamber_temperature"] == 41.5
