"""Count the OrcaSlicer permission questions the plugin would raise.

A pytest plugin. Run the suite with it to list every question OrcaSlicer 2.5.4
would put on screen while the tests drive the plugin::

    python -m pytest tests -p tests.orca_permission_audit \
        --orca-permission-report=F:/Temp/orca-questions.txt

It replays OrcaSlicer's audit rules (src/slic3r/plugin/PluginAuditManager.cpp
at v2.5.4): the event table, how a target is taken from each event, the
network rules (a bare ``scheme://host`` covers the whole host and raw sockets
to it; a URL with a path, port or query is remembered only as that exact URL),
nested events of a granted ``urllib.Request`` or ``http.client.connect``, and
the exact-match program list. Grants start from what the plugin declares in
``register_capabilities``; every question is assumed answered "Yes" and is
remembered from then on, as OrcaSlicer does. Files are left out: the plugin
works inside OrcaSlicer's data folder, which needs no question, while the tests
use temporary folders.

The report groups questions by the plugin line that caused them and by kind.
A kind that repeats per link or per request is a bug: one printer, one link
opener and the site are the only questions a person should ever see.
"""

from __future__ import annotations

import os
import sys
import threading
import urllib.parse
from collections import defaultdict

_EVENTS = {
    "urllib.Request": ("http", 0),
    "http.client.connect": ("http", 1),
    "socket.bind": ("socket", 1),
    "socket.connect": ("socket", 1),
    "socket.getaddrinfo": ("socket", 0),
    "socket.gethostbyaddr": ("socket", 0),
    "socket.gethostbyname": ("socket", 0),
    "socket.getnameinfo": ("socket", 0),
    "socket.sendto": ("socket", 1),
    "socket.sendmsg": ("socket", 1),
    "os.system": ("process", 0),
    "subprocess.Popen": ("process", 1),
    "os.startfile": ("process", 0),
    "os.startfile/2": ("process", 0),
    "_winapi.CreateProcess": ("process", 1),
}
_ROOTS = {"urllib.Request", "http.client.connect", "subprocess.Popen"}
_PLUGIN_FILES = None


def pytest_addoption(parser):
    parser.addoption("--orca-permission-report", default="", help="write the question list here")


def _host_of_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "", False
    host = (parts.hostname or "").lower()
    bare = parts.scheme in {"http", "https"} and bool(host) and not (
        parts.port or parts.path not in {"", "/"} or parts.query or parts.fragment
    ) and not parts.path
    return ("%s://%s" % (parts.scheme, host) if host else ""), bare


def _host_of_address(target):
    value = target
    if isinstance(value, tuple):
        value = value[0] if value else ""
    value = str(value or "").strip().strip("[]").lower()
    return value


class _Orca:
    def __init__(self):
        self.lock = threading.Lock()
        self.http_hosts = set()  # canonical scheme://host grants
        self.socket_hosts = set()
        self.exact_urls = set()
        self.programs = set()
        self.questions = []  # (kind, key, where, test)
        self.test = ""
        self.local = threading.local()

    def declare(self, network=(), network_socket=(), process=(), **_ignored):
        for url in network:
            origin, _bare = _host_of_url(url)
            if origin:
                self.http_hosts.add(origin)
                self.socket_hosts.add(origin.split("://", 1)[1])
        for target in network_socket:
            host = target
            if target.startswith("("):
                host = target.split("'")[1] if "'" in target else target
            self.socket_hosts.add(host.lower())
        self.programs.update(process)

    def _where(self):
        frame = sys._getframe(2)
        while frame is not None:
            if os.path.abspath(frame.f_code.co_filename) in _PLUGIN_FILES:
                return "%s:%d %s" % (
                    os.path.basename(frame.f_code.co_filename), frame.f_lineno, frame.f_code.co_name,
                )
            frame = frame.f_back
        return ""

    def _ask(self, kind, key, where):
        self.questions.append((kind, key, where, self.test))

    def event(self, name, args):
        rule = _EVENTS.get(name)
        if rule is None:
            return
        where = self._where()
        if not where:
            return  # not the plugin's own call
        depth = getattr(self.local, "root_depth", 0)
        if name != "urllib.Request" and depth:
            return
        category, index = rule
        target = args[index] if len(args) > index else None
        if name == "subprocess.Popen" and target is None:
            target = args[0] if args else None
        if target is None:
            return
        with self.lock:
            if category == "http":
                if name == "urllib.Request":
                    origin, bare = _host_of_url(str(target))
                    if origin in self.http_hosts or str(target) in self.exact_urls:
                        pass
                    elif bare:
                        self._ask("printer or site address", origin, where)
                        self.http_hosts.add(origin)
                        self.socket_hosts.add(origin.split("://", 1)[1])
                    else:
                        self._ask("exact URL (asked again for every new URL)", str(target), where)
                        self.exact_urls.add(str(target))
                else:
                    host = _host_of_address(target)
                    if host and host not in self.socket_hosts:
                        self._ask("connection to a host", host, where)
                        self.socket_hosts.add(host)
            elif category == "socket":
                host = _host_of_address(target)
                if host and host not in self.socket_hosts:
                    self._ask("connection to a host", host, where)
                    self.socket_hosts.add(host)
            else:
                program = str(target if not isinstance(target, (list, tuple)) else target[0])
                if program not in self.programs:
                    self._ask("program (asked again for every new value)", program, where)
                    self.programs.add(program)
        if name in _ROOTS:
            # Approximation of Orca's root frame: the operation covers what it
            # raises until the plugin frame that started it returns.
            self.local.root_depth = depth + 1
            frame = sys._getframe(1)
            previous = sys.getprofile()

            def leave(event_frame, event, _arg, _start=frame, _previous=previous):
                if event == "return" and event_frame is _start:
                    self.local.root_depth = max(0, getattr(self.local, "root_depth", 1) - 1)
                    sys.setprofile(_previous)
                elif _previous is not None:
                    _previous(event_frame, event, _arg)

            sys.setprofile(leave)


_ORCA = None


def pytest_configure(config):
    global _ORCA, _PLUGIN_FILES
    if not config.getoption("--orca-permission-report"):
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _PLUGIN_FILES = {
        os.path.join(root, name) for name in os.listdir(root)
        if name.startswith("filamenthub_") and name.endswith(".py")
    }
    _ORCA = _Orca()
    sys.addaudithook(lambda name, args: _ORCA.event(name, args))


def pytest_sessionstart(session):  # noqa: ARG001
    if _ORCA is None:
        return
    # What the released plugin declares at load, on Windows.
    from types import ModuleType, SimpleNamespace

    from tests.filamenthub_plugin_test_support import PLUGIN_PATH, _load_module, make_strict_host

    captured = {}
    fake_orca = ModuleType("orca")
    fake_orca.base = object
    fake_orca.plugin = lambda cls: cls
    fake_orca.register_capability = lambda _capability: None
    fake_orca.script = SimpleNamespace(ScriptPluginCapabilityBase=object)
    fake_orca.host = make_strict_host()
    fake_orca.ExecutionResult = SimpleNamespace(success=lambda message: message)
    fake_orca.request_permissions = lambda **kwargs: captured.update(kwargs)
    previous = sys.modules.get("orca")
    sys.modules["orca"] = fake_orca
    try:
        module = _load_module(PLUGIN_PATH, "filamenthub_plugin_permission_audit")
        module._LINK_OPENER = r"C:\Windows\explorer.exe"
        module.declare_host_permissions()
    finally:
        if previous is None:
            sys.modules.pop("orca", None)
        else:
            sys.modules["orca"] = previous
    _ORCA.declare(**captured)
    _ORCA.declared = captured


def pytest_runtest_setup(item):
    if _ORCA is not None:
        _ORCA.test = item.nodeid


def pytest_unconfigure(config):
    path = config.getoption("--orca-permission-report")
    if not path or _ORCA is None:
        return
    by_kind = defaultdict(lambda: defaultdict(list))
    for kind, key, where, test in _ORCA.questions:
        by_kind[kind][where].append((key, test))
    lines = ["Declared at load: %r" % (getattr(_ORCA, "declared", {}),), ""]
    for kind in sorted(by_kind):
        places = by_kind[kind]
        lines.append("== %s: %d questions from %d places" % (
            kind, sum(len(v) for v in places.values()), len(places)))
        for where, items in sorted(places.items(), key=lambda pair: -len(pair[1])):
            lines.append("  %4d  %s" % (len(items), where))
            for key, test in items[:3]:
                lines.append("          e.g. %s   [%s]" % (key[:110], test))
        lines.append("")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
