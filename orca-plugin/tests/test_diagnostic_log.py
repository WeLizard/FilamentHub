"""The log a problem report carries names why the plugin failed, never where.

Reports used to say only "HTTP 0": a certificate the computer does not trust,
OrcaSlicer's permission refused, a firewall and an unknown host name all looked
the same, and every answer to the person was a guess. Repeated routine lines
also pushed the useful part out of the size a report can carry.
"""

import socket
import ssl
import urllib.error
import urllib.request

import pytest

API_URL = "https://filamenthub.club/api/v1/auth/me"
PRINTER_URL = "http://192.168.1.57:7125/printer/info"


@pytest.fixture
def plugin(plugin_module, monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_module, "SYNC_LOG_FILE", str(tmp_path / "sync.log"))
    monkeypatch.setattr(plugin_module, "API_BASE", "https://filamenthub.club/api/v1")
    monkeypatch.setattr(plugin_module, "_NETWORK_FAILURES", {})
    monkeypatch.setattr(plugin_module, "_LOGGED_STATES", {})
    monkeypatch.setattr(plugin_module, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(plugin_module, "BAMBU_CONFIG_FILE", str(tmp_path / "bambu.json"))
    return plugin_module


def certificate_error():
    exc = ssl.SSLCertVerificationError(1, "certificate verify failed")
    exc.verify_message = "unable to get local issuer certificate"
    exc.reason = "CERTIFICATE_VERIFY_FAILED"
    return urllib.error.URLError(exc)


@pytest.mark.parametrize(
    ("make_error", "category"),
    [
        (certificate_error, "certificate"),
        # OrcaSlicer's audit refuses with a bare PermissionError.
        (lambda: urllib.error.URLError(PermissionError("network access to x denied")),
         "refused by OrcaSlicer permission"),
        # The system refusing the socket carries an error number.
        (lambda: PermissionError(13, "forbidden by its access permissions"),
         "blocked by the system (firewall or antivirus)"),
        (lambda: urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "name lookup"),
        (lambda: urllib.error.URLError(TimeoutError("timed out")), "timeout"),
        (lambda: ConnectionRefusedError(10061, "refused"), "connection refused"),
        (lambda: ConnectionResetError(10054, "reset by 10.0.0.2"), "connection dropped"),
    ],
)
def test_each_cause_has_its_own_name(plugin, make_error, category):
    assert plugin.network_failure_reason(make_error())[0] == category


def test_a_printer_rejecting_its_code_is_not_called_a_network_refusal(plugin):
    assert plugin.network_failure_reason(plugin.BambuAuthRejected("code 12345678")) is None
    assert plugin.failure_text(plugin.BambuAuthRejected("code 12345678")) == "BambuAuthRejected"


def test_an_address_inside_an_exception_message_stays_out(plugin):
    exc = urllib.error.URLError("no route to 192.168.1.57:7125 or 'printer.local' [fe80::1]")
    text = plugin.failure_text(exc)
    assert "192.168" not in text and "printer.local" not in text and "fe80" not in text


def fail_then_answer(plugin, monkeypatch, errors):
    def urlopen(request, timeout=None, context=None):
        if errors:
            raise errors.pop(0)
        return object()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def test_a_run_of_failures_is_one_line_and_the_recovery_another(plugin, monkeypatch):
    errors = [certificate_error() for _ in range(5)]
    fail_then_answer(plugin, monkeypatch, errors)
    request = plugin._plugin_request(API_URL)
    for _ in range(5):
        with pytest.raises(urllib.error.URLError):
            plugin._urlopen_noted(request, 1)
    assert "FilamentHub failing since" in plugin._network_state_line()

    plugin._urlopen_noted(request, 1)

    log = plugin.read_sync_log()
    assert log.count("network: FilamentHub unreachable, certificate: unable to get local issuer certificate") == 1
    assert "network: FilamentHub answers again after 5 failed requests" in log
    assert plugin._network_state_line() == "no failures since start"


def test_a_printer_failure_is_logged_without_its_address(plugin, monkeypatch):
    fail_then_answer(plugin, monkeypatch, [urllib.error.URLError(TimeoutError("timed out"))])
    with pytest.raises(urllib.error.URLError):
        plugin._urlopen_noted(plugin._plugin_request(PRINTER_URL), 1)

    log = plugin.read_sync_log()
    assert "network: printer unreachable, timeout" in log
    assert "192.168" not in log


def test_an_http_error_means_the_server_answered(plugin, monkeypatch):
    answered = urllib.error.HTTPError(API_URL, 503, "busy", {}, None)
    fail_then_answer(plugin, monkeypatch, [certificate_error(), answered])
    request = plugin._plugin_request(API_URL)
    with pytest.raises(urllib.error.URLError):
        plugin._urlopen_noted(request, 1)
    with pytest.raises(urllib.error.HTTPError):
        plugin._urlopen_noted(request, 1)

    assert "FilamentHub answers again" in plugin.read_sync_log()


def test_the_report_states_what_the_person_sees(plugin, monkeypatch):
    for loader in (
        "_load_moonraker_usage_links", "_load_flashforge_bindings", "_load_anycubic_bindings",
        "_load_prusalink_bindings", "_load_creality_bindings",
    ):
        monkeypatch.setattr(plugin, loader, lambda: [])
    monkeypatch.setattr(plugin, "_load_profile_lan_bindings", lambda _provider: [{}])
    fail_then_answer(plugin, monkeypatch, [urllib.error.URLError(PermissionError("denied"))])
    with pytest.raises(urllib.error.URLError):
        plugin._urlopen_noted(plugin._plugin_request(API_URL), 1)

    report = plugin.diagnostic_report_text()

    assert "\nServer filamenthub.club\n" in report
    assert "\nSigned in no\n" in report
    assert "\nBackground threads " in report
    assert "Printer connections Bambu 0 (missing), Klipper 0, Flashforge 0" in report
    assert "sdcp 1" in report.lower()
    assert "Network FilamentHub failing since" in report
    assert "refused by OrcaSlicer permission" in report
    assert "\nReport made " in report and " UTC" in report


def test_missing_bambu_settings_are_logged_once_not_on_every_read(plugin):
    for _ in range(4):
        plugin.load_bambu_config_diagnostic()

    assert plugin.read_sync_log().count("bambu_local_config_missing") == 1


def test_routine_page_messages_are_logged_once_per_start(plugin):
    catalog = plugin.FilamentHubCatalog()
    for _ in range(3):
        catalog._handle_message({"type": "auth-state", "source": "elsewhere"})
        catalog._handle_message({"type": "profile-changed", "source": "elsewhere"})

    log = plugin.read_sync_log()
    assert log.count("type=auth-state") == 1
    assert log.count("type=profile-changed") == 3
