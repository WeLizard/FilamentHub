"""Bambu LAN observation, delivery and recovery contracts."""

from .filamenthub_plugin_test_support import (
    _active_revoke_scheduler,
    _bambu_material_target,
    _bambu_mqtt_packet,
    _bambu_mqtt_report,
    _bambu_report,
    _bambu_snapshot_socket,
    _BambuMqttSocket,
    _immediate_commit,
    _immediate_device,
    json,
    Path,
    pytest,
    threading,
    time,
    urllib,
)


@pytest.fixture(autouse=True)
def isolated_bambu_storage(plugin_module, monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(tmp_path / "revoke.json"))
    monkeypatch.setattr(plugin_module, "AUTH_FILE", str(tmp_path / "auth.json"))


# One report and one expected reading are shared with FH Edge, which builds the
# same snapshot with its own code.
EDGE_FIXTURES = Path(__file__).resolve().parents[2] / "edge-agent" / "tests" / "fixtures" / "bambu"


def test_snapshot_matches_the_reading_shared_with_edge(plugin_module):
    report = json.loads((EDGE_FIXTURES / "report_printing.json").read_text(encoding="utf-8"))
    expected = json.loads(
        (EDGE_FIXTURES / "report_printing.expected.json").read_text(encoding="utf-8")
    )

    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report
    )

    def stated(item):
        # Edge leaves out what the printer did not say; the plugin sends null.
        return {key: value for key, value in item.items() if value is not None}

    assert {
        "printer": stated(snapshot["printer"]),
        "slots": [stated(slot) for slot in snapshot["slots"]],
        "slot_topology_complete": snapshot["slot_topology_complete"],
    } == expected


@pytest.mark.parametrize("name", ["ha-bambulab_MOCK-P2S", "ha-bambulab_MOCK-H2D"])
def test_reports_of_real_printers_read_as_checked_by_hand(plugin_module, name):
    # Reports of a P2S and a two-nozzle H2D, from ha-bambulab (MIT); the H2D
    # feeds from the second AMS although its global tray_now names slot 4.
    report = json.loads((EDGE_FIXTURES / (name + ".json")).read_text(encoding="utf-8"))
    expected = json.loads(
        (EDGE_FIXTURES / (name + ".expected.json")).read_text(encoding="utf-8")
    )

    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report["pushall"]["print"]
    )

    def stated(item):
        return {key: value for key, value in item.items() if value is not None}

    assert {
        "printer": stated(snapshot["printer"]),
        "slots": [stated(slot) for slot in snapshot["slots"]],
        "slot_topology_complete": snapshot["slot_topology_complete"],
    } == expected


def test_bambu_bridge_declares_exact_runtime_capabilities(plugin_module):
    assert plugin_module._bambu_capabilities({}) == ["read", "write", "presence", "consumption"]
    assert plugin_module._bambu_capabilities(_bambu_report()) == [
        "read",
        "write",
        "presence",
        "consumption",
        "tag_read",
    ]

def test_bambu_feed_reports_only_what_the_printer_measured(plugin_module):
    feed = plugin_module.parse_bambu_feed(_bambu_report())

    by_index = {slot["index"]: slot for slot in feed["slots"]}
    assert feed["active_index"] == 1
    assert by_index[0]["material"] == "PLA"
    assert by_index[0]["color_hex"] == "FF6A13"
    assert by_index[0]["remaining_g"] == 812
    assert by_index[0]["provider_uid"] == "D1E2F3"

    # A third-party spool sits in the tray and the printer says so, but it cannot
    # weigh it. Reporting 0 here would read as an empty slot.
    assert by_index[1]["material"] == "PETG"
    assert by_index[1]["remaining_pct"] is None
    assert by_index[1]["remaining_g"] is None
    assert by_index[1]["provider_uid"] is None

def test_bambu_empty_tray_is_neither_coloured_nor_present(plugin_module):
    feed = plugin_module.parse_bambu_feed(_bambu_report())
    empty = next(slot for slot in feed["slots"] if slot["index"] == 2)

    assert empty["present"] is False
    assert empty["material"] is None
    assert empty["color_hex"] is None

def test_bambu_partial_push_does_not_erase_the_feed(plugin_module):
    assert plugin_module.parse_bambu_feed({"nozzle_temper": 218.5}) is None
    assert plugin_module.parse_bambu_feed({}) is None
    assert plugin_module.parse_bambu_feed(None) is None

@pytest.mark.parametrize("configured_serial", ["SERIAL-2", ""], ids=["configured", "discovered"])
def test_bambu_snapshot_preserves_useful_partial_report_on_read_timeout(
    plugin_module, monkeypatch, configured_serial
):
    serial = "SERIAL-2"
    partial_report = {"print": {"gcode_state": "IDLE", "nozzle_temper": 24}}
    report_packet = _bambu_mqtt_report(
        plugin_module,
        serial,
        json.dumps(partial_report).encode("utf-8"),
    )
    sock = _bambu_snapshot_socket(plugin_module, report_packet)
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    observed_serial, report = plugin_module.read_bambu_lan_snapshot(
        {
            "host": "printer.local",
            "access_code": "local-secret",
            "serial": configured_serial,
            "material_system_id": 12,
        },
        timeout=1,
    )

    assert observed_serial == serial
    assert report == {**partial_report["print"], "_fh_feed_ready": False}
    assert plugin_module.parse_bambu_feed(report) is None
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report
    )
    assert snapshot["printer"]["state"] == "idle"
    assert snapshot["printer"]["nozzle_temperature"] == 24.0
    assert snapshot["slots"] == []
    assert snapshot["slot_topology_complete"] is False
    assert sock.timeouts and max(sock.timeouts) <= 1
    assert sock.sent[-1] == b"\xE0\x00"
    assert sock.closed is True


def test_bambu_connect_without_serial_reaches_mqtt_without_scanning(
    plugin_module, monkeypatch
):
    monkeypatch.setattr(plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42")

    def fail_discovery(*_args, **_kwargs):
        raise AssertionError("Connect must not scan the network for a serial")

    monkeypatch.setattr(plugin_module, "discover_lan_printers", fail_discovery)
    snapshot_configs = []
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda config: snapshot_configs.append(config) or ("SERIAL-42", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: {"source_instance_id": "fixture-instance-0001", "printers": []},
    )
    monkeypatch.setattr(plugin_module, "save_bambu_config", lambda _payload: None)
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: (
            500,
            b"{}",
        ),
    )
    monkeypatch.setattr(plugin_module, "ui_text", lambda key: key)
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_notice",
        lambda text, status="info": delivered.append((text, status)),
    )

    catalog._do_configure_bambu(3, 5, "printer.local", "secret", "", "pair-code")

    assert snapshot_configs[0]["serial"] == ""
    assert delivered == [("bambuPairingFailed", "error")]

def test_bambu_snapshot_prefers_complete_report_after_partial_report(
    plugin_module, monkeypatch
):
    serial = "SERIAL-2"
    partial = {"print": {"gcode_state": "IDLE", "nozzle_temper": 24}}
    complete = {"print": _bambu_report(gcode_state="IDLE", nozzle_temper=25)}
    sock = _bambu_snapshot_socket(
        plugin_module,
        _bambu_mqtt_report(
            plugin_module, serial, json.dumps(partial).encode("utf-8")
        ),
        _bambu_mqtt_report(
            plugin_module, serial, json.dumps(complete).encode("utf-8")
        ),
    )
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    observed_serial, report = plugin_module.read_bambu_lan_snapshot(
        {"host": "printer.local", "access_code": "local-secret", "serial": serial},
        timeout=1,
    )

    assert observed_serial == serial
    assert report == {**complete["print"], "_fh_feed_ready": True}
    assert plugin_module.parse_bambu_feed(report) is not None
    assert sock.closed is True

@pytest.mark.parametrize(
    "report_packet",
    [
        None,
        ("report", b'{"print":{}}'),
        ("report", b'{"print":'),
        ("request", b'{"print":{"gcode_state":"IDLE"}}'),
    ],
    ids=["no-report", "empty-print", "malformed-json", "wrong-topic"],
)
def test_bambu_snapshot_timeout_without_useful_telemetry_stays_a_failure(
    plugin_module, monkeypatch, report_packet
):
    serial = "SERIAL-2"
    reports = []
    if report_packet is not None:
        topic_suffix, payload = report_packet
        reports.append(
            _bambu_mqtt_report(plugin_module, serial, payload, topic_suffix=topic_suffix)
        )
    sock = _bambu_snapshot_socket(plugin_module, *reports)
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    with pytest.raises(TimeoutError, match="inert Bambu socket"):
        plugin_module.read_bambu_lan_snapshot(
            {"host": "printer.local", "access_code": "local-secret", "serial": serial},
            timeout=1,
        )

    assert sock.sent[-1] == b"\xE0\x00"
    assert sock.closed is True

def test_bambu_snapshot_does_not_hide_transport_failure_after_partial_report(
    plugin_module, monkeypatch
):
    serial = "SERIAL-2"
    report_packet = _bambu_mqtt_report(
        plugin_module,
        serial,
        b'{"print":{"gcode_state":"IDLE","nozzle_temper":24}}',
    )
    sock = _bambu_snapshot_socket(
        plugin_module,
        report_packet,
        terminal_error=ConnectionError("Bambu connection reset"),
    )
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    with pytest.raises(ConnectionError, match="connection reset"):
        plugin_module.read_bambu_lan_snapshot(
            {"host": "printer.local", "access_code": "local-secret", "serial": serial},
            timeout=1,
        )

    assert sock.closed is True

def test_bambu_snapshot_keeps_authentication_rejection_truthful(plugin_module, monkeypatch):
    sock = _bambu_snapshot_socket(plugin_module, connack_code=5)
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    with pytest.raises(PermissionError, match="authentication rejected"):
        plugin_module.read_bambu_lan_snapshot(
            {
                "host": "printer.local",
                "access_code": "wrong-local-secret",
                "serial": "SERIAL-2",
            },
            timeout=1,
        )

    assert sock.closed is True

def test_bambu_explicit_no_ams_report_is_complete_empty_topology(plugin_module):
    report = {"gcode_state": "IDLE", "ams": {"ams": []}}

    feed = plugin_module.parse_bambu_feed(report)
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report
    )

    assert feed == {"slots": [], "active_index": None}
    assert snapshot["slots"] == []
    assert snapshot["slot_topology_complete"] is True

def test_bambu_slot_numbers_stay_the_printers_own(plugin_module):
    assert plugin_module.bambu_slot_index(0, 3) == 3
    assert plugin_module.bambu_slot_index(2, 1) == 9
    # The external holders and single-slot units carry their own flat number.
    assert plugin_module.bambu_slot_index(plugin_module.BAMBU_EXTERNAL_TRAY_MAIN, 0) == 255
    assert plugin_module.bambu_slot_index(plugin_module.BAMBU_WIDE_UNIT_BASE, 0) == 128

def test_bambu_external_spool_holder_becomes_a_slot(plugin_module):
    report = _bambu_report(
        vt_tray={
            "id": "255",
            "tray_type": "ABS",
            "tray_color": "1A1A1AFF",
            "remain": -1,
        }
    )
    feed = plugin_module.parse_bambu_feed(report)
    external = next(slot for slot in feed["slots"] if slot["index"] == 255)

    assert external["present"] is True
    assert external["material"] == "ABS"
    assert external["color_hex"] == "1A1A1A"

def test_bambu_feed_without_any_ams_still_reads_the_holder(plugin_module):
    feed = plugin_module.parse_bambu_feed(
        {"vt_tray": {"id": "255", "tray_type": "PLA", "tray_color": "FFFFFFFF"}}
    )

    assert [slot["index"] for slot in feed["slots"]] == [255]
    assert feed["active_index"] is None

def test_bambu_ht_presence_uses_bit_position_without_renumbering_identity(plugin_module):
    report = {
        "ams": {
            "tray_now": "128",
            "tray_exist_bits": "10000",
            "ams": [
                {
                    "id": "128",
                    "info": "4",
                    "tray": [
                        {
                            "id": "0",
                            "tray_type": "PA6-CF",
                            "tray_color": "111111FF",
                            "remain_g": "315",
                        }
                    ],
                }
            ],
        }
    }

    feed = plugin_module.parse_bambu_feed(report)

    assert feed["active_index"] == 128
    assert feed["slots"][0]["index"] == 128
    assert feed["slots"][0]["present"] is True

def test_bambu_snapshot_reports_tag_evidence_without_provider_specific_fields(plugin_module):
    report = _bambu_report(
        gcode_state="RUNNING",
        mc_percent="42",
        mc_remaining_time="60",
        layer_num="17",
        total_layer_num="80",
        subtask_name="fixture.3mf",
        nozzle_temper="220.5",
        bed_temper=60,
        wifi_signal="-52dBm",
    )
    config = {"physical_printer_id": 9, "material_system_id": 12}

    snapshot = plugin_module.build_bambu_bridge_snapshot(
        config, "fixture-plugin-instance-0001", report
    )

    assert snapshot["printer"]["state"] == "printing"
    assert snapshot["printer"]["remaining_seconds"] == 3600
    assert snapshot["printer"]["current_layer"] == 17
    assert snapshot["slot_topology_complete"] is True
    assert snapshot["slots"][0]["remaining_grams"] == 812
    assert snapshot["slots"][0]["tag_uid"] == "D1E2F3"
    assert snapshot["slots"][0]["tag_technology"] == "unknown"
    assert "tag_read" in snapshot["capabilities"]
    serialized = json.dumps(snapshot)
    assert "provider_uid" not in serialized
    assert "access_code" not in serialized
    assert "serial" not in serialized

def test_bambu_material_command_matches_vendor_slot_addressing(plugin_module):
    target = _bambu_material_target()

    regular = plugin_module._bambu_material_command(
        {"ams_id": 2, "slot_id": 1}, target
    )["print"]
    external = plugin_module._bambu_material_command(
        {"ams_id": plugin_module.BAMBU_EXTERNAL_TRAY_MAIN, "slot_id": 0},
        target,
    )["print"]

    assert regular == {
        **regular,
        "command": "ams_filament_setting",
        "ams_id": 2,
        "slot_id": 1,
        "tray_id": 1,
        "tray_info_idx": "GFL99",
        "setting_id": "GFSL99_01",
        "tray_color": "3366CCFF",
        "nozzle_temp_min": 190,
        "nozzle_temp_max": 230,
        "tray_type": "PLA",
    }
    assert external["ams_id"] == plugin_module.BAMBU_EXTERNAL_TRAY_MAIN
    assert external["slot_id"] == 0
    assert external["tray_id"] == plugin_module.BAMBU_EXTERNAL_TRAY_DEPUTY

def test_bambu_material_write_refuses_busy_or_rfid_slots(
    plugin_module, monkeypatch
):
    published = []
    reports = iter(
        [
            ("SERIAL-1", _bambu_report(gcode_state="RUNNING")),
            ("SERIAL-1", _bambu_report(gcode_state="IDLE")),
        ]
    )
    monkeypatch.setattr(
        plugin_module, "read_bambu_lan_snapshot", lambda *_args, **_kwargs: next(reports)
    )
    monkeypatch.setattr(
        plugin_module,
        "_publish_bambu_json",
        lambda *_args, **_kwargs: published.append(_args),
    )

    busy = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture"},
        {1: _bambu_material_target()},
        settle_delay=0,
    )
    rfid = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture"},
        {0: _bambu_material_target()},
        settle_delay=0,
    )

    assert busy["code"] == "printer_busy"
    assert rfid["code"] == "rfid_managed"
    assert published == []

def test_bambu_material_deadline_is_rechecked_after_lan_preflight(
    plugin_module, monkeypatch
):
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda *_args, **_kwargs: ("SERIAL-1", _bambu_report(gcode_state="IDLE")),
    )
    monkeypatch.setattr(plugin_module.time, "monotonic", lambda: 20.0)
    monkeypatch.setattr(
        plugin_module,
        "_publish_bambu_json",
        lambda *_args, **_kwargs: pytest.fail("expired preflight must not publish"),
    )

    result = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture"},
        {1: _bambu_material_target()},
        settle_delay=0,
        absolute_deadline=20.0,
    )

    assert result["ok"] is False
    assert result["code"] == "expired"

def test_bambu_publish_refuses_command_when_connack_crosses_host_deadline(
    plugin_module, monkeypatch
):
    clock = [19.0]
    opened_with = []

    class CrossingConnackSocket(_BambuMqttSocket):
        def __init__(self):
            super().__init__([
                _bambu_mqtt_packet(plugin_module, 0x20, b"\x00\x00")
            ])
            self.recv_count = 0

        def recv(self, length):
            chunk = super().recv(length)
            self.recv_count += 1
            if self.recv_count == 3:
                clock[0] = 20.0
            return chunk

    sock = CrossingConnackSocket()
    monkeypatch.setattr(plugin_module.time, "monotonic", lambda: clock[0])

    def open_socket(_host, _access_code, timeout, _config=None):
        opened_with.append(timeout)
        return sock

    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", open_socket)

    with pytest.raises(plugin_module._BambuCommandDeadlineExpired):
        plugin_module._publish_bambu_json(
            {"host": "printer.local", "access_code": "fixture"},
            "SERIAL-1",
            {"print": {"command": "ams_filament_setting"}},
            timeout=12,
            absolute_deadline=20.0,
        )

    assert opened_with == [pytest.approx(1.0)]
    assert sock.sent[0][0] == 0x10
    assert all(packet[0] != 0x30 for packet in sock.sent)
    assert sock.closed is True

@pytest.mark.parametrize("incomplete_first_confirmation", [False, True])
def test_bambu_material_write_is_confirmed_by_a_fresh_printer_snapshot(
    plugin_module, monkeypatch, incomplete_first_confirmation,
):
    before = _bambu_report(gcode_state="IDLE")
    after = _bambu_report(gcode_state="IDLE")
    after["ams"]["ams"][0]["tray"][1].update(
        {
            "tray_info_idx": "GFL99",
            "setting_id": "GFSL99_01",
            "tray_type": "PLA",
            "tray_color": "3366CCFF",
            "nozzle_temp_min": 190,
            "nozzle_temp_max": 230,
        }
    )
    observations = [before]
    if incomplete_first_confirmation:
        observations.append({"gcode_state": "IDLE", "nozzle_temper": 24})
    observations.append(after)
    reports = iter(("SERIAL-1", report) for report in observations)
    published = []
    monkeypatch.setattr(
        plugin_module, "read_bambu_lan_snapshot", lambda *_args, **_kwargs: next(reports)
    )
    monkeypatch.setattr(
        plugin_module,
        "_publish_bambu_json",
        lambda _config, serial, payload, **_kwargs: published.append(
            (serial, payload)
        ),
    )

    result = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture"},
        {1: _bambu_material_target()},
        settle_delay=0,
    )

    assert result["ok"] is True
    assert result["remaining"] == []
    assert len(published) == 1
    assert published[0][0] == "SERIAL-1"
    assert published[0][1]["print"]["command"] == "ams_filament_setting"

def test_bambu_material_write_never_reports_success_without_confirmation(
    plugin_module, monkeypatch
):
    unchanged = _bambu_report(gcode_state="IDLE")
    reports = iter([("SERIAL-1", unchanged)] * 4)
    monkeypatch.setattr(
        plugin_module, "read_bambu_lan_snapshot", lambda *_args, **_kwargs: next(reports)
    )
    monkeypatch.setattr(plugin_module, "_publish_bambu_json", lambda *_args, **_kwargs: None)

    result = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture", "serial": "SERIAL-1"},
        {1: _bambu_material_target()},
        settle_delay=0,
    )

    assert result["ok"] is False
    assert result["code"] == "verification_failed"
    assert result["remaining"] == [1]

def test_bambu_material_write_contains_a_partial_mqtt_failure(
    plugin_module, monkeypatch
):
    before = _bambu_report(gcode_state="IDLE")
    before["ams"]["ams"][0]["tray"][0]["tray_uuid"] = "00000000"
    after_first = json.loads(json.dumps(before))
    after_first["ams"]["ams"][0]["tray"][0].update(
        {
            "tray_info_idx": "GFL99",
            "setting_id": "GFSL99_01",
            "tray_type": "PLA",
            "tray_color": "3366CCFF",
            "nozzle_temp_min": 190,
            "nozzle_temp_max": 230,
        }
    )
    reports = iter([("SERIAL-1", before), ("SERIAL-1", after_first)])
    publish_count = 0

    def publish(*_args, **_kwargs):
        nonlocal publish_count
        publish_count += 1
        if publish_count == 2:
            raise ConnectionError("fixture disconnect")

    monkeypatch.setattr(
        plugin_module, "read_bambu_lan_snapshot", lambda *_args, **_kwargs: next(reports)
    )
    monkeypatch.setattr(plugin_module, "_publish_bambu_json", publish)

    result = plugin_module.apply_bambu_material_targets(
        {"host": "printer.local", "access_code": "fixture", "serial": "SERIAL-1"},
        {0: _bambu_material_target(), 1: _bambu_material_target()},
        settle_delay=0,
    )

    assert publish_count == 2
    assert result["ok"] is False
    assert result["code"] == "write_failed"
    assert plugin_module.parse_bambu_feed(result["report"])["slots"][0][
        "filament_id"
    ] == "GFL99"

def test_bambu_material_apply_rejects_a_stale_server_assignment(
    plugin_module, monkeypatch
):
    local = {"source_instance_id": "fixture-instance-123456"}
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "bridge_token": "fhpb_fixture",
    }
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding", lambda *_args: (local, binding)
    )
    monkeypatch.setattr(
        plugin_module,
        "_plugin_material_server_inventory",
        lambda _token, source_instance_id=None: (
            {
                "printers": [
                    {
                        "id": 3,
                        "material_systems": [
                            {
                                "id": 7,
                                "provider": "bambu",
                                "slots": [
                                    {
                                        "provider_index": 1,
                                        "preset_id": 42,
                                        "spool_id": 302,
                                        "source_ts": "2026-08-14T01:00:00Z",
                                    }
                                ],
                            }
                        ],
                    }
                ]
            },
            None,
        ),
    )
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda *_args, **_kwargs: pytest.fail("stale preview must not reach the LAN"),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_bambu_material_result",
        lambda request_id, result: delivered.append((request_id, result)),
    )

    catalog._do_bambu_material_action(
        "request-1",
        "apply",
        3,
        7,
        "plugin-token",
        {},
        [
            {
                "slot": 1,
                "preset_id": 41,
                "spool_id": 301,
                "source_ts": "2026-08-14T00:00:00Z",
            }
        ],
    )

    assert delivered[0][1]["ok"] is False
    assert delivered[0][1]["code"] == "stale_preview"

@pytest.mark.parametrize(
    ("mutate", "expected_error"),
    [
        (lambda device: device.update(id=99), "connection_not_found"),
        (lambda device: device["material_systems"][0].update(id=99),
         "material_system_not_found"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            material_slot_id=99), "slot_not_found"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            provider_index=2), "stale_assignment"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            assignment_revision=5), "stale_assignment"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            preset_id=42), "stale_assignment"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            spool_id=302), "stale_assignment"),
        (lambda device: device["material_systems"][0]["slots"][0].update(
            source_ts="2026-09-05T12:00:01Z"), "stale_assignment"),
    ],
)
def test_material_commit_context_rejects_every_addressing_mismatch(
    plugin_module, monkeypatch, mutate, expected_error
):
    device = _immediate_device()
    mutate(device)
    sources = []
    monkeypatch.setattr(
        plugin_module,
        "_plugin_material_server_inventory",
        lambda _token, source_instance_id=None: (
            sources.append(source_instance_id)
            or ({"printers": [device]}, None)
        ),
    )

    _device, _system, _slot, error = plugin_module._material_commit_context(
        "account-token",
        "bound-source-123456",
        "bambu",
        3,
        7,
        _immediate_commit(),
    )

    assert error == expected_error
    assert sources == ["bound-source-123456"]

def test_material_commit_context_stops_on_account_access_failure(
    plugin_module, monkeypatch
):
    monkeypatch.setattr(
        plugin_module,
        "_plugin_material_server_inventory",
        lambda *_args, **_kwargs: (None, "access"),
    )

    result = plugin_module._material_commit_context(
        "other-account-token", "bound-source-123456", "bambu", 3, 7,
        _immediate_commit(),
    )

    assert result == (None, None, None, "access")

def test_bambu_immediate_assignment_uses_spool_color_and_exactly_one_slot(
    plugin_module, monkeypatch
):
    commit = _immediate_commit(provider_index=5)
    local = {"source_instance_id": "fixture-instance-123456"}
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "bridge_token": "fhpb_fixture",
    }
    device = _immediate_device(provider_index=5)
    device["material_systems"][0]["slots"].append({
        "material_slot_id": 72,
        "provider_index": 6,
        "assignment_revision": 1,
        "preset_id": 42,
        "spool_id": 302,
        "source_ts": "2026-09-05T11:00:00Z",
    })
    device_after_other_slot_change = json.loads(json.dumps(device))
    device_after_other_slot_change["material_systems"][0]["slots"][1].update({
        "assignment_revision": 2,
        "spool_id": 999,
        "source_ts": "2026-09-05T12:01:00Z",
    })
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding", lambda *_args: (local, binding)
    )
    inventories = iter([device, device_after_other_slot_change])
    monkeypatch.setattr(
        plugin_module,
        "_plugin_material_server_inventory",
        lambda *_args, **_kwargs: ({"printers": [next(inventories)]}, None),
    )
    desired_snapshot = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "slots": [{
            "material_slot_id": 71,
            "index": 5,
            "assignment_revision": 4,
            "preset": {"id": 41, "name": "PLA preset"},
            "spool": {"id": 301, "material_type": "PLA", "color_hex": "#12AB34"},
        }],
    }
    monkeypatch.setattr(
        plugin_module,
        "http_get_bridge_json",
        lambda *_args: (200, json.dumps(desired_snapshot).encode()),
    )
    captured_targets = []
    monkeypatch.setattr(
        plugin_module,
        "apply_bambu_material_targets",
        lambda _binding, targets, **_kwargs: (
            captured_targets.append(targets)
            or {"ok": True, "report": {"gcode_state": "IDLE"}}
        ),
    )
    monkeypatch.setattr(
        plugin_module,
        "build_bambu_bridge_snapshot",
        lambda *_args: {"snapshot": True},
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda *_args: (200, b"{}", None),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_bambu_material_result",
        lambda request_id, result: delivered.append((request_id, result)),
    )
    host_profiles = {41: {
        "name": "Loaded PLA",
        "filament_id": "GFL99",
        "setting_id": "GFSL99_01",
        "filament_type": "PLA",
        # The printer target must use the physical spool color below.
        "filament_colour": "#FF0000",
        "nozzle_temperature_range_low": "190",
        "nozzle_temperature_range_high": "230",
    }}

    catalog._do_bambu_material_immediate(
        "request-1", "assign", 3, 7, "token", host_profiles,
        commit, plugin_module.time.monotonic() + 20,
    )

    assert list(captured_targets[0]) == [5]
    assert captured_targets[0][5]["color_hex"] == "12AB34"
    assert captured_targets[0][5]["material"] == "PLA"
    assert captured_targets[0][5]["filament_id"] == "GFL99"
    assert delivered[0][1] == {
        "ok": True,
        "code": None,
        "applied": True,
        "observationUploaded": True,
        "operation": "assign",
        "physicalPrinterId": 3,
        "materialSystemId": 7,
    }

def test_bambu_immediate_assignment_rejects_stale_commit_before_lan(
    plugin_module, monkeypatch
):
    commit = _immediate_commit()
    stale = _immediate_device(revision=5)
    monkeypatch.setattr(
        plugin_module,
        "_bambu_local_binding",
        lambda *_args: (
            {"source_instance_id": "fixture-instance-123456"},
            {"physical_printer_id": 3, "material_system_id": 7,
             "bridge_token": "fhpb_fixture"},
        ),
    )
    monkeypatch.setattr(
        plugin_module,
        "_plugin_material_server_inventory",
        lambda *_args, **_kwargs: ({"printers": [stale]}, None),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_get_bridge_json",
        lambda *_args: pytest.fail("stale commit must stop before bridge or LAN reads"),
    )
    monkeypatch.setattr(
        plugin_module,
        "apply_bambu_material_targets",
        lambda *_args: pytest.fail("stale commit must not reach MQTT"),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog, "_deliver_bambu_material_result",
        lambda _request_id, result: delivered.append(result),
    )

    catalog._do_bambu_material_immediate(
        "stale", "assign", 3, 7, "token", {}, commit,
        plugin_module.time.monotonic() + 20,
    )

    assert delivered[0]["code"] == "stale_assignment"
    assert delivered[0]["applied"] is False

def test_bambu_immediate_assignment_rejects_wrong_spool_material(
    plugin_module, monkeypatch
):
    snapshot = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "slots": [{
            "material_slot_id": 71,
            "index": 1,
            "assignment_revision": 4,
            "preset": {"id": 41},
            "spool": {"id": 301, "material_type": "PETG", "color_hex": "#123456"},
        }],
    }
    monkeypatch.setattr(
        plugin_module,
        "http_get_bridge_json",
        lambda *_args: (200, json.dumps(snapshot).encode()),
    )
    target, error = plugin_module._bambu_committed_spool_target(
        {"physical_printer_id": 3, "material_system_id": 7,
         "bridge_token": "fhpb_fixture"},
        _immediate_commit(),
        {41: {
            "filament_id": "GFL99", "setting_id": "GFSL99_01",
            "filament_type": "PLA", "filament_colour": "#FFFFFF",
            "nozzle_temperature_range_low": 190,
            "nozzle_temperature_range_high": 230,
        }},
    )

    assert target is None
    assert error == "material_mismatch"

def test_bambu_refresh_forces_snapshot_upload_without_device_write(
    plugin_module, monkeypatch
):
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "bridge_token": "fhpb_fixture",
    }
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding",
        lambda *_args: ({"source_instance_id": "fixture-instance-123456"}, binding),
    )
    monkeypatch.setattr(
        plugin_module, "read_bambu_lan_snapshot",
        lambda *_args: ("SERIAL-1", {"gcode_state": "IDLE"}),
    )
    monkeypatch.setattr(
        plugin_module, "_prepare_bambu_observation",
        lambda *_args: (binding, "fixture-instance-123456"),
    )
    monkeypatch.setattr(
        plugin_module, "build_bambu_bridge_snapshot",
        lambda *_args: {"snapshot": True},
    )
    uploads = []
    monkeypatch.setattr(
        plugin_module, "http_post_bridge_json",
        lambda *args: (uploads.append(args) or (200, b"{}", None)),
    )
    monkeypatch.setattr(
        plugin_module, "_publish_bambu_json",
        lambda *_args: pytest.fail("refresh must never write to the printer"),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog, "_deliver_bambu_material_result",
        lambda _request_id, result: delivered.append(result),
    )

    catalog._do_bambu_material_immediate(
        "refresh", "refresh", 3, 7, "token", {}, None,
        plugin_module.time.monotonic() + 20,
    )

    assert len(uploads) == 1
    assert delivered[0]["ok"] is True
    assert delivered[0]["applied"] is False
    assert delivered[0]["observationUploaded"] is True

def test_bambu_write_with_failed_upload_is_reported_as_uncertain(
    plugin_module, monkeypatch
):
    commit = _immediate_commit()
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding",
        lambda *_args: (
            {"source_instance_id": "fixture-instance-123456"},
            {"physical_printer_id": 3, "material_system_id": 7,
             "bridge_token": "fhpb_fixture"},
        ),
    )
    monkeypatch.setattr(
        plugin_module, "_material_commit_context",
        lambda *_args: (_immediate_device(), {}, {}, None),
    )
    monkeypatch.setattr(
        plugin_module, "_bambu_committed_spool_target",
        lambda *_args: (_bambu_material_target(), None),
    )
    monkeypatch.setattr(
        plugin_module, "apply_bambu_material_targets",
        lambda *_args, **_kwargs: {"ok": True, "report": {"gcode_state": "IDLE"}},
    )
    monkeypatch.setattr(plugin_module, "build_bambu_bridge_snapshot", lambda *_args: {})
    monkeypatch.setattr(
        plugin_module, "http_post_bridge_json", lambda *_args: (0, b"", None)
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog, "_deliver_bambu_material_result",
        lambda _request_id, result: delivered.append(result),
    )

    catalog._do_bambu_material_immediate(
        "uncertain", "assign", 3, 7, "token", {}, commit,
        plugin_module.time.monotonic() + 20,
    )

    assert delivered[0]["ok"] is False
    assert delivered[0]["code"] == "snapshot_failed"
    assert delivered[0]["applied"] is True
    assert delivered[0]["observationUploaded"] is False

@pytest.mark.parametrize(
    "failure_code",
    ["printer_busy", "rfid_managed", "write_failed", "verification_failed"],
)
def test_bambu_immediate_boundary_never_turns_unconfirmed_write_into_delivery(
    plugin_module, monkeypatch, failure_code
):
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding",
        lambda *_args: (
            {"source_instance_id": "fixture-instance-123456"},
            {"physical_printer_id": 3, "material_system_id": 7,
             "bridge_token": "fhpb_fixture"},
        ),
    )
    monkeypatch.setattr(
        plugin_module, "_material_commit_context",
        lambda *_args: (_immediate_device(), {}, {}, None),
    )
    monkeypatch.setattr(
        plugin_module, "_bambu_committed_spool_target",
        lambda *_args: (_bambu_material_target(), None),
    )
    monkeypatch.setattr(
        plugin_module, "apply_bambu_material_targets",
        lambda *_args, **_kwargs: {"ok": False, "code": failure_code},
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog, "_deliver_bambu_material_result",
        lambda _request_id, result: delivered.append(result),
    )

    catalog._do_bambu_material_immediate(
        "failure", "assign", 3, 7, "token", {}, _immediate_commit(),
        plugin_module.time.monotonic() + 20,
    )

    assert delivered[0]["ok"] is False
    assert delivered[0]["code"] == failure_code
    assert delivered[0]["applied"] is False

def test_bambu_immediate_expired_request_never_reads_or_writes_lan(
    plugin_module, monkeypatch
):
    monkeypatch.setattr(
        plugin_module, "_bambu_local_binding",
        lambda *_args: (
            {"source_instance_id": "fixture-instance-123456"},
            {"physical_printer_id": 3, "material_system_id": 7,
             "bridge_token": "fhpb_fixture"},
        ),
    )
    monkeypatch.setattr(
        plugin_module, "_material_commit_context",
        lambda *_args: pytest.fail("expired request must not reload or touch LAN"),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog, "_deliver_bambu_material_result",
        lambda _request_id, result: delivered.append(result),
    )

    catalog._do_bambu_material_immediate(
        "expired", "assign", 3, 7, "token", {}, _immediate_commit(),
        plugin_module.time.monotonic() - 1,
    )

    assert delivered[0]["code"] == "expired"
    assert delivered[0]["applied"] is False

def test_bambu_material_preview_uses_the_bambu_bridge_source_for_inventory(
    plugin_module, monkeypatch
):
    global_source = "global-plugin-source-1234"
    bambu_source = "bambu-bridge-source-1234"
    local = {"source_instance_id": bambu_source}
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 7,
        "bridge_token": "fhpb_fixture",
    }
    events = []

    def local_binding(physical_printer_id, material_system_id):
        events.append(("binding", physical_printer_id, material_system_id))
        return local, binding

    requested_sources = []

    def inventory(path, token):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        source_instance_id = query["source_instance_id"][0]
        requested_sources.append(source_instance_id)
        events.append(("inventory", source_instance_id, token))
        return 200, {
            "source_instance_id": source_instance_id,
            "printers": [
                {
                    "id": 3,
                    "material_systems": [
                        {
                            "id": 7,
                            "provider": "bambu",
                            "slots": [],
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(plugin_module, "_bambu_local_binding", local_binding)
    monkeypatch.setattr(
        plugin_module, "plugin_source_instance_id", lambda: global_source
    )
    monkeypatch.setattr(plugin_module, "_filamenthub_json_get", inventory)
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _binding: ("SERIAL-1", _bambu_report(gcode_state="IDLE")),
    )
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_bambu_material_result",
        lambda request_id, result: delivered.append((request_id, result)),
    )

    catalog._do_bambu_material_action(
        "request-1", "preview", 3, 7, "plugin-token", {}
    )

    assert delivered[0][1]["ok"] is True
    assert events[:2] == [
        ("binding", 3, 7),
        ("inventory", bambu_source, "plugin-token"),
    ]

    inventory_result, inventory_error = plugin_module._happy_hare_server_inventory(
        "plugin-token"
    )
    assert inventory_error is None
    assert inventory_result["source_instance_id"] == global_source
    assert requested_sources == [bambu_source, global_source]

def test_bambu_material_preview_never_invents_an_unloaded_preset(plugin_module):
    assignments = [
        {
            "slot": 1,
            "preset_id": 41,
            "spool_id": 301,
            "source_ts": "2026-08-14T00:00:00Z",
        }
    ]

    changes, unresolved, targets = plugin_module._bambu_material_preview(
        _bambu_report(gcode_state="IDLE"), assignments, {}
    )

    assert changes == []
    assert unresolved == [{"slot": 1, "reason": "preset_not_loaded"}]
    assert targets == {}

def test_bambu_local_binding_is_private_and_replaceable(plugin_module, tmp_path, monkeypatch):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    identity = {"kind": "bambu_serial", "token": "a" * 64}

    plugin_module.configure_bambu_bridge(
        3, 4, "192.168.1.42", "local-secret", "SERIAL-1", "fhpb_first"
    )
    plugin_module.configure_bambu_bridge(
        3,
        5,
        "192.168.1.43",
        "new-secret",
        "SERIAL-2",
        "fhpb_second",
        identity,
    )

    stored = plugin_module.load_bambu_config()
    assert len(stored["printers"]) == 1
    assert stored["printers"][0]["material_system_id"] == 5
    assert stored["printers"][0]["access_code"] == "new-secret"
    assert stored["printers"][0]["bridge_token"] == "fhpb_second"
    assert stored["printers"][0]["device_identity"] == identity
    assert len(stored["source_instance_id"]) >= 16
    with pytest.raises(ValueError, match="already linked"):
        plugin_module.configure_bambu_bridge(
            8, 9, "192.168.1.44", "secret", "serial-2", "fhpb_duplicate"
        )
    with pytest.raises(ValueError, match="already linked"):
        plugin_module.configure_bambu_bridge(
            8,
            9,
            "192.168.1.44",
            "secret",
            "OTHER-SERIAL",
            "fhpb_duplicate",
            identity,
        )
    with pytest.raises(ValueError, match="invalid serial"):
        plugin_module.configure_bambu_bridge(
            9, 9, "192.168.1.44", "secret", "device/+/report", "fhpb_bad"
        )
    assert plugin_module.remove_bambu_bridge(3)
    assert plugin_module.load_bambu_config()["printers"] == []

@pytest.mark.parametrize("rejected_path", ["/printer-bridge/snapshot", "/printer-bridge/heartbeat"])
def test_bambu_runtime_invalidates_only_server_token_after_rejection(
    plugin_module, tmp_path, monkeypatch, rejected_path
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3, 5, "192.168.1.43", "local-secret", "SERIAL-2", "fhpb_revoked",
        plugin_module._bambu_device_identity("a" * 64, "SERIAL-2"),
    )
    runtime = plugin_module.BambuBridgeRuntime()
    monkeypatch.setattr(
        runtime,
        "_stream_observation",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(runtime, "_record_usage", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda path, _token, _payload: (401 if path == rejected_path else 200, b"", None),
    )
    monkeypatch.setattr(plugin_module, "http_get_bridge_json", lambda *_args: (404, b""))

    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: True)
    clock = iter(range(0, 10000, 1000))
    monkeypatch.setattr(plugin_module.time, "monotonic", lambda: next(clock))
    runtime._run()

    stored = plugin_module.load_bambu_config()["printers"]
    assert len(stored) == 1
    assert stored[0]["bridge_token"] == ""
    assert stored[0]["host"] == "192.168.1.43"
    assert stored[0]["access_code"] == "local-secret"
    assert stored[0]["serial"] == "SERIAL-2"
    assert stored[0]["device_identity"] == plugin_module._bambu_device_identity("a" * 64, "SERIAL-2")


def test_bambu_token_invalidation_is_compare_and_swap(plugin_module, tmp_path, monkeypatch):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3, 5, "192.168.1.43", "local-secret", "SERIAL-2", "fhpb_current"
    )

    assert not plugin_module.invalidate_bambu_bridge_token(3, "fhpb_stale")
    assert plugin_module.load_bambu_config()["printers"][0]["bridge_token"] == "fhpb_current"
    assert plugin_module.invalidate_bambu_bridge_token(3, "fhpb_current")
    stored = plugin_module.load_bambu_config()["printers"][0]
    assert stored["bridge_token"] == ""
    assert stored["access_code"] == "local-secret"


def test_bambu_config_diagnostic_does_not_overwrite_corrupt_file(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    target.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))

    payload, status = plugin_module.load_bambu_config_diagnostic()
    assert status == "corrupt"
    assert payload["printers"] == []
    with pytest.raises(ValueError, match="bambu_local_config_corrupt"):
        plugin_module.configure_bambu_bridge(
            3, 5, "192.168.1.43", "local-secret", "SERIAL-2", "fhpb_new"
        )
    assert target.read_text(encoding="utf-8") == "{broken"

def test_bambu_runtime_deduplicates_stable_snapshots_and_uses_heartbeat(
    plugin_module, monkeypatch
):
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 5,
        "bridge_token": "fhpb_live",
    }
    active = {"source_instance_id": "fixture-instance-0001", "printers": [binding]}
    configs = iter([active, active, active, {"source_instance_id": "x", "printers": []}])
    times = iter([1000.0, 1030.0, 1121.0])
    posts = []

    monkeypatch.setattr(plugin_module, "load_bambu_config", lambda: next(configs))
    runtime = plugin_module.BambuBridgeRuntime()
    monkeypatch.setattr(
        runtime,
        "_stream_observation",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(runtime, "_record_usage", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(plugin_module.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda path, _token, _payload: posts.append(path) or (200, b"", None),
    )
    monkeypatch.setattr(
        plugin_module,
        "_prepare_bambu_observation",
        lambda config, serial: (
            {**config, "serial": serial},
            active["source_instance_id"],
        ),
    )

    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: False)
    runtime._run()

    assert posts == ["/printer-bridge/snapshot", "/printer-bridge/heartbeat"]

def test_bambu_runtime_fails_closed_when_the_printer_serial_changes(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    identity = plugin_module._bambu_device_identity("1" * 64, "EXPECTED-SERIAL")
    plugin_module.configure_bambu_bridge(
        3,
        5,
        "192.168.1.43",
        "local-secret",
        "EXPECTED-SERIAL",
        "fhpb_live",
        identity,
    )
    runtime = plugin_module.BambuBridgeRuntime()
    monkeypatch.setattr(
        runtime,
        "_stream_observation",
        lambda _config: ("OTHER-SERIAL", _bambu_report()),
    )
    monkeypatch.setattr(runtime, "_record_usage", lambda *_args, **_kwargs: None)
    posts = []
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda path, _token, _payload: posts.append(path) or (200, b"", None),
    )

    waits = 0

    def wait(_timeout):
        nonlocal waits
        waits += 1
        if waits > 1:
            runtime._stop.set()
        return False

    monkeypatch.setattr(runtime._wake, "wait", wait)
    runtime._run()

    assert posts == []
    assert plugin_module.load_bambu_config()["printers"][0]["serial"] == "EXPECTED-SERIAL"

def test_bambu_legacy_binding_learns_unique_serial_without_new_server_endpoint(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3, 5, "192.168.1.43", "local-secret", "", "fhpb_legacy"
    )
    monkeypatch.setattr(plugin_module, "http_get_bridge_json", lambda *_args: (404, b""))

    binding = plugin_module.load_bambu_config()["printers"][0]
    prepared, source_instance_id = plugin_module._prepare_bambu_observation(
        binding,
        "DISCOVERED-SERIAL",
    )

    assert prepared["serial"] == "DISCOVERED-SERIAL"
    assert "device_identity" not in prepared
    assert len(source_instance_id) >= 16
    assert plugin_module.load_bambu_config()["printers"][0] == prepared

def test_bambu_observation_persists_private_identity_without_uploading_serial(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3, 5, "192.168.1.43", "local-secret", "", "fhpb_live"
    )
    discovery_key = "2" * 64
    monkeypatch.setattr(
        plugin_module,
        "http_get_bridge_json",
        lambda path, token: (
            200,
            json.dumps({"printer_discovery_key": discovery_key}).encode("utf-8"),
        ),
    )

    binding = plugin_module.load_bambu_config()["printers"][0]
    prepared, source_instance_id = plugin_module._prepare_bambu_observation(
        binding,
        "PRIVATE-SERIAL",
    )
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        prepared,
        source_instance_id,
        _bambu_report(),
    )

    assert snapshot["device_identity"] == plugin_module._bambu_device_identity(
        discovery_key,
        "PRIVATE-SERIAL",
    )
    assert "PRIVATE-SERIAL" not in json.dumps(snapshot)
    assert "PRIVATE-SERIAL" not in json.dumps(snapshot["device_identity"])

def test_bambu_discovered_serial_cannot_claim_an_existing_local_printer(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3, 5, "192.168.1.43", "first-secret", "SERIAL-1", "fhpb_first"
    )
    plugin_module.configure_bambu_bridge(
        4, 6, "192.168.1.44", "second-secret", "", "fhpb_second"
    )
    monkeypatch.setattr(plugin_module, "http_get_bridge_json", lambda *_args: (404, b""))

    second = plugin_module.load_bambu_config()["printers"][1]
    with pytest.raises(ValueError, match="already linked"):
        plugin_module._prepare_bambu_observation(second, "serial-1")

    stored = plugin_module.load_bambu_config()["printers"]
    assert stored[1]["serial"] == ""

def test_bambu_runtime_spreads_automatic_startup_but_wake_interrupts_it(
    plugin_module, monkeypatch
):
    waits = []
    runtime = plugin_module.BambuBridgeRuntime()

    def wait(timeout):
        waits.append(timeout)
        return True

    monkeypatch.setattr(runtime._wake, "wait", wait)
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: {"source_instance_id": "fixture", "printers": []},
    )
    monkeypatch.setattr(plugin_module.random, "uniform", lambda lower, upper: upper)

    runtime._run()

    assert waits == [plugin_module.BAMBU_STARTUP_JITTER_SECONDS]

def test_bambu_runtime_stop_interrupts_startup_without_polling(
    plugin_module, monkeypatch
):
    runtime = plugin_module.BambuBridgeRuntime()
    original_wait = runtime._wake.wait
    waiting = threading.Event()
    reads = []

    def wait(timeout):
        waiting.set()
        return original_wait(timeout)

    monkeypatch.setattr(runtime._wake, "wait", wait)
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: reads.append(True)
        or {"source_instance_id": "fixture", "printers": []},
    )
    monkeypatch.setattr(
        plugin_module.random,
        "uniform",
        lambda _lower, _upper: plugin_module.BAMBU_STARTUP_JITTER_SECONDS,
    )

    runtime.start()
    assert waiting.wait(2)
    runtime.stop(wait_timeout=2)

    assert reads == []
    assert runtime._thread is None

def test_bambu_runtime_does_not_upload_after_stop_during_lan_read(
    plugin_module, monkeypatch
):
    runtime = plugin_module.BambuBridgeRuntime()
    read_started = threading.Event()
    release_read = threading.Event()
    posts = []
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 5,
        "bridge_token": "fhpb_live",
    }

    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: False)
    monkeypatch.setattr(plugin_module.random, "uniform", lambda lower, _upper: lower)
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: {
            "source_instance_id": "fixture-instance-0001",
            "printers": [binding],
        },
    )

    def read_snapshot(_config):
        read_started.set()
        assert release_read.wait(2)
        return "SERIAL-2", _bambu_report()

    monkeypatch.setattr(runtime, "_stream_observation", read_snapshot)
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda path, _token, _payload: posts.append(path) or (200, b"", None),
    )

    runtime.start()
    assert read_started.wait(2)
    runtime.stop(wait_timeout=0)
    release_read.set()
    runtime.stop(wait_timeout=2)

    assert posts == []
    assert runtime._thread is None

def test_bambu_runtime_stop_during_connect_prevents_tls_and_mqtt(
    plugin_module, monkeypatch
):
    runtime = plugin_module.BambuBridgeRuntime()
    connect_started = threading.Event()
    connect_release = threading.Event()
    tls_started = []
    binding = {
        "physical_printer_id": 3,
        "material_system_id": 5,
        "host": "printer.local",
        "access_code": "local-secret",
        "serial": "SERIAL-2",
        "bridge_token": "fhpb_live",
    }

    class RawSocket:
        closed = False

        def settimeout(self, _timeout):
            return None

        def connect(self, _sockaddr):
            connect_started.set()
            assert connect_release.wait(2)

        def close(self):
            self.closed = True

    class TlsContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, *_args, **_kwargs):
            tls_started.append(True)
            raise AssertionError("retired observer started TLS")

    raw = RawSocket()
    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: False)
    monkeypatch.setattr(plugin_module.random, "uniform", lambda lower, _upper: lower)
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: {"source_instance_id": "fixture-instance-0001", "printers": [binding]},
    )
    monkeypatch.setattr(
        plugin_module,
        "_resolved_bambu_address",
        lambda _host: (2, 1, 6, ("192.168.1.42", 8883)),
    )
    monkeypatch.setattr(plugin_module.socket, "socket", lambda *_args: raw)
    monkeypatch.setattr(plugin_module.ssl, "SSLContext", lambda *_args: TlsContext())

    runtime.start()
    assert connect_started.wait(2)
    runtime.stop(wait_timeout=0)
    connect_release.set()
    runtime.stop(wait_timeout=2)

    assert tls_started == []
    assert raw.closed is True
    assert runtime._thread is None

def test_bambu_runtime_restarts_after_previous_generation_finishes(
    plugin_module, monkeypatch
):
    runtime = plugin_module.BambuBridgeRuntime()
    first_read_started = threading.Event()
    release_first_read = threading.Event()
    second_read_finished = threading.Event()
    read_count = 0
    read_lock = threading.Lock()

    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: False)
    monkeypatch.setattr(plugin_module.random, "uniform", lambda lower, _upper: lower)

    def load_config():
        nonlocal read_count
        with read_lock:
            read_count += 1
            current_read = read_count
        if current_read == 1:
            first_read_started.set()
            assert release_first_read.wait(2)
        else:
            second_read_finished.set()
        return {"source_instance_id": "fixture", "printers": []}

    monkeypatch.setattr(plugin_module, "load_bambu_config", load_config)

    runtime.start()
    assert first_read_started.wait(2)
    runtime.stop(wait_timeout=0)
    runtime.start()
    release_first_read.set()

    assert second_read_finished.wait(2)
    runtime.stop(wait_timeout=2)
    assert read_count == 2
    assert runtime._thread is None

def test_bambu_pair_is_revoked_when_local_binding_cannot_be_persisted(
    plugin_module, monkeypatch
):
    monkeypatch.setattr(plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42")
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "load_bambu_config",
        lambda: {"source_instance_id": "fixture-instance-0001", "printers": []},
    )
    monkeypatch.setattr(plugin_module, "save_bambu_config", lambda _payload: None)
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: (
            200,
            json.dumps({"bridge_token": "fhpb_fresh-token", "physical_printer_id": 3, "material_system_id": 5}).encode("utf-8"),
        ),
    )
    monkeypatch.setattr(
        plugin_module,
        "configure_bambu_bridge",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )
    revoked = []
    removed = []
    monkeypatch.setattr(
        plugin_module,
        "revoke_fresh_bridge_token",
        lambda token: revoked.append(("/printer-bridge/connection", token)) or 204,
    )
    monkeypatch.setattr(
        plugin_module,
        "remove_bambu_bridge",
        lambda physical_printer_id: removed.append(physical_printer_id) or True,
    )
    monkeypatch.setattr(plugin_module, "ui_text", lambda key: key)
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_notice",
        lambda text, status="info": delivered.append((text, status)),
    )

    catalog._do_configure_bambu(3, 5, "printer.local", "secret", "SERIAL-2", "pair-code")

    assert revoked == [("/printer-bridge/connection", "fhpb_fresh-token")]
    assert removed == []
    assert delivered == [("bambuInvalid", "error")]

@pytest.mark.parametrize(
    "statuses,expected,attempts",
    [
        ([0, 0, 204], 204, 3),
        ([0, 0, 0], 0, 3),
        ([401], 401, 1),
    ],
)
def test_fresh_bambu_token_revoke_has_bounded_retry(
    plugin_module, monkeypatch, tmp_path, statuses, expected, attempts
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    remaining = iter(statuses)
    calls = []

    def delete(path, token, allow_retired_generation=False):
        calls.append((path, token, allow_retired_generation))
        return next(remaining)

    monkeypatch.setattr(plugin_module, "_http_delete_bridge", delete)

    assert plugin_module.revoke_fresh_bridge_token("fhpb_fresh") == expected
    assert calls == [
        ("/printer-bridge/connection", "fhpb_fresh", True)
    ] * attempts
    pending = plugin_module._load_pending_bambu_revokes()
    if expected in {204, 401}:
        assert pending == []
    else:
        assert len(pending) == 1
        assert pending[0]["token"] == "fhpb_fresh"
        assert set(pending[0]) == {
            "token",
            "created_at",
            "next_retry_at",
            "attempts",
        }

@pytest.mark.parametrize("success_status", [204, 401])
def test_pending_bambu_revoke_retries_fixed_endpoint_and_clears_on_success(
    plugin_module, monkeypatch, tmp_path, success_status
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    config_path = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(config_path))
    now = 2_000_000_000.0
    assert plugin_module.queue_fresh_bambu_revoke(
        "fhpb_retired", now=now, attempts=3
    )
    plugin_module.configure_bambu_bridge(
        3, 5, "current.local", "current-secret", "SERIAL-2", "fhpb_current"
    )
    current = plugin_module.load_bambu_config()
    calls = []

    def delete(path, token, allow_retired_generation=False):
        calls.append((path, token, allow_retired_generation))
        return success_status

    monkeypatch.setattr(plugin_module, "_http_delete_bridge", delete)

    outcome = plugin_module.retry_pending_bambu_revokes(
        now=now + plugin_module.BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS
    )

    assert outcome == {"retried": 1, "remaining": 0}
    assert calls == [
        ("/printer-bridge/connection", "fhpb_retired", True)
    ]
    assert plugin_module._load_pending_bambu_revokes(now=now + 61) == []
    assert plugin_module.load_bambu_config() == current

@pytest.mark.parametrize("state_kind", ["corrupt", "oversized"])
def test_pending_bambu_revoke_state_fails_closed_and_is_sanitized(
    plugin_module, monkeypatch, tmp_path, state_kind
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    now = 2_000_000_000.0
    if state_kind == "corrupt":
        state_path.write_text("{broken", encoding="utf-8")
    else:
        state_path.write_bytes(
            b"x" * (plugin_module.BAMBU_REVOKE_STATE_MAX_BYTES + 1)
        )
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "_http_delete_bridge",
        lambda *_args, **_kwargs: calls.append(True) or 204,
    )

    assert plugin_module.retry_pending_bambu_revokes(now=now) == {
        "retried": 0,
        "remaining": 0,
    }
    assert calls == []
    assert json.loads(state_path.read_text(encoding="utf-8")) == {
        "version": 1,
        "pending": [],
    }

def test_old_pending_bambu_revoke_is_not_dropped_without_server_expiry(
    plugin_module, monkeypatch, tmp_path
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    now = 2_000_000_000.0
    state_path.write_text(
        json.dumps(
            {
                "version": 1,
                "pending": [
                    {
                        "token": "fhpb_old-pending",
                        "created_at": now - 10 * 365 * 24 * 60 * 60,
                        "next_retry_at": now - 1,
                        "attempts": 300,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "_http_delete_bridge",
        lambda path, token, allow_retired_generation=False: calls.append(
            (path, token, allow_retired_generation)
        )
        or 204,
    )

    assert len(plugin_module._load_pending_bambu_revokes(now=now)) == 1
    assert plugin_module.retry_pending_bambu_revokes(now=now) == {
        "retried": 1,
        "remaining": 0,
    }
    assert calls == [
        ("/printer-bridge/connection", "fhpb_old-pending", True)
    ]

def test_pending_bambu_revoke_rejects_unbounded_or_non_bridge_tokens(
    plugin_module, monkeypatch, tmp_path
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))

    assert not plugin_module.queue_fresh_bambu_revoke("account-token")
    assert not plugin_module.queue_fresh_bambu_revoke("fhpb_" + "x" * 300)
    assert not state_path.exists()

def test_pending_bambu_revoke_state_is_written_private_and_minimal(
    plugin_module, monkeypatch, tmp_path
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    writes = []
    original_write = plugin_module._write_bytes_atomic_unchecked

    def write(path, payload, mode=None):
        writes.append((path, json.loads(payload.decode("utf-8")), mode))
        return original_write(path, payload, mode=mode)

    monkeypatch.setattr(plugin_module, "_write_bytes_atomic_unchecked", write)

    assert plugin_module.queue_fresh_bambu_revoke(
        "fhpb_private", now=2_000_000_000.0
    )
    assert len(writes) == 1
    path, payload, mode = writes[0]
    assert path == str(state_path)
    assert mode == 0o600
    assert set(payload) == {"version", "pending"}
    assert set(payload["pending"][0]) == {
        "token",
        "created_at",
        "next_retry_at",
        "attempts",
    }

def test_pending_bambu_revoke_queue_never_evicts_when_full(
    plugin_module, monkeypatch, tmp_path
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    now = 2_000_000_000.0
    tokens = [
        "fhpb_pending-%02d" % index
        for index in range(plugin_module.BAMBU_REVOKE_MAX_PENDING)
    ]
    for token in tokens:
        assert plugin_module.queue_fresh_bambu_revoke(token, now=now)

    assert not plugin_module.can_queue_fresh_bambu_revoke(now=now)
    assert not plugin_module.queue_fresh_bambu_revoke(
        "fhpb_would-be-lost", now=now
    )
    assert [
        item["token"]
        for item in plugin_module._load_pending_bambu_revokes(now=now)
    ] == tokens

def test_full_revoke_queue_rejects_pair_before_consuming_code(
    plugin_module, monkeypatch, tmp_path
):
    state_path = tmp_path / ".fh_bambu_revoke.json"
    config_path = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_FILE", str(state_path))
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(config_path))
    now = time.time()
    for index in range(plugin_module.BAMBU_REVOKE_MAX_PENDING):
        assert plugin_module.queue_fresh_bambu_revoke(
            "fhpb_pending-%02d" % index, now=now
        )
    monkeypatch.setattr(
        plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42"
    )
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    pair_calls = []
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: pair_calls.append(True) or (500, b""),
    )
    notices = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_notice",
        lambda text, status="info": notices.append((text, status)),
    )

    catalog._do_configure_bambu(
        3, 5, "printer.local", "secret", "SERIAL-2", "one-time-code"
    )

    assert pair_calls == []
    assert len(plugin_module._load_pending_bambu_revokes(now=now)) == (
        plugin_module.BAMBU_REVOKE_MAX_PENDING
    )
    assert notices[-1][1] == "error"

def test_enqueue_during_lifecycle_retries_without_reload(
    plugin_module, monkeypatch, tmp_path
):
    scheduler = _active_revoke_scheduler(
        plugin_module, monkeypatch, tmp_path
    )
    monkeypatch.setattr(
        plugin_module, "BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS", 0.02
    )
    revoked = threading.Event()
    monkeypatch.setattr(
        plugin_module,
        "_http_delete_bridge",
        lambda *_args, **_kwargs: revoked.set() or 204,
    )
    scheduler.start()
    try:
        assert plugin_module.queue_fresh_bambu_revoke("fhpb_live-enqueue")
        assert revoked.wait(2)
        deadline = time.time() + 2
        while plugin_module._load_pending_bambu_revokes() and time.time() < deadline:
            time.sleep(0.01)
        assert plugin_module._load_pending_bambu_revokes() == []
    finally:
        scheduler.stop()

def test_failed_scheduled_revoke_reschedules_with_backoff(
    plugin_module, monkeypatch, tmp_path
):
    scheduler = _active_revoke_scheduler(
        plugin_module, monkeypatch, tmp_path
    )
    monkeypatch.setattr(
        plugin_module, "BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS", 0.01
    )
    monkeypatch.setattr(plugin_module, "BAMBU_REVOKE_BACKOFF_MAX_SECONDS", 0.03)
    calls = []
    revoked = threading.Event()

    def delete(*_args, **_kwargs):
        calls.append(time.monotonic())
        if len(calls) <= plugin_module.BAMBU_REVOKE_ATTEMPTS:
            return 0
        revoked.set()
        return 204

    monkeypatch.setattr(plugin_module, "_http_delete_bridge", delete)
    scheduler.start()
    try:
        assert plugin_module.queue_fresh_bambu_revoke("fhpb_retry-backoff")
        assert revoked.wait(2)
        assert len(calls) == plugin_module.BAMBU_REVOKE_ATTEMPTS + 1
        assert calls[-1] > calls[plugin_module.BAMBU_REVOKE_ATTEMPTS - 1]
    finally:
        scheduler.stop()

def test_revoke_scheduler_stop_cancels_waiting_retry(
    plugin_module, monkeypatch, tmp_path
):
    scheduler = _active_revoke_scheduler(
        plugin_module, monkeypatch, tmp_path
    )
    monkeypatch.setattr(
        plugin_module, "BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS", 0.25
    )
    calls = []
    monkeypatch.setattr(
        plugin_module,
        "_http_delete_bridge",
        lambda *_args, **_kwargs: calls.append(True) or 204,
    )
    scheduler.start()
    assert plugin_module.queue_fresh_bambu_revoke("fhpb_cancel-on-unload")
    scheduler.stop()
    time.sleep(0.35)

    assert calls == []
    assert len(plugin_module._load_pending_bambu_revokes()) == 1

def test_revoke_scheduler_stop_during_delete_does_not_start_next_token(
    plugin_module, monkeypatch, tmp_path
):
    scheduler = _active_revoke_scheduler(
        plugin_module, monkeypatch, tmp_path
    )
    now = time.time()
    state_path = Path(plugin_module.BAMBU_REVOKE_FILE)
    state_path.write_text(
        json.dumps(
            {
                "version": 1,
                "pending": [
                    {
                        "token": "fhpb_first-due",
                        "created_at": now - 10,
                        "next_retry_at": now - 1,
                        "attempts": 3,
                    },
                    {
                        "token": "fhpb_second-due",
                        "created_at": now - 10,
                        "next_retry_at": now - 1,
                        "attempts": 3,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    first_started = threading.Event()
    first_release = threading.Event()
    calls = []

    def delete(_path, token, allow_retired_generation=False):
        calls.append((token, allow_retired_generation))
        if token == "fhpb_first-due":
            first_started.set()
            assert first_release.wait(2)
            return 204
        raise AssertionError("scheduler started a new token after stop")

    monkeypatch.setattr(plugin_module, "_http_delete_bridge", delete)
    scheduler.start()
    assert first_started.wait(2)
    scheduler.stop()
    first_release.set()
    deadline = time.time() + 2
    while scheduler._running and time.time() < deadline:
        time.sleep(0.01)

    assert scheduler._running is False
    assert calls == [("fhpb_first-due", True)]
    pending = plugin_module._load_pending_bambu_revokes()
    assert [item["token"] for item in pending] == ["fhpb_second-due"]

def test_revoke_scheduler_restores_pending_retry_on_reload(
    plugin_module, monkeypatch, tmp_path
):
    scheduler = _active_revoke_scheduler(
        plugin_module, monkeypatch, tmp_path
    )
    monkeypatch.setattr(
        plugin_module, "BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS", 0.02
    )
    monkeypatch.setattr(plugin_module, "_PLUGIN_RUNTIME_ACTIVE", False)
    assert plugin_module.queue_fresh_bambu_revoke("fhpb_restore-on-load")
    revoked = threading.Event()
    monkeypatch.setattr(
        plugin_module,
        "_http_delete_bridge",
        lambda *_args, **_kwargs: revoked.set() or 204,
    )
    monkeypatch.setattr(plugin_module, "_PLUGIN_RUNTIME_ACTIVE", True)

    scheduler.start()
    try:
        assert revoked.wait(2)
        deadline = time.time() + 2
        while plugin_module._load_pending_bambu_revokes() and time.time() < deadline:
            time.sleep(0.01)
        assert plugin_module._load_pending_bambu_revokes() == []
    finally:
        scheduler.stop()

def test_bambu_pair_is_revoked_after_unload_before_local_persist(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        9,
        10,
        "existing.local",
        "existing-secret",
        "EXISTING-SERIAL",
        "fhpb_existing",
    )
    existing = plugin_module.load_bambu_config()["printers"]
    monkeypatch.setattr(
        plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42"
    )
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: (
            200,
            json.dumps(
                {
                    "bridge_token": "fhpb_fresh-token",
                    "physical_printer_id": 3,
                    "material_system_id": 5,
                    "printer_discovery_key": "1" * 64,
                }
            ).encode("utf-8"),
        ),
    )
    persist_entered = threading.Event()
    persist_release = threading.Event()
    original_configure = plugin_module.configure_bambu_bridge

    def blocked_configure(*args, **kwargs):
        persist_entered.set()
        assert persist_release.wait(2)
        return original_configure(*args, **kwargs)

    monkeypatch.setattr(plugin_module, "configure_bambu_bridge", blocked_configure)
    revoked = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def getcode(self):
            return 204

    def urlopen(request, **_kwargs):
        revoked.append(
            (
                request.full_url,
                request.get_header("X-filamenthub-bridge-token"),
                request.get_method(),
            )
        )
        return Response()

    monkeypatch.setattr(plugin_module.urllib.request, "urlopen", urlopen)
    worker = plugin_module.ReusableDaemonWorker(
        "filamenthub-bambu-pair-worker", idle_timeout=0.2
    )
    monkeypatch.setattr(plugin_module, "BACKGROUND_WORKER", worker)
    finished = threading.Event()
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_notice", lambda *_args, **_kwargs: None)

    def configure_job():
        try:
            catalog._do_configure_bambu(
                3, 5, "printer.local", "secret", "SERIAL-2", "pair-code"
            )
        finally:
            finished.set()

    assert worker.submit(configure_job)
    assert persist_entered.wait(2)
    worker.stop(wait_timeout=0)
    worker.activate()
    persist_release.set()

    assert finished.wait(2)
    assert revoked == [
        (
            plugin_module.API_BASE + "/printer-bridge/connection",
            "fhpb_fresh-token",
            "DELETE",
        )
    ]
    assert plugin_module.load_bambu_config()["printers"] == existing
    worker.stop()

def test_bambu_pair_preserves_lan_when_unload_follows_atomic_write(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    plugin_module.configure_bambu_bridge(
        3,
        4,
        "old.local",
        "old-secret",
        "OLD-SERIAL",
        "fhpb_old",
    )
    monkeypatch.setattr(
        plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42"
    )
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("NEW-SERIAL", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: (
            200,
            json.dumps(
                {
                    "bridge_token": "fhpb_fresh-token",
                    "physical_printer_id": 3,
                    "material_system_id": 5,
                    "printer_discovery_key": "1" * 64,
                }
            ).encode("utf-8"),
        ),
    )
    persist_entered = threading.Event()
    persist_release = threading.Event()
    original_replace = plugin_module.os.replace

    def replace(source, destination):
        payload = Path(source).read_bytes()
        if (
            Path(destination) == target
            and b"fhpb_fresh-token" in payload
            and not persist_entered.is_set()
        ):
            persist_entered.set()
            assert persist_release.wait(2)
        return original_replace(source, destination)

    monkeypatch.setattr(plugin_module.os, "replace", replace)
    revoked = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def getcode(self):
            return 204

    def urlopen(request, **_kwargs):
        revoked.append(
            (
                request.full_url,
                request.get_header("X-filamenthub-bridge-token"),
                request.get_method(),
            )
        )
        return Response()

    monkeypatch.setattr(plugin_module.urllib.request, "urlopen", urlopen)
    worker = plugin_module.ReusableDaemonWorker(
        "filamenthub-bambu-atomic-pair-worker", idle_timeout=0.2
    )
    monkeypatch.setattr(plugin_module, "BACKGROUND_WORKER", worker)
    finished = threading.Event()
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_notice", lambda *_args, **_kwargs: None)

    def configure_job():
        try:
            catalog._do_configure_bambu(
                3, 5, "new.local", "new-secret", "NEW-SERIAL", "pair-code"
            )
        finally:
            finished.set()

    assert worker.submit(configure_job)
    assert persist_entered.wait(2)
    worker.stop(wait_timeout=0)
    worker.activate()
    persist_release.set()

    assert finished.wait(2)
    assert revoked == [
        (
            plugin_module.API_BASE + "/printer-bridge/connection",
            "fhpb_fresh-token",
            "DELETE",
        )
    ]
    stored = plugin_module.load_bambu_config()["printers"][0]
    assert stored["host"] == "new.local"
    assert stored["access_code"] == "new-secret"
    assert stored["serial"] == "NEW-SERIAL"
    assert stored["bridge_token"] == ""
    worker.stop()

def test_bambu_pair_response_after_unload_cannot_restart_observer(
    plugin_module, tmp_path, monkeypatch
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    monkeypatch.setattr(
        plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42"
    )
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args, **_kwargs: (
            200,
            json.dumps(
                {
                    "bridge_token": "fhpb_fresh-token",
                    "physical_printer_id": 3,
                    "material_system_id": 5,
                    "printer_discovery_key": "2" * 64,
                }
            ).encode("utf-8"),
        ),
    )
    snapshot_started = threading.Event()
    snapshot_release = threading.Event()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def getcode(self):
            return 200

        def read(self, _size=-1):
            snapshot_started.set()
            assert snapshot_release.wait(2)
            return b"{}"

    monkeypatch.setattr(
        plugin_module.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: Response(),
    )
    wakes = []
    monkeypatch.setattr(
        plugin_module.BAMBU_BRIDGE_RUNTIME,
        "wake",
        lambda: wakes.append(True),
    )
    worker = plugin_module.ReusableDaemonWorker(
        "filamenthub-bambu-response-worker", idle_timeout=0.2
    )
    monkeypatch.setattr(plugin_module, "BACKGROUND_WORKER", worker)
    finished = threading.Event()
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_notice", lambda *_args, **_kwargs: None)

    def configure_job():
        try:
            catalog._do_configure_bambu(
                3, 5, "printer.local", "secret", "SERIAL-2", "pair-code"
            )
        finally:
            finished.set()

    assert worker.submit(configure_job)
    assert snapshot_started.wait(2)
    worker.stop(wait_timeout=0)
    worker.activate()
    snapshot_release.set()

    assert finished.wait(2)
    assert wakes == []
    worker.stop()

@pytest.mark.parametrize("paired_printer,paired_system", [(3, 5), (4, 5), (3, 6)])
def test_fresh_bambu_pair_and_first_snapshot_share_one_source_identity(
    plugin_module, tmp_path, monkeypatch, paired_printer, paired_system
):
    monkeypatch.setattr(plugin_module, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        plugin_module, "SYNC_STATE_FILE", str(tmp_path / ".fh_sync.json")
    )
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    monkeypatch.setattr(plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42")
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    captured = {}
    discovery_key = "3" * 64

    def pair(_path, _token, payload):
        captured["pair_source"] = payload["source_instance_id"]
        captured["pair_payload"] = payload
        return 200, json.dumps(
            {
                "bridge_token": "fhpb_fresh-token",
                "physical_printer_id": paired_printer,
                "material_system_id": paired_system,
                "printer_discovery_key": discovery_key,
            }
        ).encode("utf-8")

    def snapshot(_path, _token, payload):
        captured["snapshot_source"] = payload["source_instance_id"]
        captured["snapshot_payload"] = payload
        return 200, b"{}", None

    monkeypatch.setattr(plugin_module, "http_post_json", pair)
    revoked = []
    monkeypatch.setattr(
        plugin_module,
        "revoke_fresh_bridge_token",
        lambda token: revoked.append(("/printer-bridge/connection", token)) or 204,
    )
    monkeypatch.setattr(plugin_module, "http_post_bridge_json", snapshot)
    monkeypatch.setattr(plugin_module.BAMBU_BRIDGE_RUNTIME, "wake", lambda: None)
    monkeypatch.setattr(plugin_module, "ui_text", lambda key: key)
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_notice",
        lambda text, status="info": delivered.append((text, status)),
    )

    previous = []
    if (paired_printer, paired_system) != (3, 5):
        plugin_module.configure_bambu_bridge(3, 5, "previous.local", "old-secret", "OLD-SERIAL", "fhpb_previous")
        previous = plugin_module.load_bambu_config()["printers"]
    catalog._do_configure_bambu(3, 5, "printer.local", "secret", "", "pair-code")

    if (paired_printer, paired_system) != (3, 5):
        assert revoked == [("/printer-bridge/connection", "fhpb_fresh-token")]
        assert "snapshot_source" not in captured
        assert plugin_module.load_bambu_config()["printers"] == previous
        assert delivered == [("bambuPairingFailed", "error")]
        return
    assert revoked == []
    assert captured["pair_source"] == captured["snapshot_source"]
    assert "SERIAL-2" not in json.dumps(captured["pair_payload"])
    assert "SERIAL-2" not in json.dumps(captured["snapshot_payload"])
    assert captured["snapshot_payload"]["device_identity"] == (
        plugin_module._bambu_device_identity(discovery_key, "SERIAL-2")
    )
    stored = plugin_module.load_bambu_config()
    assert stored["source_instance_id"] == captured["pair_source"]
    assert len(stored["printers"]) == 1
    assert stored["printers"][0]["device_identity"] == (
        captured["snapshot_payload"]["device_identity"]
    )
    assert delivered == [("bambuSaved", "success")]

@pytest.mark.parametrize("snapshot_status", [401, 409])
def test_bambu_initial_snapshot_rejection_keeps_lan_credentials(
    plugin_module, tmp_path, monkeypatch, snapshot_status
):
    target = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(target))
    monkeypatch.setattr(plugin_module, "_resolved_bambu_address", lambda _host: "192.168.1.42")
    monkeypatch.setattr(
        plugin_module,
        "read_bambu_lan_snapshot",
        lambda _config: ("SERIAL-2", _bambu_report()),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_json",
        lambda *_args: (
            200,
            json.dumps(
                {
                    "bridge_token": "fhpb_conflict",
                    "physical_printer_id": 3,
                    "material_system_id": 5,
                    "printer_discovery_key": "4" * 64,
                }
            ).encode("utf-8"),
        ),
    )
    monkeypatch.setattr(
        plugin_module,
        "http_post_bridge_json",
        lambda *_args: (snapshot_status, b"{}", None),
    )
    revoked = []
    monkeypatch.setattr(
        plugin_module,
        "revoke_fresh_bridge_token",
        lambda token: revoked.append(("/printer-bridge/connection", token)) or 204,
    )
    monkeypatch.setattr(plugin_module, "ui_text", lambda key: key)
    delivered = []
    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(
        catalog,
        "_deliver_notice",
        lambda text, status="info": delivered.append((text, status)),
    )

    catalog._do_configure_bambu(3, 5, "printer.local", "secret", "SERIAL-2", "pair-code")

    assert revoked == ([("/printer-bridge/connection", "fhpb_conflict")] if snapshot_status == 409 else [])
    stored = plugin_module.load_bambu_config()["printers"][0]
    assert stored["access_code"] == "secret"
    assert stored["serial"] == "SERIAL-2"
    assert stored["bridge_token"] == ""
    assert delivered == [("bambuRepairRequired" if snapshot_status == 401 else "bambuPairingFailed", "error")]

@pytest.mark.parametrize("fault", ["syntax", "shape", "entry", "identity", "unreadable"])
def test_bambu_storage_failure_blocks_every_mutation_without_data_loss(
    plugin_module, monkeypatch, fault
):
    plugin = plugin_module
    config = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    path = Path(plugin.BAMBU_CONFIG_FILE)
    if fault == "syntax":
        path.write_bytes(b'{"printers": [')
    elif fault == "shape":
        config["printers"] = 42
        path.write_text(json.dumps(config), encoding="utf-8")
    elif fault == "entry":
        config["printers"].append({"host": "recoverable.local", "access_code": "keep-me"})
        path.write_text(json.dumps(config), encoding="utf-8")
    elif fault == "identity":
        config["source_instance_id"] = "invalid"
        path.write_text(json.dumps(config), encoding="utf-8")
    original = path.read_bytes()
    if fault == "unreadable":
        monkeypatch.setattr(plugin, "open", lambda *_args, **_kwargs: (_ for _ in ()).throw(
            PermissionError("private-address-and-secret")), raising=False)
    messages = []
    monkeypatch.setattr(plugin, "fh_log", messages.append)
    with pytest.raises(ValueError):
        plugin.configure_bambu_bridge(4, 6, "new.local", "new-secret", "SERIAL-3", "fhpb_new")
    with pytest.raises(ValueError):
        plugin.remove_bambu_bridge(3)
    assert not plugin.invalidate_bambu_bridge_token(3, "fhpb_old")
    assert path.read_bytes() == original
    assert all("private-address" not in message and "secret" not in message for message in messages)
    assert "bambu_local_config_" + ("unreadable" if fault == "unreadable" else "corrupt") in messages


@pytest.mark.parametrize("change", [None, "host", "account", "system", "serial", "signed_out", "auth_rejected"])
def test_bambu_repair_reuses_secret_only_for_the_saved_owner_and_endpoint(
    plugin_module, monkeypatch, change
):
    plugin = plugin_module
    identity = plugin._bambu_device_identity("a" * 64, "SERIAL-2")
    initial = plugin.configure_bambu_bridge(
        3, 5, "printer.local", "secret", "SERIAL-2", "", identity
    )
    before = Path(plugin.BAMBU_CONFIG_FILE).read_bytes()
    context = {"discovery_key": ("b" if change == "account" else "a") * 64}
    monkeypatch.setattr(plugin, "printer_setup_context", lambda _token: context)
    if change == "auth_rejected":
        monkeypatch.setattr(plugin, "printer_setup_context", lambda _token: (_ for _ in ()).throw(ValueError("auth")))
    monkeypatch.setattr(plugin, "_resolved_bambu_address", lambda _host: None)
    lan, requests, messages = [], [], []
    monkeypatch.setattr(plugin, "read_bambu_lan_snapshot", lambda config: (
        lan.append(dict(config)) or ("SERIAL-2", _bambu_report())
    ))
    def pair(path, token, payload):
        requests.append((path, token, payload))
        return 200, json.dumps({"physical_printer_id": 3, "material_system_id": 5,
                               "bridge_token": "fhpb_new", "printer_discovery_key": "a" * 64}).encode()
    monkeypatch.setattr(plugin, "http_post_json", pair)
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda path, token, payload: (
        requests.append((path, token, payload)) or (200, b"{}", None)))
    monkeypatch.setattr(plugin, "wake_bambu_bridge_runtime", lambda: None)
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_native_setup", lambda kind, **data: messages.append(data))
    catalog._do_configure_bambu(
        3, 6 if change == "system" else 5,
        "other.local" if change == "host" else "printer.local", "",
        "OTHER-SERIAL" if change == "serial" else "SERIAL-2", "pair-code", "repair-1",
        token="" if change == "signed_out" else "owner-token",
    )
    if change is not None:
        assert not lan and not requests
        assert Path(plugin.BAMBU_CONFIG_FILE).read_bytes() == before
        assert messages[-1]["code"] == "bambuRepairUnavailable"
    else:
        assert len(lan) == 1 and lan[0]["access_code"] == "secret"
        stored = plugin.load_bambu_config()
        assert stored["source_instance_id"] == initial["source_instance_id"]
        assert stored["printers"][0] == dict(initial["printers"][0], bridge_token="fhpb_new")
        assert messages[-1]["ok"]
        assert "secret" not in json.dumps(requests + messages)
        assert "printer.local" not in json.dumps(requests + messages)


def test_bambu_repair_ui_is_account_scoped_and_native_only(setup_flow, monkeypatch):
    plugin, catalog, context, _results, _uploads = setup_flow
    plugin.configure_bambu_bridge(7, 8, "private.local", "secret", "SERIAL-2", "",
                                  plugin._bambu_device_identity(context["discovery_key"], "SERIAL-2"))
    native, remote = [], []
    monkeypatch.setattr(catalog, "_deliver_local", lambda kind, **data: native.append(data) or False)
    monkeypatch.setattr(catalog, "_deliver", lambda *args, **data: remote.append(data))
    request = {"physicalPrinterId": 7, "materialSystemId": 8, "pairingCode": "pair-code"}
    catalog._do_prepare_bambu(request, [], "token")
    assert native[-1]["needsRepair"] and native[-1]["hasSavedConnection"]
    assert native[-1]["candidates"][0]["repair"] is True
    assert "secret" not in json.dumps(native)
    assert remote == []  # Closing the native window must not redirect its result.
    context["discovery_key"] = "b" * 64
    context["account_scope"] = "owner-2"
    catalog._do_prepare_bambu(request, [], "other-account-token")
    assert not native[-1]["needsRepair"] and not native[-1]["hasSavedConnection"]
    assert "private.local" not in json.dumps(native[-1])


def test_bambu_old_request_rejection_cannot_invalidate_repaired_token(plugin_module, monkeypatch):
    plugin = plugin_module
    config = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    def rejected(_path, old_token):
        assert old_token == "fhpb_old"
        plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_new")
        return 401, b""
    monkeypatch.setattr(plugin, "http_get_bridge_json", rejected)
    assert plugin._bambu_committed_spool_target(config["printers"][0], {}, {}) == (None, "auth")
    assert plugin.load_bambu_config()["printers"][0]["bridge_token"] == "fhpb_new"


@pytest.mark.parametrize("operation", ["identity", "target", "refresh", "post_apply"])
def test_bambu_cloud_rejection_preserves_local_connection_on_each_action(
    plugin_module, monkeypatch, operation
):
    plugin = plugin_module
    identity = plugin._bambu_device_identity("a" * 64, "SERIAL-2")
    local = plugin.configure_bambu_bridge(
        3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old", identity, material_write_enabled=True,
    )
    binding = local["printers"][0]
    monkeypatch.setattr(plugin, "http_get_bridge_json", lambda *_args: (401, b""))
    monkeypatch.setattr(plugin, "http_post_bridge_json", lambda *_args: (401, b"", None))
    if operation == "identity":
        assert plugin._fetch_bambu_device_identity("fhpb_old", "SERIAL-2", 3) is None
    elif operation == "target":
        assert plugin._bambu_committed_spool_target(binding, {}, {}) == (None, "auth")
    else:
        monkeypatch.setattr(plugin, "read_bambu_lan_snapshot", lambda _config: ("SERIAL-2", _bambu_report()))
        monkeypatch.setattr(plugin, "apply_bambu_material_targets", lambda *_args, **_kwargs: {
            "ok": True, "report": _bambu_report()})
        monkeypatch.setattr(plugin, "_material_commit_context", lambda *_args: (None, None, None, None))
        monkeypatch.setattr(plugin, "_bambu_committed_spool_target", lambda *_args: ({}, None))
        results = []
        catalog = plugin.FilamentHubCatalog()
        monkeypatch.setattr(catalog, "_finish_immediate_material_request", lambda *args: results.append(args[-1]))
        catalog._do_bambu_material_immediate("action-1", "refresh" if operation == "refresh" else "assign",
            3, 5, "account-token", {}, {"desired": {"presetId": 2, "spoolId": 4}, "providerIndex": 0},
            time.monotonic() + 60)
        assert not results[-1]["observationUploaded"]
    assert plugin.load_bambu_config()["printers"][0] == dict(binding, bridge_token="")


def test_bambu_restart_after_inactivity_resumes_and_lan_auth_does_not_erase_credentials(
    plugin_module, monkeypatch
):
    plugin = plugin_module
    identity = plugin._bambu_device_identity("a" * 64, "SERIAL-2")
    plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old", identity)
    path = Path(plugin.BAMBU_CONFIG_FILE)
    before = path.read_bytes()
    old = time.time() - 90 * 86400
    plugin.os.utime(path, (old, old))
    uploads, messages = [], []
    monkeypatch.setattr(plugin, "fh_log", messages.append)
    for lan_error in (False, True):
        runtime = plugin.BambuBridgeRuntime()
        monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: True)
        monkeypatch.setattr(runtime, "_record_usage", lambda *_args: None)
        def read(_config):
            if lan_error:
                runtime._stop.set()
                raise PermissionError("private.local secret")
            return "SERIAL-2", _bambu_report()
        monkeypatch.setattr(runtime, "_stream_observation", read)
        def upload(path, token, _payload):
            uploads.append((path, token))
            runtime._stop.set()
            return 200, b"{}", None
        monkeypatch.setattr(plugin, "http_post_bridge_json", upload)
        runtime._run()
        assert path.read_bytes() == before
    assert uploads == [("/printer-bridge/snapshot", "fhpb_old")]
    # Setup provides the user-visible distinction as well as the runtime log.
    monkeypatch.setattr(plugin, "_resolved_bambu_address", lambda _host: None)
    monkeypatch.setattr(plugin, "read_bambu_lan_snapshot", lambda _config: (_ for _ in ()).throw(plugin.BambuAuthRejected("secret")))
    results = []
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_native_setup", lambda _kind, **data: results.append(data))
    catalog._do_configure_bambu(3, 5, "printer.local", "secret", "SERIAL-2", "pair-code", "setup-1")
    assert results[-1]["code"] == "bambuLanAuthRejected"
    assert "bambu_lan_auth_rejected" in messages
    assert path.read_bytes() == before
    assert "secret" not in json.dumps(messages)


@pytest.mark.parametrize("status", [204, 401, 503])
def test_bambu_explicit_remove_revokes_and_stops_local_connection(plugin_module, monkeypatch, status):
    plugin = plugin_module
    plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "fhpb_old")
    revoked = []
    pending = []
    monkeypatch.setattr(plugin, "http_delete_bridge", lambda _path, token: revoked.append(token) or status)
    monkeypatch.setattr(plugin, "queue_fresh_bambu_revoke", lambda token: pending.append(token) or True)
    monkeypatch.setattr(plugin, "wake_bambu_bridge_runtime", lambda: None)
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_notice", lambda *_args: None)
    catalog._do_remove_bambu(3)
    assert revoked == ["fhpb_old"]
    assert pending == (["fhpb_old"] if status == 503 else [])
    assert plugin.load_bambu_config()["printers"] == []


def test_bambu_empty_server_token_stops_runtime_without_forgetting_local_connection(plugin_module, monkeypatch):
    plugin = plugin_module
    plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2", "")
    before = Path(plugin.BAMBU_CONFIG_FILE).read_bytes()
    runtime = plugin.BambuBridgeRuntime()
    monkeypatch.setattr(runtime._wake, "wait", lambda _timeout: True)
    monkeypatch.setattr(runtime, "_stream_observation", lambda *_args: pytest.fail("repair needed; runtime must stay idle"))
    runtime._run()
    assert Path(plugin.BAMBU_CONFIG_FILE).read_bytes() == before


def test_bambu_address_must_resolve_to_the_lan(plugin_module, monkeypatch):
    def public(*_args, **_kwargs):
        return [(2, 1, 6, "", ("8.8.8.8", 8883))]

    monkeypatch.setattr(plugin_module.socket, "getaddrinfo", public)
    with pytest.raises(ValueError, match="local network"):
        plugin_module._resolved_bambu_address("printer.example")

    def private(*_args, **_kwargs):
        return [(2, 1, 6, "", ("192.168.1.42", 8883))]

    monkeypatch.setattr(plugin_module.socket, "getaddrinfo", private)
    resolved = plugin_module._resolved_bambu_address("bambu.local")
    assert resolved[3] == ("192.168.1.42", 8883)


def test_bambu_one_shot_merges_full_inventory_and_later_print_state(plugin_module, monkeypatch):
    serial = "SERIAL-2"
    inventory = _bambu_report(command="push_status", msg=0)
    inventory.pop("gcode_state", None)
    sock = _bambu_snapshot_socket(
        plugin_module,
        *[
            _bambu_mqtt_report(plugin_module, serial, json.dumps({"print": packet}).encode())
            for packet in (inventory, {"gcode_state": "IDLE", "msg": 1}, {"nozzle_temper": 29})
        ],
    )
    monkeypatch.setattr(plugin_module, "_open_bambu_mqtt", lambda *_args: sock)

    _, report = plugin_module.read_bambu_lan_snapshot(
        {"host": "printer.local", "access_code": "local-secret", "serial": serial}, timeout=1,
    )

    assert report["gcode_state"] == "IDLE"
    assert report["ams"] == inventory["ams"]


def test_bambu_partial_external_does_not_claim_complete_topology(plugin_module):
    full = _bambu_report(command="push_status", msg=0)
    partial = {
        "command": "push_status",
        "msg": 1,
        "gcode_state": "IDLE",
        "vt_tray": {"id": "255", "tray_type": "PLA"},
    }
    report = plugin_module._merge_bambu_report({}, partial)
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report,
    )
    assert [slot["provider_index"] for slot in snapshot["slots"]] == [255]
    assert snapshot["slot_topology_complete"] is False

    report = plugin_module._merge_bambu_report(report, full)
    report = plugin_module._merge_bambu_report(report, {"gcode_state": "RUNNING"})
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report,
    )
    assert snapshot["slot_topology_complete"] is True


def test_bambu_new_binding_monitors_and_legacy_binding_keeps_write_policy(plugin_module, monkeypatch, tmp_path):
    plugin = plugin_module
    config_file = tmp_path / ".fh_bambu.json"
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(config_file))
    new = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2")["printers"][0]
    assert new["material_write_enabled"] is False
    snapshot = plugin.build_bambu_bridge_snapshot(new, "fixture-plugin-instance-0001", _bambu_report())
    assert "write" not in snapshot["capabilities"]

    saved = plugin.load_bambu_config()
    del saved["printers"][0]["material_write_enabled"]
    plugin.save_bambu_config(saved)
    renewed = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-2")["printers"][0]
    assert renewed["material_write_enabled"] is True
    changed = plugin.configure_bambu_bridge(3, 5, "printer.local", "secret", "SERIAL-3")["printers"][0]
    assert changed["material_write_enabled"] is False


def test_bambu_sparse_tray_data_does_not_prove_absence(plugin_module):
    feed = plugin_module.parse_bambu_feed({
        "ams": {"ams": [{"id": "0", "tray": [{"id": "0"}, {"id": "1", "tray_type": ""}]}]},
        "vt_tray": {"id": "255"},
    })
    assert {item["index"]: item["present"] for item in feed["slots"]} == {
        0: None, 1: False, 255: None,
    }


@pytest.mark.parametrize("feed_fields,complete", [
    ({}, False),
    ({"ams": {"ams_exist_bits": "0"}}, False),
    ({"ams": {"ams": []}}, True),
])
def test_bambu_external_only_status_requires_an_explicit_inventory(plugin_module, feed_fields, complete):
    report = {
        "command": "push_status", "msg": 0, "gcode_state": "IDLE",
        "vt_tray": {"id": "255", "tray_type": "PLA"},
        **feed_fields,
    }
    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report,
    )
    assert [slot["provider_index"] for slot in snapshot["slots"]] == [255]
    assert snapshot["slot_topology_complete"] is complete


@pytest.mark.parametrize("msg,units", [
    (1, []),
    (1, [{"id": "broken", "tray": []}]),
    (0, [{"id": "broken", "tray": []}]),
    (0, [{"id": "0", "tray": [{}]}]),
])
def test_bambu_empty_delta_or_invalid_report_does_not_replace_inventory(plugin_module, msg, units):
    initial = _bambu_report(command="push_status", msg=0, gcode_state="IDLE")
    report = plugin_module._merge_bambu_report({}, initial)
    report = plugin_module._merge_bambu_report(report, {
        "command": "push_status", "msg": msg, "ams": {"ams": units},
    })

    snapshot = plugin_module.build_bambu_bridge_snapshot(
        {"material_system_id": 12}, "fixture-plugin-instance-0001", report,
    )
    assert snapshot["slot_topology_complete"] is True
    assert [slot["provider_index"] for slot in snapshot["slots"]] == [0, 1, 2]


def test_bambu_old_saved_binding_observes_with_same_token_without_repair(plugin_module, monkeypatch, tmp_path):
    plugin = plugin_module
    config_file = tmp_path / ".fh_bambu.json"
    binding = {
        "physical_printer_id": 3, "material_system_id": 5, "host": "printer.local",
        "access_code": "fixture-code", "serial": "SERIAL-2", "bridge_token": "fhpb_fixture_old",
        "device_identity": plugin._bambu_device_identity("a" * 64, "SERIAL-2"),
    }
    original = json.dumps({
        "version": 1, "source_instance_id": "fixture-plugin-instance-0001", "printers": [binding],
    })
    config_file.write_text(original, encoding="utf-8")
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(config_file))

    def unexpected_server_call(*_args):
        pytest.fail("an existing verified local connection should not need pairing or identity lookup")

    monkeypatch.setattr(plugin, "_fetch_bambu_device_identity", unexpected_server_call)
    monkeypatch.setattr(plugin, "http_post_json", unexpected_server_call)
    loaded, status = plugin.load_bambu_config_diagnostic()
    assert status == "valid"

    current, source_id = plugin._prepare_bambu_observation(loaded["printers"][0], "SERIAL-2")
    assert current == binding
    assert source_id == "fixture-plugin-instance-0001"
    snapshot = plugin.build_bambu_bridge_snapshot(current, source_id, _bambu_report(gcode_state="IDLE"))
    assert "write" in snapshot["capabilities"]
    assert config_file.read_text(encoding="utf-8") == original



def test_bambu_monitoring_blocks_material_commands_before_lan_access(plugin_module, monkeypatch):
    plugin = plugin_module

    def unexpected_lan_access(*_args, **_kwargs):
        pytest.fail("monitoring-only connection must not access LAN for a material write")

    monkeypatch.setattr(plugin, "read_bambu_lan_snapshot", unexpected_lan_access)
    monkeypatch.setattr(plugin, "_open_bambu_mqtt", unexpected_lan_access)
    config = {"serial": "SERIAL-2", "material_write_enabled": False}

    result = plugin.apply_bambu_material_targets(config, {1: _bambu_material_target()})
    assert result["ok"] is False and result["code"] == "material_write_disabled"
    with pytest.raises(PermissionError, match="material_write_disabled"):
        plugin._publish_bambu_json(config, "SERIAL-2", {"print": {"command": "ams_filament_setting"}})


def _p2s_report(tray_now):
    # Shape of a P2S/X1C 01.12 report: one external holder numbered 255 in
    # vir_slot, while ams.tray_now reports that holder as 254 and uses 255
    # for "nothing is fed" (Bambu Studio DevExtruderSystem.cpp ParseV1_0).
    return {
        "gcode_state": "RUNNING",
        "ams": {"tray_now": tray_now, "tray_exist_bits": "1", "ams": [
            {"id": "0", "info": "1003", "tray": [{"id": "0", "tray_type": "PLA", "tray_color": "FF0000FF"}]},
        ]},
        "vir_slot": [{"id": "255", "tray_type": "PETG", "tray_color": "00FF00FF"}],
    }


def test_bambu_tray_now_254_is_the_external_holder_and_255_is_nothing(plugin_module):
    # Printing from the external spool: the holder is numbered 255, tray_now says 254.
    assert plugin_module.parse_bambu_feed(_p2s_report("254"))["active_index"] == 255
    # Idle or between prints: nothing is fed, the external holder is not active.
    assert plugin_module.parse_bambu_feed(_p2s_report("255"))["active_index"] is None
    # A slot of the AMS keeps its own number.
    assert plugin_module.parse_bambu_feed(_p2s_report("3"))["active_index"] == 3
    # Older firmware numbers the holder 254 itself (vt_tray): that stays.
    old = _p2s_report("254")
    old["vt_tray"] = {"id": "254", "tray_type": "PLA", "tray_color": "FFFFFFFF"}
    del old["vir_slot"]
    assert plugin_module.parse_bambu_feed(old)["active_index"] == 254


def _h2d_report(snow0, snow1, state=2, tray_now="3"):
    # Shape of an H2D report: two nozzles, two AMS units and both external
    # holders. ams.tray_now does not follow the active nozzle; only
    # device.extruder.info[].snow does (ha-bambulab issue 1363).
    units = [
        {"id": str(unit), "info": "2003", "tray": [
            {"id": str(slot), "tray_type": "PLA", "tray_color": "FF0000FF"} for slot in range(4)
        ]}
        for unit in range(2)
    ]
    return {
        "gcode_state": "RUNNING",
        "ams": {"tray_now": tray_now, "tray_exist_bits": "ff", "ams": units},
        "vir_slot": [
            {"id": "254", "tray_type": "PETG", "tray_color": "76D9F4FF"},
            {"id": "255", "tray_type": "ABS", "tray_color": "9B9EA0FF"},
        ],
        "device": {"extruder": {"state": state, "info": [
            {"id": 0, "snow": snow0}, {"id": 1, "snow": snow1},
        ]}},
    }


def test_bambu_two_nozzle_printer_names_the_active_slot_from_snow(plugin_module):
    parse = plugin_module.parse_bambu_feed
    # Nozzle 0 is active and fed from AMS 2, slot 4 (snow 0x0103); tray_now is not it.
    assert parse(_h2d_report(259, 65279))["active_index"] == 7
    # Printing from the main external spool: snow 0xFF00, while tray_now says "0".
    assert parse(_h2d_report(65280, 65279, tray_now="0"))["active_index"] == 255
    # The active nozzle is the one in state bits 4..7: nozzle 1 here.
    assert parse(_h2d_report(259, 1, state=0x12, tray_now="3"))["active_index"] == 1
    # Nothing fed on the active nozzle.
    assert parse(_h2d_report(65535, 65279, tray_now="255"))["active_index"] is None
    # The idle nozzle's "external holder, nothing fed" default is not a feed.
    assert parse(_h2d_report(65279, 259, state=2))["active_index"] is None
