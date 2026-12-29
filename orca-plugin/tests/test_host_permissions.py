"""Up-front permission declaration and the system-browser helper."""

import datetime
import json
import os
import platform
import socket
import sys
from contextlib import nullcontext

import pytest

from .filamenthub_plugin_test_support import _module_with_pages


# An audit hook cannot be removed, so one is installed for the module and
# hands what it sees to whoever is listening.
_AUDIT_LISTENERS = []


def _audit(event, args):
    if _AUDIT_LISTENERS and event.split(".", 1)[0] in {"urllib", "socket", "http"}:
        for listener in list(_AUDIT_LISTENERS):
            listener((event, args[0] if args else None))


sys.addaudithook(_audit)


@pytest.fixture
def logged(plugin_module, monkeypatch):
    lines = []
    monkeypatch.setattr(plugin_module, "fh_log", lines.append)
    return lines


def test_no_request_permissions_on_host_is_skipped(plugin_module, monkeypatch, logged):
    monkeypatch.delattr(plugin_module.orca, "request_permissions", raising=False)

    assert plugin_module.declare_host_permissions() is False
    assert logged == []


def test_modern_host_receives_both_production_origins_and_threading(
    plugin_module, monkeypatch, logged
):
    calls = []
    def modern_host(*, network=(), threading=False):
        calls.append({"network": network, "threading": threading})

    monkeypatch.setattr(plugin_module, "DEV_CONTOUR", False)
    monkeypatch.setattr(plugin_module, "SITE_URL", "https://filamenthub.club")
    monkeypatch.setattr(
        plugin_module.orca, "request_permissions", modern_host, raising=False,
    )

    assert plugin_module.declare_host_permissions() is True
    assert calls == [{
        "network": ["https://filamenthub.ru", "https://filamenthub.club"],
        "threading": True,
    }]
    assert logged == []


@pytest.mark.parametrize("site", ["http://localhost:3000", "https://fh-test.example:4443"])
def test_development_declares_only_its_actual_site(plugin_module, monkeypatch, site):
    calls = []
    monkeypatch.setattr(plugin_module, "DEV_CONTOUR", True)
    monkeypatch.setattr(plugin_module, "_LINK_OPENER", r"C:\Windows\explorer.exe")
    monkeypatch.setattr(plugin_module, "SITE_URL", site)
    monkeypatch.setattr(
        plugin_module.orca, "request_permissions",
        lambda **kwargs: calls.append(kwargs), raising=False,
    )

    assert plugin_module.declare_host_permissions() is True
    assert len(calls) == 1
    assert calls[0]["network"] == [site]
    assert "process" not in calls[0]
    assert calls[0]["network_socket"] == plugin_module.lan_search_socket_targets()
    assert calls[0]["threading"] is True


def test_legacy_host_without_network_keyword_still_receives_threading(
    plugin_module, monkeypatch, logged
):
    calls = []
    def legacy_host(*, threading=False):
        calls.append({"threading": threading})

    monkeypatch.setattr(plugin_module.orca, "request_permissions", legacy_host, raising=False)

    assert plugin_module.declare_host_permissions() is True
    assert calls == [{"threading": True}]
    assert logged == []


def test_fs_read_only_host_is_skipped_quietly(plugin_module, monkeypatch, logged):
    def old_host(fs_read=()):
        raise AssertionError("must not be called with this signature")

    monkeypatch.setattr(plugin_module.orca, "request_permissions", old_host, raising=False)

    assert plugin_module.declare_host_permissions() is False
    assert len(logged) == 1


def test_host_validation_error_is_not_mistaken_for_an_older_signature(
    plugin_module, monkeypatch
):
    calls = []
    def broken(**_kwargs):
        calls.append(_kwargs)
        raise ValueError("called outside plugin discovery context")

    monkeypatch.setattr(plugin_module.orca, "request_permissions", broken, raising=False)

    with pytest.raises(ValueError, match="discovery context"):
        plugin_module.declare_host_permissions()
    assert len(calls) == 1


@pytest.mark.parametrize("message", [
    "permission registry is unavailable",
    "request_permissions() got an unexpected keyword argument 'network'",
])
def test_type_error_from_host_body_is_not_retried(plugin_module, monkeypatch, message):
    calls = []
    def broken(**kwargs):
        calls.append(kwargs)
        raise TypeError(message)

    monkeypatch.setattr(plugin_module.orca, "request_permissions", broken, raising=False)

    with pytest.raises(TypeError) as failure:
        plugin_module.declare_host_permissions()
    assert str(failure.value) == message
    assert len(calls) == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_permission_refusal_aborts_registration_without_retry_or_capabilities(
    plugin_module, monkeypatch, legacy
):
    calls, registered = [], []
    def modern_host(*, network=(), network_socket=(), threading=False):
        calls.append((network, threading))
        raise PermissionError("permission denied")

    def legacy_host(*, threading=False):
        calls.append(threading)
        raise PermissionError("permission denied")

    monkeypatch.setattr(
        plugin_module.orca, "request_permissions",
        legacy_host if legacy else modern_host, raising=False,
    )
    monkeypatch.setattr(plugin_module.orca, "register_capability", registered.append)

    with pytest.raises(PermissionError, match="permission denied"):
        plugin_module.FilamentHubPlugin().register_capabilities()
    assert len(calls) == 1
    assert registered == []


def test_explicit_false_from_a_host_shim_is_respected(plugin_module, monkeypatch):
    monkeypatch.setattr(
        plugin_module.orca, "request_permissions", lambda **_kwargs: False, raising=False,
    )
    with pytest.raises(PermissionError, match="permission request denied"):
        plugin_module.declare_host_permissions()


@pytest.mark.parametrize("signature, keyword, unavailable", [
    ("network_http: list[str] = [], threading: bool = False", "network", True),
    ("fs_read: list[str] = []", "threading", True),
    ("network: list[str] = [], threading: bool = False", "network", False),
])
def test_pybind_legacy_signature_detection_does_not_downgrade_supported_arguments(
    plugin_module, signature, keyword, unavailable
):
    # pybind11's binder raises this before entering C++; its TypeError has only
    # the call-site frame, unlike a Python implementation throwing from its body.
    error = TypeError(
        "request_permissions(): incompatible function arguments. "
        "The following argument types are supported:\n"
        "    1. (%s) -> None\n\nInvoked with: kwargs: %s=[]" % (signature, keyword)
    )
    assert plugin_module._unsupported_permission_keyword(len, error, keyword) is unavailable


def test_native_host_error_needs_its_supported_signature_before_fallback(plugin_module):
    # Native bodies do not add a Python traceback frame. Without a pybind
    # signature, this message cannot prove that the binder rejected the call.
    error = TypeError("request_permissions() got an unexpected keyword argument 'network'")
    assert not plugin_module._unsupported_permission_keyword(len, error, "network")


def test_loading_signin_and_diagnostics_never_query_the_computer_hostname(
    monkeypatch, tmp_path
):
    def forbidden(*_args, **_kwargs):
        pytest.fail("opening FilamentHub must not request a cosmetic hostname")

    monkeypatch.setattr(socket, "gethostname", forbidden)
    monkeypatch.setattr(socket, "getfqdn", forbidden)
    monkeypatch.setattr(platform, "node", forbidden)
    monkeypatch.setattr(platform, "platform", forbidden)
    module, registered = _module_with_pages(native_lifecycle=True)
    monkeypatch.setattr(module, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(module, "WORKSTATION_KEY_FILE", str(tmp_path / "key.json"))
    monkeypatch.setattr(module, "SYNC_LOG_FILE", str(tmp_path / "sync.log"))
    monkeypatch.setattr(module, "wake_bambu_bridge_runtime", lambda **_kwargs: None)
    module.FilamentHubPlugin().register_capabilities()
    page = next(cls() for cls in registered if cls is module.FilamentHubPage)
    monkeypatch.setattr(page._catalog, "_auto_sync", lambda **_kwargs: True)

    assert "<!DOCTYPE html>" in page.get_ui()
    for token in ("first-session", "refreshed-session"):
        page.on_message({
            "source": "filamenthub-plugin", "type": "auth-token",
            "bridgeSession": page._catalog._direct_bridge_session,
            "accessToken": token,
        })

    states = [item for item in page.posted_messages if item["type"] == "workstation-key-state"]
    assert len(states) == 2
    assert all(item["name"] == "OrcaSlicer" and item["keyId"] is None for item in states)
    report = module.diagnostic_report_text()
    assert "Python %s\n" % ".".join(map(str, module.sys.version_info[:3])) in report
    # The Windows build follows the platform: old builds lack newer root certificates.
    assert "\nOS %s" % module.sys.platform in report
    assert "TLS certificates %s\n" % module._SSL_CA_SOURCE in report


class _RecordingContext:
    def __init__(self, fail_on=()):
        self.loaded = []
        self.fail_on = set(fail_on)

    def load_verify_locations(self, cafile):
        if cafile in self.fail_on:
            raise OSError("unreadable")
        self.loaded.append(cafile)


def _no_default_certificates():
    from types import SimpleNamespace

    return SimpleNamespace(cafile=None, capath=None)


def test_tls_context_uses_a_system_bundle_when_bundled_python_has_none(plugin_module, tmp_path):
    # Orca's bundled Python on macOS looks for certificates under its build
    # prefix; without a fallback every request to FilamentHub fails.
    unreadable = tmp_path / "broken.pem"
    unreadable.write_text("x")
    bundle = tmp_path / "cert.pem"
    bundle.write_text("x")
    context = _RecordingContext(fail_on={str(unreadable)})

    _, source = plugin_module.create_tls_context(
        platform="darwin",
        verify_paths=_no_default_certificates(),
        candidates=(str(tmp_path / "missing.pem"), str(unreadable), str(bundle)),
        context_factory=lambda: context,
    )

    assert source == str(bundle)
    assert context.loaded == [str(bundle)]


def test_tls_context_keeps_working_defaults_untouched(plugin_module, tmp_path):
    from types import SimpleNamespace

    bundle = tmp_path / "cert.pem"
    bundle.write_text("x")
    for platform, paths in (
        ("win32", _no_default_certificates()),
        ("linux", SimpleNamespace(cafile=None, capath="/etc/ssl/certs")),
    ):
        context = _RecordingContext()
        _, source = plugin_module.create_tls_context(
            platform=platform,
            verify_paths=paths,
            candidates=(str(bundle),),
            context_factory=lambda: context,
        )
        assert source == "system"
        assert context.loaded == []


def test_open_in_system_browser_falls_back_to_webbrowser(plugin_module, monkeypatch):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(plugin_module.sys, "platform", "linux")

    assert plugin_module.open_in_system_browser("https://filamenthub.ru/x") is True
    assert opened == ["https://filamenthub.ru/x"]


@pytest.mark.parametrize("permitted", [True, False])
def test_windows_link_does_not_import_browser_helpers_before_or_after_consent(
    plugin_module, monkeypatch, permitted,
):
    # Importing webbrowser inside Orca on Windows can trigger untargeted
    # file audit prompts before the actual Explorer permission question.
    monkeypatch.setitem(sys.modules, "webbrowser", None)
    monkeypatch.setattr(plugin_module.sys, "platform", "win32")
    monkeypatch.setattr(plugin_module, "_LINK_OPENER", r"C:\Windows\explorer.exe")
    attempts = []

    def open_link(program, *_args):
        attempts.append(program)
        if not permitted:
            raise PermissionError("denied by the host audit")

    monkeypatch.setattr(plugin_module.os, "startfile", open_link, raising=False)
    assert plugin_module.open_site_path("/") is permitted
    assert attempts == [plugin_module._LINK_OPENER]


def test_every_link_on_windows_goes_through_one_audited_program(plugin_module, monkeypatch):
    # OrcaSlicer saves os.startfile(url) under the whole URL, so each new link
    # and each sign-in (a fresh flow id) asked again. One program by its full
    # path, with the link as its argument, is one runtime grant.
    started = []
    opener = r"C:\Windows\explorer.exe"
    monkeypatch.setattr(plugin_module.sys, "platform", "win32")
    monkeypatch.setattr(plugin_module, "_LINK_OPENER", opener)
    monkeypatch.setattr(
        plugin_module.os, "startfile", lambda *args: started.append(args), raising=False,
    )

    for url in (
        "https://filamenthub.ru/auth/continue?flow=" + "a" * 32,
        "https://filamenthub.ru/wiki?x=1,2&y=\"z\"",
    ):
        assert plugin_module.open_in_system_browser(url) is True
    assert {args[0] for args in started} == {opener}
    assert started[1] == (opener, "open", '"https://filamenthub.ru/wiki?x=1,2&y=%22z%22"')
    assert plugin_module.open_in_system_browser("file:///C:/Windows/system32/calc.exe") is False
    assert len(started) == 2


def test_a_refused_link_program_is_not_retried_through_another_launcher(
    plugin_module, monkeypatch,
):
    import webbrowser

    def refused(*_args):
        raise PermissionError("denied by the host audit")

    monkeypatch.setattr(plugin_module.sys, "platform", "win32")
    monkeypatch.setattr(plugin_module, "_LINK_OPENER", r"C:\Windows\explorer.exe")
    monkeypatch.setattr(plugin_module.os, "startfile", refused, raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda _url: pytest.fail("a second launcher was tried"))

    assert plugin_module.open_in_system_browser("https://filamenthub.ru/") is False


def test_open_site_path_follows_the_server_setting_without_reload(plugin_module, monkeypatch):
    opened = []
    monkeypatch.setattr(plugin_module, "open_in_system_browser", lambda url: opened.append(url) or True)
    monkeypatch.setattr(plugin_module, "DEV_CONTOUR", False)
    monkeypatch.setattr(plugin_module, "SITE_URL_ENV_OVERRIDE", "")
    monkeypatch.setattr(plugin_module, "SITE_URL", plugin_module.PROD_SITE_URL)
    monkeypatch.setitem(plugin_module._PLUGIN_SETTINGS, "server", "club")

    assert plugin_module.open_site_path("/") is True
    assert opened == ["https://filamenthub.club/"]


def test_heavy_modules_are_not_loaded_by_the_plugin_import():
    source = open(
        os.path.join(os.path.dirname(__file__), "..", "filamenthub_plugin.py"),
        encoding="utf-8",
    ).read()
    for line in source.splitlines():
        assert line not in {"import ftplib", "import webbrowser", "import ctypes"}
    assert "ctypes" not in source


def test_printer_address_awaiting_orcas_permission_is_not_reported_as_unreachable(
    plugin_module, monkeypatch
):
    plugin = plugin_module

    def refused(_request, **_kwargs):
        raise plugin.urllib.error.URLError(PermissionError("denied by the host audit"))

    monkeypatch.setattr(plugin.urllib.request, "urlopen", refused)
    monkeypatch.setattr(plugin, "external_operation", nullcontext)
    connection = {"print_host": "http://192.168.1.50:7125", "connection_ref": "ref-1"}

    # The person can act on this: approve the address in OrcaSlicer and retry.
    with pytest.raises(ValueError, match="^host_permission$"):
        plugin.probe_printer_setup({"discovery_key": "a" * 64}, connection, "orca_profile")

    # A printer that simply does not answer keeps its own outcome.
    def silent(_request, **_kwargs):
        raise plugin.urllib.error.URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr(plugin.urllib.request, "urlopen", silent)
    with pytest.raises(ValueError, match="^unreachable$"):
        plugin.probe_printer_setup({"discovery_key": "a" * 64}, connection, "orca_profile")


def test_a_sync_does_not_ask_again_about_an_address_orcaslicer_just_refused(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    connection = {"print_host": "voron.local", "api_key": ""}
    asked = []
    refused = True

    class _Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def getcode(self):
            return 200

        def read(self, _size=-1):
            return b'{"result": {"value": "8a1f0c2e-7b6d-4c3a-9e5f-1d2c3b4a5968"}}'

    def urlopen(request, _timeout):
        asked.append(request.full_url)
        if refused:
            raise PermissionError("Printer network access denied")
        return _Answer()

    logged = []
    monkeypatch.setattr(plugin, "_urlopen_authorized", urlopen)
    monkeypatch.setattr(plugin, "_HOST_PERMISSION_QUIET", {})
    monkeypatch.setattr(plugin, "fh_log", logged.append)

    # Every sync reads the identity of every Klipper printer OrcaSlicer knows.
    assert plugin._observe_moonraker_identity(connection) is None
    assert plugin._observe_moonraker_identity(connection) is None
    assert plugin._observe_moonraker_identity({"print_host": "VORON.local", "api_key": ""}) is None
    # One question for the person, not one per sync.
    assert len(asked) == 1

    # The same sync goes on to read Happy Hare and the usage link from that
    # printer; those reads leave the refused address alone as well.
    with plugin.unattended_printer_reads():
        assert plugin._moonraker_json(connection, "/printer/objects/list")[2] == "host_permission"
        assert plugin._moonraker_json(connection, "/server/config")[2] == "host_permission"
    assert len(asked) == 1
    # The log says once that the address is waiting, without naming it.
    waiting = [line for line in logged if "waiting for OrcaSlicer's answer" in line]
    assert waiting == ["host_permission: a printer address is waiting for OrcaSlicer's answer"]

    # The person presses the check in the wizard: that asks at once.
    assert plugin._moonraker_json(connection, "/printer/objects/list")[2] == "host_permission"
    assert len(asked) == 2

    refused = False
    # Allowed in the meantime: the person's next check gets through, and
    # unattended reads follow it.
    assert plugin._moonraker_json(connection, "/printer/objects/list")[0] == 200
    assert plugin._observe_moonraker_identity(connection) == "8a1f0c2e7b6d4c3a9e5f1d2c3b4a5968"


def test_a_refused_printer_search_stops_at_once_and_is_not_repeated_on_its_own(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    opened = []

    class _Refused:
        def __init__(self, *_args):
            opened.append(self)

        def setsockopt(self, *_args):
            pass

        def bind(self, _address):
            raise PermissionError("Local network access denied")

        def close(self):
            pass

    monkeypatch.setattr(plugin, "_HOST_PERMISSION_QUIET", {})
    monkeypatch.setattr(plugin, "ensure_worker_generation_active", lambda: None)
    monkeypatch.setattr(plugin.socket, "socket", _Refused)
    monkeypatch.setattr(
        plugin.socket, "getaddrinfo",
        lambda *_args: pytest.fail("the search went on after OrcaSlicer refused it"),
    )

    assert plugin.discover_lan_printers(0.1) == ([], False)
    # One socket, one question: the dozen sockets after it were not tried.
    assert len(opened) == 1
    # The wizard opening again does not search; the Search button would.
    assert plugin.lan_search_refused_lately() is True


def test_a_host_that_takes_socket_addresses_is_told_the_whole_printer_search(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    calls = []
    monkeypatch.setattr(plugin, "_LAN_SEARCH_DECLARED", False)
    monkeypatch.setattr(plugin, "DEV_CONTOUR", True)
    monkeypatch.setattr(plugin, "SITE_URL", "http://localhost:3000")
    monkeypatch.setattr(
        plugin.orca, "request_permissions",
        lambda **kwargs: calls.append(kwargs), raising=False,
    )

    assert plugin.declare_host_permissions() is True
    # One prompt while loading covers the search; nothing is left to ask later.
    assert calls[0]["network_socket"] == plugin.lan_search_socket_targets()
    assert "('0.0.0.0', 2021)" in calls[0]["network_socket"]
    # OrcaSlicer cannot match an empty host to what it allowed before, and
    # would ask about it again on every start.
    assert not [target for target in calls[0]["network_socket"] if target.startswith("(''")]
    assert plugin._LAN_SEARCH_DECLARED is True

    # A host without that keyword gets the request it understands, and the
    # search stays as it was there.
    def older_host(*, network=(), threading=False):
        calls.append("older")

    monkeypatch.setattr(plugin.orca, "request_permissions", older_host, raising=False)
    assert plugin.declare_host_permissions() is True
    assert calls[-1] == "older"
    assert plugin._LAN_SEARCH_DECLARED is False


@pytest.mark.parametrize("address, origin", [
    ("http://192.168.1.50:7125/prefix", "http://192.168.1.50"),
    ("https://Voron.local:7130", "https://voron.local"),
    ("192.168.1.60", "http://192.168.1.60"),
    ("fe80::1", "http://[fe80::1]"),
    ("ftp://192.168.1.60", ""),
    ("", ""),
])
def test_a_printer_is_asked_about_as_one_whole_address(plugin_module, address, origin):
    # Only this form is remembered by OrcaSlicer for every path and port.
    assert plugin_module.printer_address_origin(address) == origin


class _Question:
    """OrcaSlicer's answer to the question about one address."""

    def __init__(self):
        self.asked = []
        self.allowed = False

    def open(self, origin):
        self.asked.append(origin)
        if not self.allowed:
            raise PermissionError("Plugin attempted audited operation without permission")


def test_a_klipper_printer_brings_one_question_not_one_per_request(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    question = _Question()
    requested = []

    class _Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def getcode(self):
            return 200

        def read(self, _size=-1):
            return b"{}"

    def urlopen(request, _timeout):
        requested.append(request.full_url)
        return _Answer()

    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_QUESTION", question)
    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_ASKED", {})
    monkeypatch.setattr(plugin, "_HOST_PERMISSION_QUIET", {})
    monkeypatch.setattr(plugin, "_urlopen_authorized", urlopen)
    monkeypatch.setattr(plugin, "fh_log", lambda _line: None)
    connection = {"print_host": "http://192.168.1.50:7125", "api_key": ""}

    # The wizard reads several things, and the page repeats a step a second later.
    for path in ("/server/info", "/printer/objects/list", "/server/info"):
        assert plugin._moonraker_json(connection, path)[2] == "host_permission"
    # One question, about the printer, and no request that would add a
    # question about its own path.
    assert question.asked == ["http://192.168.1.50"]
    assert requested == []

    # Later the person presses the check again: that asks again.
    plugin._PRINTER_ADDRESS_ASKED.clear()
    assert plugin._moonraker_json(connection, "/server/info")[2] == "host_permission"
    assert len(question.asked) == 2

    question.allowed = True
    plugin._PRINTER_ADDRESS_ASKED.clear()
    assert plugin._moonraker_json(connection, "/server/info")[0] == 200
    assert plugin._moonraker_json(connection, "/server/config")[0] == 200
    assert requested == [
        "http://192.168.1.50:7125/server/info", "http://192.168.1.50:7125/server/config",
    ]


def test_a_printer_reached_by_socket_is_asked_about_before_anything_is_looked_up(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    question = _Question()
    looked_up = []

    def getaddrinfo(host, port, **_kwargs):
        looked_up.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.168.1.60", port))]

    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_QUESTION", question)
    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_ASKED", {})
    monkeypatch.setattr(plugin, "external_operation", nullcontext)
    monkeypatch.setattr(plugin.socket, "getaddrinfo", getaddrinfo)

    with pytest.raises(PermissionError):
        plugin._resolved_lan_address("192.168.1.60", 8883)
    # The lookup would have been a second question, about the same printer.
    assert question.asked == ["http://192.168.1.60"]
    assert looked_up == []

    question.allowed = True
    plugin._PRINTER_ADDRESS_ASKED.clear()
    assert plugin._resolved_lan_address("192.168.1.60", 8883)[3] == ("192.168.1.60", 8883)
    assert question.asked == ["http://192.168.1.60"] * 2
    # A printer given by name is connected to at its address: that is asked too.
    assert plugin._resolved_lan_address("printer.local", 8883)[3] == ("192.168.1.60", 8883)
    assert question.asked[2:] == ["http://printer.local", "http://192.168.1.60"]


def test_the_question_about_a_printer_sends_nothing_to_it(plugin_module, monkeypatch):
    plugin = plugin_module
    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_ASKED", {})
    monkeypatch.setattr(
        plugin.socket, "socket",
        lambda *_args, **_kwargs: pytest.fail("asking about an address opened a socket"),
    )
    monkeypatch.setattr(
        plugin.socket, "getaddrinfo",
        lambda *_args, **_kwargs: pytest.fail("asking about an address looked it up"),
    )
    seen = []
    _AUDIT_LISTENERS.append(seen.append)
    try:
        plugin.ask_for_printer_address("https://192.168.1.50:7130/prefix")
    finally:
        _AUDIT_LISTENERS.remove(seen.append)
    # What OrcaSlicer's audit sees: the whole address, as a URL without a path.
    assert seen == [("urllib.Request", "https://192.168.1.50")]


def test_a_declared_printer_search_touches_only_the_addresses_it_declared(
    plugin_module, monkeypatch,
):
    plugin = plugin_module
    touched, cards = [], []

    class _Socket:
        def __init__(self, *_args):
            pass

        def setsockopt(self, _level, option, value):
            if option == socket.IP_MULTICAST_IF:
                cards.append(socket.inet_ntoa(value))

        def setblocking(self, _flag):
            pass

        def bind(self, address):
            touched.append(str(address))

        def sendto(self, _data, address):
            touched.append(str(address))

        def close(self):
            pass

    def getaddrinfo(name, *_args):
        touched.append(name)
        return [(socket.AF_INET, socket.SOCK_DGRAM, 0, "", (address, 0))
                for address in ("192.168.7.20", "172.18.0.1")]

    monkeypatch.setattr(plugin, "_LAN_SEARCH_DECLARED", True)
    monkeypatch.setattr(plugin, "_HOST_PERMISSION_QUIET", {})
    monkeypatch.setattr(plugin, "ensure_worker_generation_active", lambda: None)
    monkeypatch.setattr(plugin, "external_operation", nullcontext)
    monkeypatch.setattr(plugin.socket, "socket", _Socket)
    monkeypatch.setattr(plugin.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(
        plugin.socket, "gethostname",
        lambda: pytest.fail("the computer's name was asked for through a socket call"),
    )
    monkeypatch.setattr(plugin.select, "select", lambda *_args: ([], [], []))

    assert plugin.discover_lan_printers(0.1) == ([], True)
    # A host outside the declaration would be one more question each search;
    # OrcaSlicer allows a declared host with all its ports. The computer's own
    # addresses are looked up by the empty name, which names no host.
    def host(target):
        return target.split("'")[1] if target.startswith("(") else target

    declared = {host(target) for target in plugin.lan_search_socket_targets()} | {""}
    assert {host(target) for target in touched} <= declared
    assert not [target for target in touched if target.startswith("(''")]
    assert "('192.168.7.255', 48899)" not in touched
    # Both network cards are still searched.
    assert cards == ["172.18.0.1", "192.168.7.20"]


def test_legacy_search_keeps_the_current_ipv4_subnet_broadcast(plugin_module):
    assert plugin_module._flashforge_broadcast_addresses(
        ["192.168.7.20", "10.42.8.9", "172.18.0.1", "127.0.0.1"]
    ) == [
        "10.42.8.255", "172.18.0.255", "192.168.0.255", "192.168.1.255",
        "192.168.7.255", "255.255.255.255",
    ]


# Runs in a fresh interpreter: an audit hook sees the whole import only there.
_LOAD_AUDIT_SCRIPT = r'''
import json, os, sys
from types import ModuleType, SimpleNamespace

plugin_root = sys.argv[1]
stdlib = [os.path.normcase(os.path.realpath(p)) for p in (sys.base_prefix, sys.prefix)]
own = os.path.normcase(os.path.realpath(plugin_root))
# Interpreter work that names no file, socket or process.
quiet = {"import", "exec", "compile", "marshal.dumps", "marshal.loads", "builtins.id",
         "object.__getattr__", "object.__setattr__", "object.__delattr__",
         "sys._getframe", "sys._getframemodulename", "code.__new__", "function.__new__",
         "os.add_dll_directory", "ctypes.dlsym", "time.sleep"}
files = {"open", "os.listdir", "os.scandir", "os.mkdir", "os.remove", "os.rename",
         "os.replace", "os.chmod", "os.utime", "os.rmdir", "shutil.copyfile", "glob.glob",
         "os.walk", "os.truncate"}
phase = None
seen = []

def inside(path, roots):
    real = os.path.normcase(os.path.realpath(path))
    return any(real == root or real.startswith(root + os.sep) for root in roots)

def hook(event, args):
    if phase is None or event in quiet:
        return
    if event in files and args and isinstance(args[0], int):
        return  # an already opened descriptor was judged when it was opened
    if event in files and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.fsdecode(args[0])
        if event == "open":
            write = any(flag in str(args[1]) for flag in "wax+")
        else:
            write = event not in {"os.listdir", "os.scandir", "glob.glob", "os.walk"}
        # The installed plugin lives inside data_dir, which the host allows.
        if inside(path, [own]) or (not write and inside(path, stdlib)):
            return
        seen.append([phase, event, path])
        return
    seen.append([phase, event, repr(args)[:120]])

class Lifecycle:
    def on_load(self): return None
    def on_unload(self): return None

class Pages(Lifecycle):
    def post_message(self, message): return None

def ui_thread_only(*_args, **_kwargs):
    raise RuntimeError("UI thread only")

registered = []
orca = ModuleType("orca")
orca.base = object
orca.plugin = lambda cls: cls
orca.register_capability = registered.append
orca.request_permissions = lambda **_kwargs: None
orca.script = SimpleNamespace(ScriptPluginCapabilityBase=Lifecycle)
orca.pages = SimpleNamespace(PagesPluginCapabilityBase=Pages)
orca.slicing = SimpleNamespace(SlicingPipelineCapabilityBase=Lifecycle,
                               Step=SimpleNamespace(psGCodePostProcess="post"))
orca.ExecutionResult = SimpleNamespace(success=lambda m: m, skipped=lambda m: m)
orca.host = SimpleNamespace(plugin=SimpleNamespace(storage=lambda: plugin_root),
                            app_info=ui_thread_only, preset_bundle=lambda: None,
                            ui=SimpleNamespace())
sys.modules["orca"] = orca
sys.path.insert(0, plugin_root)
sys.addaudithook(hook)

phase = "import"
import filamenthub_plugin
phase = "register_capabilities"
filamenthub_plugin.FilamentHubPlugin().register_capabilities()
phase = "capability construction"
for capability in registered:
    instance = capability()
    instance.get_name()
phase = None
print(json.dumps({"registered": [c.__name__ for c in registered], "seen": seen}))
sys.stdout.flush()
os._exit(0)
'''


def test_loading_does_nothing_that_needs_a_permission():
    """Load runs before OrcaSlicer shows the declared-permission question.

    OrcaSlicer audits import, registration and capability construction too
    (upstream PR #18148), and denies there whatever needs a new grant. So the
    site, printers, threads and files outside the plugin's folder wait for
    on_load, which runs after the person has answered.
    """
    import json
    import subprocess

    plugin_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    environment.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _LOAD_AUDIT_SCRIPT, plugin_root],
        capture_output=True, text=True, timeout=120, env=environment,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    assert "FilamentHubPage" in result["registered"]
    assert result["seen"] == []


def _orca_layout(tmp_path, *install):
    data = tmp_path / "OrcaSlicer"
    plugin_dir = data.joinpath("orca_plugins", *install)
    plugin_dir.mkdir(parents=True)
    return data, str(plugin_dir)


def test_printers_allowed_before_are_declared_in_the_next_load_question(
    plugin_module, monkeypatch, tmp_path,
):
    # OrcaSlicer forgets every grant on install and update. Without this each
    # printer asked again on its own, in the middle of work, after every update.
    plugin = plugin_module
    data, plugin_dir = _orca_layout(tmp_path, "_subscribed", "user-1", "34c1321c")
    monkeypatch.setattr(plugin, "PLUGIN_DIR", plugin_dir)
    monkeypatch.setattr(plugin, "_PRINTER_ORIGIN_MEMORY", None)
    monkeypatch.setattr(plugin, "_PRINTER_ADDRESS_ASKED", {})
    monkeypatch.setattr(plugin._PRINTER_ADDRESS_QUESTION, "open", lambda _origin: None)

    plugin.ask_for_printer_address("192.168.1.50:7125/prefix")
    plugin.ask_for_printer_address("https://voron.local:7130")
    plugin.ask_for_printer_address("192.168.1.50")
    saved = data / ".filamenthub" / "printer-origins" / "account-user-1.json"
    assert set(json.loads(saved.read_text("utf-8"))["origins"]) == {
        "http://192.168.1.50", "https://voron.local",
    }

    # The next load (a fresh process) reads the file before storage() exists.
    monkeypatch.setattr(plugin, "_PRINTER_ORIGIN_MEMORY", None)
    calls = []
    monkeypatch.setattr(plugin, "DEV_CONTOUR", False)
    monkeypatch.setattr(
        plugin.orca, "request_permissions",
        lambda **kwargs: calls.append(kwargs), raising=False,
    )
    assert plugin.declare_host_permissions() is True
    assert "process" not in calls[0]
    assert set(calls[0]["network"]) == {
        *plugin.PROD_SITE_URLS.values(), "http://192.168.1.50", "https://voron.local",
    }
    assert calls[0]["network_socket"] == plugin.lan_search_socket_targets()

    # Another Orca account on this computer does not inherit them.
    _data, other = _orca_layout(tmp_path, "_subscribed", "user-2", "34c1321c")
    monkeypatch.setattr(plugin, "PLUGIN_DIR", other)
    monkeypatch.setattr(plugin, "_PRINTER_ORIGIN_MEMORY", None)
    assert plugin.remembered_printer_origins() == []


def test_printer_memory_keeps_only_recent_well_formed_addresses(
    plugin_module, monkeypatch, tmp_path,
):
    plugin = plugin_module
    data, plugin_dir = _orca_layout(tmp_path, "filamenthub")
    monkeypatch.setattr(plugin, "PLUGIN_DIR", plugin_dir)
    monkeypatch.setattr(plugin, "_PRINTER_ORIGIN_MEMORY", None)
    today = datetime.date.today()
    origins = {
        "http://10.0.0.%d" % index: (today - datetime.timedelta(days=index)).isoformat()
        for index in range(1, 21)
    }
    origins["http://10.0.0.99/path"] = today.isoformat()
    origins["http://10.0.0.98"] = "2001-01-01"
    path = data / ".filamenthub" / "printer-origins" / "local.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "origins": origins}), "utf-8")

    remembered = plugin.remembered_printer_origins()
    assert remembered == ["http://10.0.0.%d" % index for index in range(1, 17)]

    monkeypatch.setattr(plugin, "PLUGIN_DIR", str(tmp_path / "elsewhere" / "plugin"))
    monkeypatch.setattr(plugin, "_PRINTER_ORIGIN_MEMORY", None)
    assert plugin.printer_origin_memory_path() == ""
    assert plugin.remembered_printer_origins() == []


def test_the_folder_orca_slices_into_is_declared_in_the_load_question(
    plugin_module, monkeypatch, tmp_path,
):
    # OrcaSlicer writes every slice to a new file below <temp>/orcaslicer_model,
    # outside its data folder. Undeclared, each copy kept for a printer that
    # counts no filament was its own question, again after every launch.
    plugin = plugin_module
    _data, plugin_dir = _orca_layout(tmp_path, "_subscribed", "user-1", "34c1321c")
    monkeypatch.setattr(plugin, "PLUGIN_DIR", plugin_dir)
    temp = tmp_path / "Temp"
    temp.mkdir()
    monkeypatch.setattr(plugin.tempfile, "_candidate_tempdir_list", lambda: [str(tmp_path / "gone"), str(temp)])
    monkeypatch.setattr(plugin, "DEV_CONTOUR", False)
    calls = []
    monkeypatch.setattr(
        plugin.orca, "request_permissions", lambda **kwargs: calls.append(kwargs), raising=False,
    )

    expected = os.path.join(str(temp), "orcaslicer_model")
    if sys.platform != "win32":
        expected = os.path.join(str(temp), "orcaslicer_%d" % os.getuid(), "orcaslicer_model")
    assert plugin.declare_host_permissions() is True
    assert calls[-1]["fs_read"] == [os.path.join(expected, "*")]

    # Orca turned out to use another temporary folder: the next load names it first.
    other = tmp_path / "Elsewhere" / "orcaslicer_model"
    sliced = other / "Fri_Dec_18" / "10_00_00#4242#1" / "Metadata" / ".4242.0.gcode"
    sliced.parent.mkdir(parents=True)
    sliced.write_text("G1 X1\n", encoding="utf-8")
    plugin.remember_orca_slice_folder(str(sliced))
    plugin.remember_orca_slice_folder(str(tmp_path / "Desktop" / "part.gcode"))
    assert plugin.declare_host_permissions() is True
    assert calls[-1]["fs_read"] == [
        os.path.join(str(other), "*"), os.path.join(expected, "*"),
    ]


def test_new_estimate_binding_can_use_slices_before_an_orcaslicer_restart(
    plugin_module, monkeypatch, tmp_path,
):
    from types import SimpleNamespace

    plugin = plugin_module
    _data, plugin_dir = _orca_layout(tmp_path, "filamenthub")
    monkeypatch.setattr(plugin, "PLUGIN_DIR", plugin_dir)
    monkeypatch.setattr(plugin, "_LOGGED_STATES", {})
    monkeypatch.setattr(plugin, "slicer_estimate_wanted", lambda: True)

    copied = []
    monkeypatch.setattr(plugin, "_remember_slice_path", lambda *args: copied.append(args))
    folder = tmp_path / "orcaslicer_model"
    folder.mkdir()
    for name in ("first", "second"):
        gcode = folder / (name + ".gcode")
        gcode.write_text("G1 X1\n", encoding="utf-8")
        plugin.keep_exported_slice(SimpleNamespace(msg=str(gcode), name=name))

    assert copied == [
        (str(folder / "first.gcode"), "first.gcode"),
        (str(folder / "second.gcode"), "second.gcode"),
    ]
    assert plugin._remembered_orca_slice_folder() == str(folder)
