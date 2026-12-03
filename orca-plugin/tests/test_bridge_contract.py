"""The plugin's side of contracts/plugin-bridge.json.

The page is written against that file. On 2026-12-02 the two had drifted: the
page probed every printer the plugin listed, the plugin probes only Klipper
and answered the rest "not found", and people read "printer not responding".
Each side had its own tests and both suites were green.
"""

import json

from .filamenthub_plugin_test_support import PLUGIN_ROOT, setup_flow  # noqa: F401

CONTRACT = json.loads(
    (PLUGIN_ROOT.parent / "contracts" / "plugin-bridge.json").read_text(encoding="utf-8")
)
SETUP = CONTRACT["printer_setup"]


def _listed(plugin, catalog, results, monkeypatch):
    """A list with a Klipper printer from a profile and a Bambu printer from the network."""
    monkeypatch.setattr(plugin, "discover_lan_printers", lambda: ([
        {"provider": "bambu", "host": "192.168.1.42", "serial": "SERIAL-42",
         "label": "Workshop P2S", "source": "network"},
    ], True))
    catalog._do_printer_setup(
        {"operation": "list", "discovery": True, "requestId": "list"}, "token",
        [{"connection_ref": "klipper-1", "label": "Voron", "print_host": "192.168.1.80:7125"}],
    )
    return results[-1]["candidates"]


def test_the_plugin_offers_exactly_the_declared_capabilities(plugin_module):
    assert sorted(plugin_module.PLUGIN_CAPABILITIES) == sorted(CONTRACT["capabilities"])


def test_a_found_printer_carries_the_declared_fields_and_no_address(setup_flow, monkeypatch):
    plugin, catalog, _context, results, _uploads = setup_flow
    candidates = _listed(plugin, catalog, results, monkeypatch)
    declared = SETUP["candidate"]

    assert {item["provider"] for item in candidates} == {"moonraker", "bambu"}
    for item in candidates:
        assert set(declared["required"]) <= set(item)
        assert set(item) <= set(declared["required"]) | set(declared["optional"])
        assert item["provider"] in declared["providers"]
        assert item["source"] in declared["sources"]
    # The address stays on the computer, whatever the field would be called.
    assert "192.168" not in json.dumps(candidates)


def test_only_the_declared_connections_are_probed(setup_flow, monkeypatch):
    plugin, catalog, _context, results, _uploads = setup_flow
    candidates = _listed(plugin, catalog, results, monkeypatch)

    answers = {}
    for item in candidates:
        catalog._do_printer_setup(
            {"operation": "probe", "requestId": "probe", "connectionRef": item["connectionRef"]},
            "token", [{"connection_ref": "klipper-1", "label": "Voron", "print_host": "192.168.1.80:7125"}],
        )
        answers[item["provider"]] = results[-1]

    for provider, answer in answers.items():
        if provider in SETUP["probe"]["providers"]:
            assert answer["ok"] is True and answer["probeId"]
        else:
            # The page relies on this code to tell "not probed here" from a
            # printer that is down.
            assert answer["ok"] is False
            assert answer["code"] == SETUP["probe"]["not_found_code"]
