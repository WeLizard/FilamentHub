"""A printer linked by the address a person typed, not by an OrcaSlicer profile.

Until 2026-12-23 the page asked for the address and then dropped it: the
plugin looked for the printer in OrcaSlicer's profiles only and answered
"not found", and the site never learned that the setup had failed.
"""

import json
from types import SimpleNamespace

import pytest

from .filamenthub_plugin_test_support import setup_bind_and_activate, setup_flow  # noqa: F401

ADDRESS = "192.168.1.60"
CODE = "FH-AAAAA-BBBBB"
RECOVERY_CODE = "FHR-" + "a" * 64

# message type, provider, function that links the printer, position of the
# connections in its arguments, function that lists OrcaSlicer's connections.
ROUTES = [
    ("configure-anycubic", "anycubic", "configure_anycubic_bridge", 4,
     "_snapshot_local_anycubic_connections"),
    ("configure-creality", "creality", "configure_creality_bridge", 4,
     "_snapshot_local_creality_connections"),
    ("configure-prusalink", "prusalink", "configure_prusalink_bridge", 4,
     "_snapshot_local_prusalink_connections"),
    ("configure-flashforge", "flashforge", "configure_flashforge_bridge", 4,
     "_snapshot_local_flashforge_connections"),
    ("configure-sdcp", "sdcp", "configure_profile_lan_bridge", 5,
     "_snapshot_profile_lan_connections"),
    ("configure-elegoo_mqtt", "elegoo_mqtt", "configure_profile_lan_bridge", 5,
     "_snapshot_profile_lan_connections"),
]
LINKED = {
    "anycubic": "_load_anycubic_bindings", "creality": "_load_creality_bindings",
    "prusalink": "_load_prusalink_bindings", "flashforge": "_load_flashforge_bindings",
}


@pytest.fixture(params=ROUTES, ids=[route[1] for route in ROUTES])
def route(request, plugin_module, monkeypatch, tmp_path, setup_attempt_reports):
    """One brand's setup message with an OrcaSlicer that has no such printer."""
    plugin = plugin_module
    message, provider, configure, position, scan = request.param
    state = SimpleNamespace(
        plugin=plugin, provider=provider, used=[], delivered=[], linked=[],
        result={"ok": True, "code": "ok"}, reports=setup_attempt_reports, presets=[],
    )
    monkeypatch.setattr(plugin, "TYPED_ADDRESS_FILE", str(tmp_path / ".fh_typed_addresses.json"))
    monkeypatch.setattr(plugin.orca.host, "preset_bundle", lambda: SimpleNamespace(
        printers=SimpleNamespace(size=lambda: len(state.presets),
                                 preset=lambda index: state.presets[index]),
    ), raising=False)
    monkeypatch.setattr(plugin, "BACKGROUND_WORKER", SimpleNamespace(
        submit=lambda job, *args: job(*args) or True,
    ))
    monkeypatch.setattr(plugin, "_wake_usage_watch", lambda *_args: None)

    def link(*args):
        state.used.append(args[position])
        if state.result["ok"]:
            state.linked[:] = [{"physical_printer_id": args[position - 4], "serial": "S1"}]
        return dict(state.result)

    monkeypatch.setattr(plugin, configure, link)
    if provider in LINKED:
        monkeypatch.setattr(plugin, LINKED[provider], lambda: list(state.linked))
    else:
        monkeypatch.setattr(plugin, "_load_profile_lan_bindings",
                            lambda name: list(state.linked) if name == provider else [])
    catalog = plugin.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_deliver",
                        lambda kind, **data: state.delivered.append(data["result"]) or True)
    handler = {
        "anycubic": "handle_anycubic_message", "creality": "handle_creality_message",
        "prusalink": "handle_prusalink_message", "flashforge": "handle_flashforge_message",
    }.get(provider, "handle_profile_lan_message")

    def send(**fields):
        getattr(plugin, handler)(catalog, {
            "type": message, "requestId": "r1", "physicalPrinterId": 7, "materialSystemId": 9,
            "pairingCode": CODE, **fields,
        })

    def scanned():
        found = getattr(plugin, scan)()
        return found[provider] if isinstance(found, dict) else found

    state.send, state.scanned = send, scanned
    return state


def _hosts(connections):
    return [item["host"] for item in connections]


def test_the_typed_address_links_the_printer_and_the_watcher_keeps_it(route):
    route.send(host="http://%s/" % ADDRESS)

    assert _hosts(route.used[-1]) == [ADDRESS]
    assert route.delivered == [{"ok": True, "code": "ok"}] and route.reports == []
    # The profiles still say nothing about it: the next scan, also after a
    # restart, takes the address from the plugin's own storage.
    assert _hosts(route.scanned()) == [ADDRESS]
    # It belongs to this card and is not offered to another one.
    assert route.plugin._profile_connections(route.scanned()) == []


def test_a_lost_link_is_made_again_without_typing_the_address(route):
    route.send(host=ADDRESS)
    route.send()

    assert _hosts(route.used[-1]) == [ADDRESS]


def test_an_unlinked_printer_is_no_longer_read_at_its_typed_address(route):
    route.send(host=ADDRESS)
    route.linked.clear()

    assert route.scanned() == []


def test_a_failed_setup_keeps_no_address_and_tells_the_site_the_reason(route):
    route.result = {"ok": False, "code": "unreachable"}

    route.send(host=ADDRESS)

    assert route.delivered == [{"ok": False, "code": "unreachable"}]
    assert route.reports == [(CODE, route.provider, "orca_plugin_lan", "connect", "unreachable")]
    assert ADDRESS not in json.dumps(route.reports)
    assert route.plugin._load_typed_addresses() == []


def test_a_failed_repair_of_an_old_link_is_not_a_failed_setup(route):
    route.result = {"ok": False, "code": "unreachable"}

    route.send(host=ADDRESS, pairingCode=RECOVERY_CODE)

    assert route.delivered == [{"ok": False, "code": "unreachable"}] and route.reports == []


def test_a_setup_without_an_address_reports_that_no_printer_was_found(route):
    route.result = {"ok": False, "code": "notFound"}

    route.send()

    assert route.used == [[]]
    assert route.reports == [(CODE, route.provider, "orca_plugin_lan", "address", "notFound")]


@pytest.mark.parametrize("text", ["http://", "ftp//[", "http://user:pw@192.168.1.60/x?y", "   "])
def test_a_text_that_is_no_address_asks_no_printer(route, text):
    route.send(host=text)

    assert route.used == []
    assert route.delivered == [{"ok": False, "code": "unreachable"}]


def test_an_address_of_an_absurd_length_is_ignored(route):
    route.send(host="1" * 501)
    route.send(host={"a": 1})

    assert route.used == [] and route.delivered == []


# --------------------------------------------------------------------------- #
# Klipper
# --------------------------------------------------------------------------- #


@pytest.fixture
def klipper(setup_flow, monkeypatch, tmp_path):  # noqa: F811
    """A Moonraker that answers on its own port only, as without a web page."""
    plugin, catalog, context, results, uploads = setup_flow
    state = SimpleNamespace(
        plugin=plugin, catalog=catalog, context=context, results=results, uploads=uploads,
        serving={"http://192.168.1.50:7125"}, key="", windows=[], lan=True,
    )

    def printer(connection, path, payload=None, timeout=None, raw_text=False):
        if plugin._moonraker_base_url(connection["print_host"]) not in state.serving:
            return 0, {}, "timed out"
        if connection.get("api_key", "") != state.key:
            return 401, {}, ""
        if path == "/server/info":
            return 200, {"result": {"klippy_state": "ready", "moonraker_version": "v0.9.3"}}, ""
        return 200, {"result": {"objects": ["mmu", "print_stats"]}}, ""

    def resolve(host, port, error="outside"):
        if not state.lan:
            raise ValueError(error)
        return 2, 1, 6, (host, port)

    monkeypatch.setattr(plugin, "_moonraker_json", printer)
    monkeypatch.setattr(plugin, "_resolved_lan_address", resolve)
    monkeypatch.setattr(catalog, "_deliver_native_setup",
                        lambda kind, **data: state.windows.append(data))

    def probe(host, local=()):
        catalog._do_printer_setup({
            "type": "printer-setup", "operation": "probe", "requestId": "probe", "host": host,
        }, "token", list(local))

    state.probe = probe
    return state


def test_klipper_at_a_typed_address_is_checked_and_stays_connected(klipper):
    klipper.probe("192.168.1.50")

    probe = klipper.results[-1]
    assert probe["ok"] and probe["provider"] == "happy_hare"
    # The page and the site get no address, only an opaque reference.
    assert "192.168" not in json.dumps(probe)

    setup_bind_and_activate(klipper.catalog, klipper.context, probe)
    assert klipper.results[-1]["ok"] and klipper.uploads
    stored = klipper.plugin.local_setup_connections(klipper.context)
    assert [item["print_host"] for item in stored] == ["http://192.168.1.50:7125"]


def test_a_klipper_orca_already_knows_is_used_with_its_own_key(klipper):
    klipper.key = "profile-key"

    klipper.probe("http://192.168.1.50/", [{
        "connection_ref": "orca-1", "print_host": "192.168.1.50:7125", "api_key": "profile-key",
    }])

    connection = klipper.results[-1]["connection"]
    assert (connection["connection_ref"], connection["origin"]) == ("orca-1", "orca_profile")


def test_a_klipper_that_wants_a_key_is_finished_in_the_plugin_window(klipper):
    klipper.key = "typed-key"

    klipper.probe("192.168.1.50")

    # The key is typed in the plugin's window, never on the page.
    window = klipper.windows[-1]
    assert (window["host"], window["connectionRef"]) == ("http://192.168.1.50:7125", "")
    klipper.catalog._do_printer_setup({
        "type": "printer-setup-local", "operation": "probe", "requestId": "probe",
        "host": window["host"], "connectionRef": window["connectionRef"], "apiKey": "typed-key",
    }, "token", [])
    assert klipper.results[-1]["ok"] is True


def test_the_page_cannot_send_the_plugin_outside_the_local_network(klipper):
    klipper.lan = False
    klipper.serving = {"http://203.0.113.9"}

    klipper.probe("203.0.113.9")

    assert klipper.results == [] and klipper.windows[-1]["host"] == "http://203.0.113.9"


def test_a_klipper_that_is_off_is_reported_as_not_answering(klipper):
    klipper.serving = set()

    klipper.probe("192.168.1.50")

    assert klipper.results[-1] == {"ok": False, "code": "unreachable"}
