import json

import pytest


@pytest.mark.parametrize("mismatch", [None, "material_system_id", "provider", "transport", "source_instance_id"])
def test_recovery_requires_the_exact_server_and_local_binding(plugin_module, monkeypatch, mismatch):
    source = "canonical-source-1234"
    response = {
        "bridge_token": "fhpb_recovered", "physical_printer_id": 3, "material_system_id": 5,
        "provider": "bambu", "transport": "orca_plugin_lan", "source_instance_id": source,
        "printer_discovery_key": "a" * 64,
    }
    if mismatch:
        response[mismatch] = {
            "material_system_id": 7, "provider": "flashforge", "transport": "edge_agent",
            "source_instance_id": "another-source-1234",
        }[mismatch]
    called = []

    def request(path, token, payload):
        called.append((path, token, payload))
        return 200, json.dumps(response).encode()

    monkeypatch.setattr(plugin_module, "http_post_json", request)
    result = plugin_module._recover_orca_bridge("fhr-" + "A" * 64, "bambu", 3, 5, source)

    assert called == [("/printer-bridge/recover", "", {
        "recovery_code": "FHR-" + "a" * 64,
        "provider": "bambu", "transport": "orca_plugin_lan",
        "physical_printer_id": 3, "material_system_id": 5,
        "plugin_version": plugin_module.PLUGIN_VERSION, "source_instance_id": source,
    })]
    assert result == (None if mismatch else response)


@pytest.mark.parametrize("failure", [None, "save", "identity", "snapshot"])
def test_flashforge_recovery_keeps_same_lan_secret_journal_and_sibling(plugin_module, monkeypatch, tmp_path, failure):
    plugin = plugin_module
    path = str(tmp_path / ".fh_flashforge.json")
    source = "canonical-source-1234"
    shared = "installation-source-1234"
    key = "a" * 64
    serial = "SNMQRB9400123"
    evidence = plugin._printer_evidence_token(key, "device", "flashforge_serial\0" + serial)
    previous = {
        "physical_printer_id": 3, "material_system_id": 5,
        "bridge_token": "fhpb_previous", "bridge_source_instance_id": source,
        "serial": serial, "check_code": "a1b2c3d4",
        "device_identity": {"kind": "flashforge_serial", "token": evidence},
    }
    sibling = dict(previous, physical_printer_id=11, material_system_id=14,
                   serial="SNMQRB9400421", bridge_token="fhpb_sibling")
    sibling.pop("bridge_source_instance_id")
    monkeypatch.setattr(plugin, "FLASHFORGE_CONFIG_FILE", path)
    monkeypatch.setattr(plugin, "plugin_source_instance_id", lambda: shared)
    plugin._save_flashforge_bindings([previous, sibling])
    old_journal = plugin._usage_journal(path, "flashforge_usage", previous, shared)
    requests, observations, revoked = [], [], []
    monkeypatch.setattr(plugin, "revoke_fresh_bridge_token", revoked.append)
    monkeypatch.setattr(plugin, "http_delete_bridge", lambda _, token: revoked.append(token))
    if failure == "save":
        def fail_save(_bindings):
            raise OSError("simulated private store failure")
        monkeypatch.setattr(plugin, "_save_flashforge_bindings", fail_save)
    monkeypatch.setattr(plugin, "_flashforge_search_if_needed", lambda *_args: None)
    monkeypatch.setattr(plugin, "_flashforge_offered", lambda connections: connections)
    monkeypatch.setattr(plugin, "flashforge_printers", lambda connections, _src: connections)
    monkeypatch.setattr(plugin, "read_flashforge_detail", lambda _connection: ({"status": "idle"}, None))

    def post(route, token, payload):
        requests.append((route, payload))
        return 200, json.dumps({
            "bridge_token": "fhpb_recovered", "physical_printer_id": 3, "material_system_id": 5,
            "provider": "flashforge", "transport": "orca_plugin_lan",
            "source_instance_id": source, "printer_discovery_key": "b" * 64 if failure == "identity" else key,
        }).encode()

    monkeypatch.setattr(plugin, "http_post_json", post)
    def snapshot(_route, _token, payload):
        observations.append(payload)
        if failure == "snapshot":
            return 409, b'{"detail":{"code":"ERR_PRINTER_IDENTITY_CONFLICT"}}', None
        return 200, b"{}", None

    monkeypatch.setattr(plugin, "http_post_bridge_json", snapshot)
    result = plugin.configure_flashforge_bridge(
        3, 5, "FHR-" + "a" * 64, "profile-ref",
        [{"host": "printer.local", "serial": serial, "check_code": "", "seen": False,
          "connection_ref": "profile-ref"}],
    )

    assert revoked == []
    if failure:
        assert result["ok"] is False
        assert sorted(plugin._load_flashforge_bindings(), key=lambda item: item["physical_printer_id"]) == [
            previous, sibling,
        ]
        return
    assert result["ok"] is True
    assert requests[0][0] == "/printer-bridge/recover"
    assert requests[0][1]["source_instance_id"] == source
    assert observations[0]["source_instance_id"] == source
    saved = plugin._load_flashforge_bindings()
    assert saved == [sibling, dict(previous, bridge_token="fhpb_recovered")]
    assert plugin._usage_journal(path, "flashforge_usage", saved[1], shared) == old_journal
    assert plugin.plugin_source_instance_id() == shared


@pytest.mark.parametrize("bound", [False, True])
def test_klipper_recovery_requires_account_confirmed_local_route(plugin_module, monkeypatch, tmp_path, bound):
    plugin = plugin_module
    source = "canonical-source-1234"
    shared = "installation-source-1234"
    path = str(tmp_path / ".fh_moonraker_usage.json")
    monkeypatch.setattr(plugin, "MOONRAKER_USAGE_CONFIG_FILE", path)
    monkeypatch.setattr(plugin, "_MOONRAKER_USAGE_CONNECTIONS", {})
    monkeypatch.setattr(plugin, "plugin_source_instance_id", lambda: shared)
    monkeypatch.setattr(plugin, "_wake_usage_watch", lambda _runtime, _key=None: None)
    monkeypatch.setattr(plugin.MOONRAKER_WATCH_RUNTIME, "relinked", lambda _ids: None)
    monkeypatch.setattr(plugin, "_plugin_material_server_inventory", lambda *_args, **_kwargs: ({
        "source_instance_id": shared,
        "printers": [{
            "id": 3, "connection_refs": ["explicit-ref" if bound else "other-ref"],
            "material_systems": [{"id": 5, "provider": "manual", "kind": "direct_feed"}],
        }],
    }, None))
    requests = []

    def post(route, token, payload):
        requests.append((route, payload))
        return 200, json.dumps({
            "bridge_token": "fhpb_recovered", "physical_printer_id": 3, "material_system_id": 5,
            "provider": "legacy", "transport": "orca_plugin_lan",
            "source_instance_id": source, "printer_discovery_key": "a" * 64,
        }).encode()

    monkeypatch.setattr(plugin, "http_post_json", post)
    result = plugin.recover_moonraker_usage_link(
        "FHR-" + "a" * 64, "legacy", 3, 5, "fixture-token",
        [{"connection_ref": "explicit-ref", "print_host": "http://printer.local", "api_key": "local-secret"}],
    )

    if not bound:
        assert result == {"ok": False, "code": "connection_not_found"}
        assert requests == []
        assert plugin._load_moonraker_usage_links() == []
        return
    assert result == {"ok": True, "code": "ok"}
    assert requests[0][0] == "/printer-bridge/recover"
    assert "source_instance_id" not in requests[0][1]
    assert "local-secret" not in str(requests)
    assert plugin._load_moonraker_usage_links() == [{
        "physical_printer_id": 3, "material_system_id": 5, "provider": "legacy",
        "bridge_token": "fhpb_recovered", "bridge_source_instance_id": source,
        "connection_ref": "explicit-ref",
    }]


@pytest.mark.parametrize("upload", [None, "network", "conflict", "identity"])
def test_bambu_recovery_preserves_saved_credentials_and_monitoring(plugin_module, monkeypatch, tmp_path, upload):
    from .filamenthub_plugin_test_support import _bambu_report

    plugin = plugin_module
    path = str(tmp_path / ".fh_bambu.json")
    shared = "installation-source-1234"
    source = "canonical-source-1234"
    key = "a" * 64
    identity = plugin._bambu_device_identity(key, "SERIAL-A")
    binding = {
        "physical_printer_id": 3, "material_system_id": 5, "host": "printer.local",
        "access_code": "saved-secret", "serial": "SERIAL-A", "bridge_token": "fhpb_previous",
        "bridge_source_instance_id": source, "device_identity": identity, "material_write_enabled": False,
    }
    sibling = dict(binding, physical_printer_id=11, material_system_id=14, serial="SERIAL-B",
                   bridge_token="fhpb_sibling", device_identity=plugin._bambu_device_identity(key, "SERIAL-B"))
    sibling.pop("bridge_source_instance_id")
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", path)
    plugin.save_bambu_config({"version": 1, "source_instance_id": shared, "printers": [binding, sibling]})
    monkeypatch.setattr(plugin, "printer_setup_context", lambda token: {"discovery_key": key})
    monkeypatch.setattr(plugin, "_resolved_bambu_address", lambda host: host)
    monkeypatch.setattr(plugin, "can_queue_fresh_bambu_revoke", lambda: True)
    monkeypatch.setattr(plugin, "wake_bambu_bridge_runtime", lambda: None)
    reads, requests, observations, results, revoked = [], [], [], [], []
    monkeypatch.setattr(plugin, "revoke_fresh_bridge_token", revoked.append)
    monkeypatch.setattr(plugin, "http_delete_bridge", lambda _, token: revoked.append(token))
    monkeypatch.setattr(plugin, "read_bambu_lan_snapshot", lambda config: (
        reads.append(config) or "SERIAL-A", _bambu_report(gcode_state="IDLE"),
    ))

    def post(route, token, payload):
        requests.append((route, payload))
        return 200, json.dumps({
            "bridge_token": "fhpb_recovered", "physical_printer_id": 3, "material_system_id": 5,
            "provider": "bambu", "transport": "orca_plugin_lan",
            "source_instance_id": source, "printer_discovery_key": key,
        }).encode()

    monkeypatch.setattr(plugin, "http_post_json", post)
    def snapshot(_route, _token, payload):
        observations.append(payload)
        if upload == "network":
            raise OSError("simulated temporary first upload failure")
        if upload == "conflict":
            return 409, b'{"detail":{"code":"ERR_MATERIAL_SLOT_IN_USE"}}', None
        if upload == "identity":
            return 409, b'{"detail":{"code":"ERR_PRINTER_IDENTITY_CONFLICT"}}', None
        return 200, b"{}", None

    monkeypatch.setattr(plugin, "http_post_bridge_json", snapshot)
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_native_setup", lambda _, **result: results.append(result))
    catalog._do_configure_bambu(3, 5, "printer.local", "", "SERIAL-A", "FHR-" + "a" * 64,
                               "request-1", "fixture-token")

    assert revoked == []
    if upload == "identity":
        assert results[0]["ok"] is False
        saved = plugin.load_bambu_config()
        assert saved["source_instance_id"] == shared
        assert sorted(saved["printers"], key=lambda item: item["physical_printer_id"]) == [
            dict(binding, bridge_token=""), sibling,
        ]
        return
    assert results == [{
        "requestId": "request-1", "physicalPrinterId": 3, "materialSystemId": 5, "ok": True, "code": "bambuSaved",
    }]
    assert reads[0]["access_code"] == "saved-secret"
    assert requests[0][0] == "/printer-bridge/recover"
    assert requests[0][1]["source_instance_id"] == source
    assert "saved-secret" not in str(requests + observations)
    assert observations[0]["source_instance_id"] == source
    assert "write" not in observations[0]["capabilities"]
    saved = plugin.load_bambu_config()
    assert saved["source_instance_id"] == shared
    assert saved["printers"] == [sibling, dict(binding, bridge_token="fhpb_recovered")]


def test_klipper_recovery_message_uses_profiles_and_verified_connections(plugin_module, monkeypatch):
    plugin = plugin_module
    catalog = plugin.FilamentHubCatalog()
    catalog._direct_bridge_session = "example-page"
    monkeypatch.setattr(plugin, "load_saved_auth", lambda: {"accessToken": "fixture-token"})
    observed = [{"preset_name": "profile evidence"}]
    profiles = [{"connection_ref": "profile"}]
    manual = [{"connection_ref": "manual"}]
    monkeypatch.setattr(plugin, "observe_printer_presets", lambda: observed)

    def profiles_for(observations):
        assert observations == observed
        return profiles

    monkeypatch.setattr(plugin, "observe_local_moonraker_connections", profiles_for)
    monkeypatch.setattr(plugin, "verified_local_setup_connections", lambda _token: manual)
    monkeypatch.setattr(plugin.BACKGROUND_WORKER, "submit", lambda job: job() or True)
    called, replies = [], []
    monkeypatch.setattr(plugin, "recover_moonraker_usage_link",
                        lambda *args: called.append(args) or {"ok": True, "code": "ok"})
    monkeypatch.setattr(catalog, "_deliver", lambda message, **data: replies.append((message, data)))

    catalog._handle_message({
        "source": "filamenthub-plugin", "bridgeSession": "example-page",
        "type": "recover-moonraker-usage-link", "requestId": "request-1",
        "physicalPrinterId": 3, "materialSystemId": 5, "provider": "legacy",
        "recoveryCode": "fhr-" + "a" * 64,
    })

    assert called == [("FHR-" + "a" * 64, "legacy", 3, 5, "fixture-token", profiles + manual)]
    assert replies == [("moonraker-usage-recovery-result", {
        "requestId": "request-1", "result": {"ok": True, "code": "ok"},
    })]


@pytest.mark.parametrize("status,reply", [
    (503, b"{}"),
    (200, b'{"accepted":false,"stale":true}'),
    (200, b'{"accepted":true,"stale":false}'),
])
def test_bambu_recovery_without_local_binding_requires_a_confirmed_snapshot(
    plugin_module, monkeypatch, tmp_path, status, reply,
):
    from .filamenthub_plugin_test_support import _bambu_report

    plugin = plugin_module
    monkeypatch.setattr(plugin, "BAMBU_CONFIG_FILE", str(tmp_path / ".fh_bambu.json"))
    monkeypatch.setattr(plugin, "_resolved_bambu_address", lambda host: host)
    monkeypatch.setattr(plugin, "read_bambu_lan_snapshot",
                        lambda _pending: ("SERIAL-A", _bambu_report(gcode_state="IDLE")))
    monkeypatch.setattr(plugin, "wake_bambu_bridge_runtime", lambda: None)
    revoked, observations, results = [], [], []

    def snapshot(_path, _token, request):
        assert plugin.load_bambu_config()["printers"] == []
        observations.append(request)
        return status, reply, None

    monkeypatch.setattr(plugin, "http_post_bridge_json", snapshot)
    monkeypatch.setattr(plugin, "revoke_fresh_bridge_token", revoked.append)
    monkeypatch.setattr(plugin, "http_post_json", lambda *_args: (200, json.dumps({
        "bridge_token": "fhpb_recovered", "physical_printer_id": 3, "material_system_id": 5,
        "provider": "bambu", "transport": "orca_plugin_lan", "source_instance_id": "canonical-source-1234",
        "printer_discovery_key": "a" * 64,
    }).encode()))
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver_native_setup", lambda _, **result: results.append(result))
    catalog._do_configure_bambu(3, 5, "printer.local", "fixture-code", "SERIAL-A", "FHR-" + "a" * 64, "request")

    accepted = b'"accepted":true' in reply
    assert results[0]["ok"] is accepted
    assert len(observations) == 1 and observations[0]["device_identity"]
    saved = plugin.load_bambu_config()["printers"]
    assert len(saved) == int(accepted)
    if accepted:
        assert saved[0]["bridge_token"] == "fhpb_recovered"
    assert revoked == []
