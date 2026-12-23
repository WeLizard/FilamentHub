# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# id = "filamenthub"
# name = "FilamentHub"
# description = "Browse and sync community-rated filament profiles from FilamentHub, with spool inventory and print-cost tools."
# author = "FilamentHub"
# version = "0.3.7"
#
# # Informational metadata; runtime grants are declared with
# # orca.request_permissions() during capability registration.
# network = ["filamenthub.ru", "filamenthub.club"]
# ///
"""FilamentHub plugin for OrcaSlicer's Python plugin system.

Current Pages hosts receive a small bootstrap from ``get_ui`` and navigate the
top-level plugin WebView to the React spool workspace. The embedded page renders the
compact plugin toolbar and talks to Python through OrcaSlicer's official injected
``window.orca`` bridge. Every command carries a random per-tab binding and the
plugin never starts a local HTTP server. LAN addresses and credentials are
collected in a separate host-owned window with its own binding, so they never
enter the remote document. Older hosts use the same direct page in a managed
plugin window. Python syncs the authenticated exports into the user preset
folder and reports the result back to the page. A separate explicit
Recovery Center can restore selected managed machine and process profile copies;
they are never pulled automatically and never overwrite unmanaged or differently
scoped Orca profiles.

The React embed renders an Orca-themed toolbar (host --orca-* CSS variables,
same role as the native Catalog/Profile/Wiki buttons of the C++ fork panel) and
switches its own routes without an iframe. The catalog reports the signed-in
user (auth-state) for the toolbar label, and hands tokens over (auth-token) so
Python persists the scoped plugin capability in .auth.json next to the plugin.

External-browser OAuth: Google/Yandex refuse their consent pages inside an
embedded WebView, so the plugin creates a short-lived server handoff, opens its
HTTPS URL in the user's real browser and polls the matching one-shot HTTPS
endpoint. No local listener or browser callback to localhost is involved.

  React catalog
      --window.orca.postMessage({source:'filamenthub-plugin', bridgeSession,...})-->
          Python on_message
          --GET /presets/{id}/export/orcaslicer.json (Bearer token from the page)-->
              write {data_dir}/user/<active>/_local/filamenthub/filament/<name>.json
                  --> sync-result message shown by the page

Runtime surface used (confirmed against the current upstream plugin API):
  * orca.pages.PagesPluginCapabilityBase                    — native page
  * orca.script.ScriptPluginCapabilityBase.execute()        — old-host fallback,
                                                              and the Speed Dial
                                                              "FilamentHub Sync" action
  * on_lifecycle_event + orca.LifecycleEvent.PresetSaved   — sync after a preset save
  * orca.LifecycleEvent.PrintJobStarted / PrintJobFinished /
    UploadFinished / PrintStateChanged / DeviceOnline       — note a sent print, hurry
                                                              the usage watchers
  * capability on_load/on_cancelled/on_unload hooks         — runtime lifecycle
  * orca.host.ui.create_window(...)                         — fallback UI/local dialogs
  * orca.host.plugin.storage()                              — private state
  * orca.host.app_info()["language"|"version"|"build"]      — Orca UI locale and version
                                                              (UI thread only)
  * orca.host.ui.push_notification / NotificationLevel      — native sync notices
  * orca.host.preset.bundles.list_ids / reload_local        — live local-bundle reload
  * the injected window.orca bridge (PluginWebDialog.cpp:ORCA_BRIDGE_JS)

Login/token: the user signs in inside the embedded page on our own site.
The page mints a short-lived, plugin-scoped capability for preset read/write
and reading an explicitly selected owned printer bundle;
the account access/refresh credentials never cross the plugin bridge. The
capability may be cached locally until expiry so a reopened window can resume.
"""

import codecs
import csv
import gzip
import io
import math
import posixpath
import zipfile
from xml.etree import ElementTree
import datetime
import hashlib
import hmac
import inspect
import ipaddress
import json
import os
import queue
import random
import re
import secrets
import select
import shutil
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import orca


class PluginLifecycleStopped(RuntimeError):
    """Abort a side effect from a worker generation retired by unload/reload."""


class ReusableDaemonWorker:
    """Run background jobs serially on one short-lived, reusable daemon thread.

    Orca's UI callback must stay responsive, but creating a fresh Python thread
    for every sync/import/result check produces unnecessary runtime events. The
    worker remains alive while the plugin is active and retires after an idle
    period, so reload/exit never waits for it.
    """

    def __init__(self, name, idle_timeout=60.0):
        self._name = name
        self._idle_timeout = idle_timeout
        self._jobs = queue.Queue()
        self._lock = threading.RLock()
        self._thread = None
        self._generation = 0
        self._stopping = False
        self._local = threading.local()
        self.denial_count = 0
        self._prime_refused = False

    def activate(self):
        """Accept work for a new plugin lifecycle generation."""
        with self._lock:
            if self._stopping:
                self._generation += 1
                self._stopping = False
                self._prime_refused = False

    def current_job_is_active(self):
        """Whether the calling worker job still belongs to the loaded plugin."""
        generation = getattr(self._local, "generation", None)
        if generation is None:
            return True
        with self._lock:
            return not self._stopping and generation == self._generation

    def current_job_generation(self):
        return getattr(self._local, "generation", None)

    def authorize_external_operation(self):
        """Linearize one actual I/O start against lifecycle stop()."""
        generation = self.current_job_generation()
        if generation is None:
            return None
        with self._lock:
            if self._stopping or generation != self._generation:
                raise PluginLifecycleStopped(
                    "plugin lifecycle generation has stopped"
                )
            return generation

    def run_if_current(self, function, *args, **kwargs):
        """Authorize one host transition, then call it without holding the lock."""
        self.authorize_external_operation()
        return function(*args, **kwargs)

    def run_in_generation(self, generation, function, *args, **kwargs):
        """Propagate a parent job generation into a bounded helper thread."""
        if generation is None:
            return function(*args, **kwargs)
        marker = object()
        previous = getattr(self._local, "generation", marker)
        self._local.generation = generation
        try:
            return function(*args, **kwargs)
        finally:
            if previous is marker:
                try:
                    del self._local.generation
                except AttributeError:
                    pass
            else:
                self._local.generation = previous

    def current_job_has_side_effect_permit(self):
        generation = getattr(self._local, "generation", None)
        return (
            generation is not None
            and getattr(self._local, "side_effect_generation", None) == generation
            and getattr(self._local, "side_effect_depth", 0) > 0
        )

    def begin_side_effect_transaction(self):
        """Grant a running generation a narrow, nestable mutation transaction."""
        generation = getattr(self._local, "generation", None)
        if generation is None:
            return None
        if self.current_job_has_side_effect_permit():
            self._local.side_effect_depth += 1
            return generation
        with self._lock:
            if self._stopping or generation != self._generation:
                raise PluginLifecycleStopped(
                    "plugin lifecycle generation has stopped"
                )
            self._local.side_effect_generation = generation
            self._local.side_effect_depth = 1
        return generation

    def end_side_effect_transaction(self, generation):
        if generation is None:
            return
        if getattr(self._local, "side_effect_generation", None) != generation:
            return
        depth = getattr(self._local, "side_effect_depth", 0) - 1
        if depth > 0:
            self._local.side_effect_depth = depth
            return
        for name in ("side_effect_generation", "side_effect_depth"):
            try:
                delattr(self._local, name)
            except AttributeError:
                pass

    def submit(self, function, *args, **kwargs):
        with self._lock:
            if self._stopping:
                return False
            generation = self._generation
            # The thread starts before the job is queued: when the host refuses
            # the thread, nothing is left behind to run at some later moment.
            if not self._ensure_thread_locked():
                self.denial_count += 1
                return False
            self._jobs.put((generation, function, args, kwargs))
        return True

    def _ensure_thread_locked(self):
        if self._thread is not None and self._thread.is_alive():
            return True
        thread = threading.Thread(target=self._run, name=self._name, daemon=True)
        if not start_audited_thread(thread, "background worker"):
            self._thread = None
            return False
        self._thread = thread
        return True

    def prime(self, explicit=False):
        """Create the worker thread now from the UI thread.

        Orca asks the user before a plugin creates its first thread. Asked on
        the UI thread the question is a modal in context; asked anywhere else
        it is denied and shown later. After a refusal only an explicit call
        (the person opening the tab) tries again.
        """
        if threading.current_thread() is not threading.main_thread():
            return False
        with self._lock:
            if self._stopping:
                return False
            if self._thread is not None and self._thread.is_alive():
                return True
            if self._prime_refused and not explicit:
                return False
            if self._ensure_thread_locked():
                return True
            self._prime_refused = True
            return False

    def stop(self, wait_timeout=0.25):
        """Reject new work and discard jobs that have not started yet."""
        with self._lock:
            if not self._stopping:
                self._stopping = True
                self._generation += 1
            thread = self._thread
            while True:
                try:
                    self._jobs.get_nowait()
                except queue.Empty:
                    break
                else:
                    self._jobs.task_done()
            self._jobs.put(None)
        if (
            thread is not None
            and thread is not threading.current_thread()
            and wait_timeout > 0
        ):
            thread.join(wait_timeout)

    def shutdown(self, wait_timeout=0.25):
        """Backward-compatible alias for existing internal callers."""
        self.stop(wait_timeout=wait_timeout)

    def _run(self):
        current = threading.current_thread()
        while True:
            try:
                job = self._jobs.get(timeout=self._idle_timeout)
            except queue.Empty:
                with self._lock:
                    if self._jobs.empty():
                        if self._thread is current:
                            self._thread = None
                        return
                continue
            if job is None:
                self._jobs.task_done()
                with self._lock:
                    if self._stopping:
                        if self._thread is current:
                            self._thread = None
                        return
                continue
            generation, function, args, kwargs = job
            with self._lock:
                should_run = not self._stopping and generation == self._generation
            if not should_run:
                self._jobs.task_done()
                continue
            try:
                self._local.generation = generation
                function(*args, **kwargs)
            except PluginLifecycleStopped:
                pass
            except Exception as exc:
                logger = globals().get("fh_log")
                if logger is not None:
                    logger("background job failed: %s" % exc)
            finally:
                for name in (
                    "generation",
                    "side_effect_generation",
                    "side_effect_depth",
                ):
                    try:
                        delattr(self._local, name)
                    except AttributeError:
                        pass
                self._jobs.task_done()


# Hosts with audited thread creation (OrcaSlicer 2.5.0-alpha, PluginAuditManager)
# ask the user before the plugin's first thread and refuse it with
# PermissionError until the answer is "Yes". The lifecycle-event API ships in
# the same release, so its presence marks such a host.
_THREAD_PERMISSION_ASKED = hasattr(orca, "LifecycleEvent")
_THREAD_GRANT_SEEN = False
# True from a refused thread until a later one starts. Automatic work skips
# quietly meanwhile, so a "No" is never answered by another modal; only an
# explicit user action tries again.
_THREADS_REFUSED = False
_THREAD_DENIAL_LOGGED = set()
# Background features that waited for the thread permission to exist.
_DEFERRED_BACKGROUND = set()


def note_thread_denied(label, exc):
    global _THREADS_REFUSED
    _THREADS_REFUSED = True
    if label in _THREAD_DENIAL_LOGGED:
        return
    _THREAD_DENIAL_LOGGED.add(label)
    logger = globals().get("fh_log")
    if logger is not None:
        logger(
            "host did not allow the %s thread: %s: %s"
            % (label, type(exc).__name__, str(exc)[:160])
        )


def start_audited_thread(thread, label):
    """Start a plugin thread; False when the host refuses it."""
    global _THREAD_GRANT_SEEN, _THREADS_REFUSED
    try:
        thread.start()
    except Exception as exc:
        note_thread_denied(label, exc)
        return False
    _THREAD_GRANT_SEEN = True
    _THREADS_REFUSED = False
    _THREAD_DENIAL_LOGGED.discard(label)
    return True


def background_threads_permitted():
    """Whether work that needs its own thread may start without a prompt.

    On an auditing host this becomes true only after a thread was started, so
    plugin load or a slicing worker never triggers the permission question.
    """
    if _THREADS_REFUSED:
        return False
    return not _THREAD_PERMISSION_ASKED or _THREAD_GRANT_SEEN


def worker_denial_count():
    return getattr(globals().get("BACKGROUND_WORKER"), "denial_count", 0)


BACKGROUND_WORKER = ReusableDaemonWorker("filamenthub-worker")
_BOUND_LIFECYCLE = threading.local()


@contextmanager
def bind_lifecycle_generation(authority, generation):
    """Bind a non-worker runtime generation to its own thread's I/O."""
    marker = object()
    previous = getattr(_BOUND_LIFECYCLE, "binding", marker)
    _BOUND_LIFECYCLE.binding = (authority, generation)
    try:
        yield
    finally:
        if previous is marker:
            try:
                del _BOUND_LIFECYCLE.binding
            except AttributeError:
                pass
        else:
            _BOUND_LIFECYCLE.binding = previous


def authorize_bound_lifecycle_operation():
    binding = getattr(_BOUND_LIFECYCLE, "binding", None)
    if binding is None:
        return
    authority, generation = binding
    authority.authorize_external_operation(generation)


def ensure_worker_generation_active():
    """Fail closed when an old worker generation reaches an I/O boundary.

    UI callbacks, the independent Bambu observer and other non-worker callers
    have no worker generation and remain unaffected. A job that outlived
    unload/reload raises before it can start another network, printer or
    persistent-state operation.
    """
    worker = globals().get("BACKGROUND_WORKER")
    is_active = getattr(worker, "current_job_is_active", None)
    if callable(is_active) and not is_active():
        raise PluginLifecycleStopped("plugin lifecycle generation has stopped")


@contextmanager
def external_operation():
    """Authorize exactly one I/O operation under the worker lifecycle lock."""
    worker = globals().get("BACKGROUND_WORKER")
    authorize = getattr(worker, "authorize_external_operation", None)
    if callable(authorize):
        authorize()
    else:
        ensure_worker_generation_active()
    authorize_bound_lifecycle_operation()
    yield


def ensure_side_effect_allowed():
    """Allow a local mutation only for an active or already-permitted job."""
    worker = globals().get("BACKGROUND_WORKER")
    has_permit = getattr(worker, "current_job_has_side_effect_permit", None)
    if not (callable(has_permit) and has_permit()):
        ensure_worker_generation_active()
    authorize_bound_lifecycle_operation()


@contextmanager
def side_effect_transaction():
    """Keep one already-authorized local mutation atomic across unload."""
    worker = globals().get("BACKGROUND_WORKER")
    generation = None
    begin = getattr(worker, "begin_side_effect_transaction", None)
    end = getattr(worker, "end_side_effect_transaction", None)
    if callable(begin):
        generation = begin()
    else:
        ensure_side_effect_allowed()
    try:
        authorize_bound_lifecycle_operation()
        yield
    finally:
        if callable(end):
            end(generation)


def post_window(window, payload):
    """Best-effort host push, safe against a window closing during a worker job."""
    worker = globals().get("BACKGROUND_WORKER")

    def push():
        post = getattr(window, "post", None)
        if window is None or not window.is_open() or not callable(post):
            return False
        post(payload)
        return True

    try:
        run_if_current = getattr(worker, "run_if_current", None)
        if callable(run_if_current):
            return run_if_current(push)
        ensure_worker_generation_active()
        return push()
    except PluginLifecycleStopped:
        return False
    except Exception:
        return False


# Resolved once: on_lifecycle_event runs for every host event, many of them
# (object edits, transforms) very often, so the handler's first statement is a
# single comparison against this member. None on hosts without the enum.
_PRESET_SAVED_EVENT = getattr(
    getattr(orca, "LifecycleEvent", None), "PresetSaved", None
)
# The host says when it sends a print and when a printer in its device list
# changes state. Hosts without these members leave the sets empty, and the
# plugin goes on by its own timers.
# Upload and print over a print host, and sending to a printer's storage,
# name the file the printer will report; an upload only once it has arrived.
_PRINT_SENT_EVENTS = frozenset(
    event for event in (
        getattr(getattr(orca, "LifecycleEvent", None), name, None)
        for name in ("PrintJobStarted", "SendJobStarted", "UploadFinished")
    ) if event is not None
)
_UPLOAD_FINISHED_EVENT = getattr(
    getattr(orca, "LifecycleEvent", None), "UploadFinished", None
)
# OrcaSlicer 2.5 and later say when a G-code file is written, whichever process
# preset is in use; msg is the file's path.
_GCODE_EXPORTED_EVENT = getattr(
    getattr(orca, "LifecycleEvent", None), "GCodeExportFinished", None
)
_EVENT_CODE_OK = getattr(getattr(orca, "LifecycleEvtCode", None), "Ok", None)
_PRINTER_ACTIVITY_EVENTS = frozenset(
    event for event in (
        getattr(getattr(orca, "LifecycleEvent", None), name, None)
        for name in (
            "PrintJobStarted", "PrintJobFinished", "UploadFinished",
            "PrintStateChanged", "DeviceOnline", "SendJobStarted",
        )
    ) if event is not None
)
_NOTED_HOST_EVENTS = _PRINTER_ACTIVITY_EVENTS | frozenset(
    event for event in (_GCODE_EXPORTED_EVENT,) if event is not None
)

# Triggers whose result is reported through the host's native notification
# area instead of (or in addition to) the page.
NATIVE_NOTIFY_TRIGGERS = frozenset({"preset-saved", "speed-dial"})

# Collections a preset save may sync by itself. Machine profiles are excluded:
# their sync also talks to printers over the LAN.
PRESET_SAVED_SYNC_SCOPES = frozenset({"filament", "process"})
_PRESET_SAVED_LOCK = threading.Lock()
_PRESET_SAVED_SEQUENCE = {}


def _next_preset_saved_sequence(scope):
    with _PRESET_SAVED_LOCK:
        sequence = _PRESET_SAVED_SEQUENCE.get(scope, 0) + 1
        _PRESET_SAVED_SEQUENCE[scope] = sequence
        return sequence


def _preset_saved_sequence_is_latest(scope, sequence):
    with _PRESET_SAVED_LOCK:
        return _PRESET_SAVED_SEQUENCE.get(scope) == sequence


def native_sync_notice(trigger, status, new_warning, restart_required):
    """The (level name, text) a finished sync shows in the host, or None.

    A preset save speaks only about a failure, a warning not shown before or a
    needed restart; the Speed Dial action, which has no page to answer on,
    always reports.
    """
    if trigger == "speed-dial":
        pass
    elif trigger == "preset-saved":
        if not (status == "error" or new_warning or restart_required):
            return None
    else:
        return None
    text = ui_text(
        {
            "success": "syncCompleteTitle",
            "warning": "syncAttentionTitle",
            "error": "syncPartialTitle",
        }[status]
    )
    if restart_required:
        text += "\n" + ui_text("dropdownRestart")
    if status == "error":
        level = "ErrorNotificationLevel"
    elif status == "warning" or restart_required:
        level = "WarningNotificationLevel"
    else:
        level = "RegularNotificationLevel"
    return level, text


_BACKGROUND_DENIED_PUSHED = False


def push_background_denied_notice_once():
    """Warn once per session that a preset save could not start its sync."""
    global _BACKGROUND_DENIED_PUSHED
    if _BACKGROUND_DENIED_PUSHED:
        return False
    _BACKGROUND_DENIED_PUSHED = True
    return push_native_notification(
        "WarningNotificationLevel", ui_text("backgroundDenied")
    )


def _notification_accepts(push, name):
    """Whether the host push function declares ``name``; None when unknown."""
    try:
        parameters = inspect.signature(push).parameters
    except (TypeError, ValueError):
        return None
    if name in parameters:
        return True
    if any(item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()):
        return True
    return False


def push_native_notification(level_name, text, hyper_text=None, on_click=None):
    """Show a plater notification from a worker job. Never call this from the
    slicing pipeline: the host marshals the call onto the UI thread and waits.

    ``hyper_text`` and ``on_click`` are passed only to hosts that accept them;
    every other host shows the plain two-argument notification.
    """
    ui = getattr(getattr(orca, "host", None), "ui", None)
    push = getattr(ui, "push_notification", None)
    level = getattr(getattr(ui, "NotificationLevel", None), level_name, None)
    if not callable(push) or level is None or not text:
        return False
    extras = {}
    if hyper_text:
        extras["hyper_text"] = hyper_text
    if on_click is not None:
        extras["on_click"] = on_click

    def send():
        authorize_bound_lifecycle_operation()
        if not extras:
            push(level, text)
            return True
        supported = {
            name: value for name, value in extras.items()
            if _notification_accepts(push, name) is not False
        }
        if not supported:
            push(level, text)
            return True
        try:
            push(level, text, **supported)
        except TypeError:
            # A host whose signature cannot be read may still refuse the
            # extra arguments before showing anything.
            push(level, text)
        return True

    try:
        worker = globals().get("BACKGROUND_WORKER")
        run_if_current = getattr(worker, "run_if_current", None)
        if callable(run_if_current):
            return run_if_current(send)
        ensure_worker_generation_active()
        return send()
    except PluginLifecycleStopped:
        return False
    except Exception as exc:
        fh_log("native notification failed: %s" % failure_text(exc))
        return False


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
PLUGIN_VERSION = "0.3.7"
PLUGIN_CAPABILITIES = (
    "printer-bundle-install",
    "printer-bundle-result-v1",
    "printer-bundle-toggle-v1",
    "printer-recovery-v1",
    "bambu-lan-bridge",
    "printer-bridge-recovery",
    "prusalink-lan-bridge",
    "flashforge-lan-bridge",
    "flashforge-material-write",
    "creality-lan-bridge",
    "sdcp-lan-bridge",
    "elegoo_mqtt-lan-bridge",
    "anycubic-lan-bridge",
    "profile-sync",
    "profile-sync-scopes-v1",
    "bambu-material-write",
    "happy-hare-moonraker",
    "material-assignment-v1",
    "material-observation-refresh-v1",
    "printer-setup-v1",
    "printer-discovery-v1",
    "printer-typed-address-v1",
    "open-external",
    "open-external-url",
    "signed-out-preset-import-v1",
)
PROD_SITE_URL = "https://filamenthub.ru"
PROD_SITE_URLS = {"ru": PROD_SITE_URL, "club": "https://filamenthub.club"}
# The production build replaces the next line with a constant (build_package.py),
# so the shipped plugin reads no environment variable.
SITE_URL_ENV_OVERRIDE = os.environ.get("FILAMENTHUB_SITE_URL", "")
SITE_URL = (SITE_URL_ENV_OVERRIDE or "http://localhost:3000").rstrip("/")
DEV_CONTOUR = SITE_URL not in PROD_SITE_URLS.values()
EMBED_URL = SITE_URL + "/embed"
API_BASE = SITE_URL + "/api/v1"
PLUGIN_SETTINGS_DEFAULTS = {
    "server": "ru",
    "auto_sync": True,
    "sync_success_notice": True,
    "developer_mode": True,
    "appearance": "filamenthub",
}
_PLUGIN_SETTINGS = dict(PLUGIN_SETTINGS_DEFAULTS)
HTTP_TIMEOUT = 20
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_TOKEN_LENGTH = 8192
MAX_FILENAME_LENGTH = 120
MAX_MACHINE_BUNDLE_PROFILES = 32
MAX_PROCESS_BUNDLE_PROFILES = 200
SYNC_REPORT_CHUNK_SIZE = 500
SYNC_REPORT_CHUNK_RETRIES = 3
SYNC_REPORT_RETRY_SECONDS = 0.25
BAMBU_REVOKE_ATTEMPTS = 3
BAMBU_REVOKE_STATE_MAX_BYTES = 32 * 1024
BAMBU_REVOKE_MAX_PENDING = 16
BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS = 60
BAMBU_REVOKE_BACKOFF_MAX_SECONDS = 6 * 60 * 60
# Certificate bundles of common systems. OrcaSlicer ships its own Python, whose
# OpenSSL looks for trusted certificates under its build prefix; on a user's Mac
# that folder does not exist and Python cannot read the Keychain, so every HTTPS
# request would fail verification. Windows loads its system store by itself.
_FALLBACK_CA_FILES = (
    "/etc/ssl/cert.pem",  # macOS, Alpine, Arch
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/opt/homebrew/etc/openssl@3/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
)


def create_tls_context(
    platform=None,
    verify_paths=None,
    candidates=_FALLBACK_CA_FILES,
    context_factory=ssl.create_default_context,
):
    """The default TLS context, and where its trusted certificates come from."""
    context = context_factory()
    platform = platform or sys.platform
    if platform == "win32":
        return context, "system"
    paths = verify_paths or ssl.get_default_verify_paths()
    if paths.cafile or paths.capath:
        return context, "system"
    for candidate in candidates:
        if not os.path.isfile(candidate):
            continue
        try:
            context.load_verify_locations(cafile=candidate)
        except (OSError, ssl.SSLError):
            continue
        return context, candidate
    try:
        import certifi

        context.load_verify_locations(cafile=certifi.where())
        return context, "certifi"
    except Exception:
        return context, "none"


_SSL_CTX, _SSL_CA_SOURCE = create_tls_context()


def normalize_plugin_settings(raw):
    settings = dict(PLUGIN_SETTINGS_DEFAULTS)
    if not isinstance(raw, dict):
        return settings
    if raw.get("server") in PROD_SITE_URLS:
        settings["server"] = raw["server"]
    for key in ("auto_sync", "sync_success_notice", "developer_mode"):
        if isinstance(raw.get(key), bool):
            settings[key] = raw[key]
    if raw.get("appearance") in ("filamenthub", "orca"):
        settings["appearance"] = raw["appearance"]
    return settings


def read_capability_settings(capability):
    """Read the settings Orca keeps for this capability; hosts without them get defaults."""
    get_config = getattr(capability, "get_config", None)
    if not callable(get_config):
        return dict(PLUGIN_SETTINGS_DEFAULTS)
    try:
        return normalize_plugin_settings(json.loads(get_config()))
    except Exception as exc:
        fh_log("plugin settings unreadable: %s" % exc)
        return dict(PLUGIN_SETTINGS_DEFAULTS)


def apply_plugin_settings(settings, apply_server=False):
    """Adopt new settings; the server switches only at load, before any page or request uses it."""
    global _PLUGIN_SETTINGS, SITE_URL, EMBED_URL, API_BASE
    _PLUGIN_SETTINGS = dict(settings)
    if apply_server and not DEV_CONTOUR and not SITE_URL_ENV_OVERRIDE:
        SITE_URL = PROD_SITE_URLS[settings["server"]]
        EMBED_URL = SITE_URL + "/embed"
        API_BASE = SITE_URL + "/api/v1"


def plugin_setting(key):
    return _PLUGIN_SETTINGS.get(key, PLUGIN_SETTINGS_DEFAULTS[key])


def account_origin():
    """Both production domains front one service, so account-scoped state keeps one origin."""
    return PROD_SITE_URL if SITE_URL in PROD_SITE_URLS.values() else SITE_URL


def read_host_app_info():
    """Return orca.host.app_info() as a dict, or {} when it cannot be read here.

    app_info() raises RuntimeError off the UI thread, so a worker-thread call
    yields {}.
    """
    app_info = getattr(getattr(orca, "host", None), "app_info", None)
    if not callable(app_info):
        return {}
    try:
        info = app_info()
    except Exception:
        return {}
    return info if isinstance(info, dict) else {}


def host_ui_language():
    """Return Orca's canonical UI locale, or "" when it cannot be read here."""
    return normalize_ui_language(read_host_app_info().get("language"))


ORCA_UI_LOCALES = (
    "ca", "cs", "de", "en", "es", "eu", "fr", "hu", "it", "ja", "ko",
    "lt", "nl", "pl", "pt_BR", "ru", "sv", "th", "tr", "uk", "vi",
    "zh_CN", "zh_TW",
)
_CANONICAL_UI_LOCALES = {locale.lower(): locale for locale in ORCA_UI_LOCALES}
_UI_LOCALE_ALIASES = {
    "zh": "zh_CN",
    "zh_hans": "zh_CN",
    "zh_hans_cn": "zh_CN",
    "zh_hant": "zh_TW",
    "zh_hant_tw": "zh_TW",
}
# The editable JSON files are authoritative and community translations stay
# reviewable. The wheel ships them as files next to this module and they load
# from _LOCALE_DIR; build_package.py fills this mapping only in the single-file
# dev build, which OrcaSlicer imports without any neighbouring files.
_EMBEDDED_UI_COPY = {}
_LOCALE_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "filamenthub_locales",
)


def normalize_ui_language(language):
    """Return Orca's canonical locale, preserving regional variants."""
    if not language:
        return ""
    token = str(language).strip().replace("-", "_")
    lowered = token.lower()
    alias = _UI_LOCALE_ALIASES.get(lowered)
    if alias:
        return alias
    exact = _CANONICAL_UI_LOCALES.get(lowered)
    if exact:
        return exact
    base = lowered.split("_", 1)[0]
    return _CANONICAL_UI_LOCALES.get(base, "en")


def load_ui_catalogs(directory=None):
    """Load bundled UTF-8 catalogs; invalid optional files cannot break startup."""
    root = directory or _LOCALE_DIR
    catalogs = {
        locale: dict(data)
        for locale, data in _EMBEDDED_UI_COPY.items()
        if locale in ORCA_UI_LOCALES and isinstance(data, dict)
    }
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        locale = name[:-5]
        if locale not in ORCA_UI_LOCALES:
            continue
        try:
            with open(os.path.join(root, name), "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in data.items()
        ):
            continue
        catalogs[locale] = data
    catalogs.setdefault("en", {})
    return catalogs


def resolved_ui_catalog(language):
    """Overlay exact and base catalogs on English for per-key fallback."""
    locale = normalize_ui_language(language) or "en"
    resolved = dict(UI_COPY.get("en", {}))
    base = locale.split("_", 1)[0]
    if base != "en":
        resolved.update(UI_COPY.get(base, {}))
    if locale not in {"en", base}:
        resolved.update(UI_COPY.get(locale, {}))
    return resolved


UI_COPY = load_ui_catalogs()

_CACHED_UI_LANGUAGE = ""
_CACHED_HOST_VERSION = ""
_CACHED_HOST_BUILD = ""


def refresh_ui_language():
    """Re-read the host language where that is possible and return the best known one.

    Call it from UI-thread entry points (page, settings, window messages). Only a
    non-empty read replaces the cache, so a call from a worker thread, where the
    host refuses to answer, keeps the last good value for worker messages. The
    same app_info() read refreshes the OrcaSlicer version shown in problem reports.
    """
    global _CACHED_UI_LANGUAGE, _CACHED_HOST_VERSION, _CACHED_HOST_BUILD
    info = read_host_app_info()
    language = normalize_ui_language(info.get("language"))
    if language:
        _CACHED_UI_LANGUAGE = language
    for key in ("version", "build"):
        value = info.get(key)
        value = value.strip()[:64] if isinstance(value, str) else ""
        if value:
            if key == "version":
                _CACHED_HOST_VERSION = value
            else:
                _CACHED_HOST_BUILD = value
    return _CACHED_UI_LANGUAGE


def ui_text(key, **values):
    language = _CACHED_UI_LANGUAGE or "en"
    template = resolved_ui_catalog(language).get(key, key)
    return template.format(**values)


def localized_embed_url(language=None):
    language = refresh_ui_language() if language is None else language
    parameters = {"fh_appearance": plugin_setting("appearance")}
    if not language:
        return EMBED_URL + "?" + urllib.parse.urlencode(parameters)
    locale = normalize_ui_language(language)
    if locale == "ru":
        site_language = "ru"
    elif locale in {"zh_CN", "zh_TW"}:
        site_language = "zh"
    else:
        site_language = "en"
    parameters["lng"] = site_language
    separator = "&" if "?" in EMBED_URL else "?"
    return EMBED_URL + separator + urllib.parse.urlencode(parameters)


# OrcaSlicer judges os.startfile(url) as starting a program named by the whole
# URL and saves that exact URL: every new link, and every sign-in (its address
# carries a fresh flow id), would bring its own question. Explorer named by its
# full path, with the link as its argument, is one program, declared once in
# the load question, whatever link it opens. The standard path is used, not
# the environment or the registry: a Windows installed elsewhere keeps the
# per-link question rather than trusting a redirectable location.
_WINDOWS_LINK_OPENER = r"C:\Windows\explorer.exe"


def _windows_link_opener():
    if sys.platform != "win32":
        return ""
    return _WINDOWS_LINK_OPENER if os.path.isfile(_WINDOWS_LINK_OPENER) else ""


_LINK_OPENER = _windows_link_opener()


def open_in_system_browser(url):
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return False
    import webbrowser

    try:
        if sys.platform == "win32":
            if _LINK_OPENER:
                # Quoted, so that Explorer reads a comma in the link as part of it.
                os.startfile(_LINK_OPENER, "open", '"%s"' % url.replace('"', "%22"))
            else:
                os.startfile(url)
            return True
        return bool(webbrowser.open(url))
    except PermissionError:
        # OrcaSlicer refused it; another launcher would only be another question.
        return False
    except Exception:
        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False


def open_site_path(path):
    """Open a site-relative path in the system browser.

    Only a site-relative path is accepted and the origin is added here, so
    neither the embedded page nor the server can turn this into "open any
    address".
    """
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        return False
    # The domain setting can change while the plugin stays loaded, so the origin
    # is resolved per call instead of using the origin frozen at load time.
    origin = SITE_URL
    if not DEV_CONTOUR and not SITE_URL_ENV_OVERRIDE:
        origin = PROD_SITE_URLS.get(plugin_setting("server"), SITE_URL)
    return open_in_system_browser(origin + path)


def _valid_external_browser_url(url):
    """Accept only absolute HTTP(S) URLs safe to pass to the system launcher."""
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return False
    if re.search(r"[\s\x00-\x1f\x7f-\x9f\\]", url):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        # The SPA serializes browser URLs with an ASCII host (including IDNs).
        if not (
            parsed.hostname
            and parsed.username is None
            and re.fullmatch(r"(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?", parsed.netloc)
        ):
            return False
        port = parsed.port  # Access also validates the numeric range.
        site = urllib.parse.urlsplit(SITE_URL)
        default_port = 443 if parsed.scheme == "https" else 80
        return (
            parsed.scheme,
            parsed.hostname,
            default_port if port is None else port,
        ) != (
            site.scheme,
            site.hostname,
            default_port if site.port is None else site.port,
        )
    except ValueError:
        return False


def _temporary_path(path, unique=False):
    """The sibling an atomic write goes through.

    The name stays the same for a target across writes and restarts: a host
    that asks before each new file name then asks once, not on every write.
    ``unique`` adds the process and thread for when another writer holds it.
    The name stays shorter than the target's, for long Windows paths.
    """
    basename = ".fh.tmp.%08x" % zlib.crc32(os.path.basename(path).encode("utf-8"))
    if unique:
        basename += ".%x.%x" % (os.getpid(), threading.get_ident())
    return os.path.join(os.path.dirname(path), basename)


_TEMPORARY_LOCKS = {}
_TEMPORARY_LOCKS_GUARD = threading.Lock()
# A stable sibling older than this was left by a crash, not by a live writer.
_STALE_TEMPORARY_SECONDS = 600


def _temporary_lock(path):
    key = os.path.normcase(os.path.abspath(path))
    with _TEMPORARY_LOCKS_GUARD:
        return _TEMPORARY_LOCKS.setdefault(key, threading.Lock())


def _open_temporary(path):
    """Create the temporary sibling for ``path``; returns (name, binary handle).

    Callers hold ``_temporary_lock(path)``, so a busy stable name means another
    process; that write goes through a unique name instead.
    """
    stable = _temporary_path(path)
    try:
        return stable, open(stable, "xb")
    except FileExistsError:
        pass
    try:
        if time.time() - os.path.getmtime(stable) >= _STALE_TEMPORARY_SECONDS:
            os.remove(stable)
            return stable, open(stable, "xb")
    except OSError:
        pass
    unique = _temporary_path(path, unique=True)
    return unique, open(unique, "wb")


def _replace_through_temporary(path, write, mode=None):
    """Write ``path`` whole or not at all; ``write`` fills a binary handle."""
    with _temporary_lock(path):
        temporary, fh = _open_temporary(path)
        try:
            with fh:
                write(fh)
                fh.flush()
                os.fsync(fh.fileno())
            if mode is not None:
                try:
                    os.chmod(temporary, mode)
                except OSError:
                    pass
            os.replace(temporary, path)
        except BaseException:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise


def _write_bytes_atomic_unchecked(path, payload, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _replace_through_temporary(path, lambda fh: fh.write(payload), mode=mode)


def write_bytes_atomic(path, payload, mode=None):
    with side_effect_transaction():
        _write_bytes_atomic_unchecked(path, payload, mode=mode)


def write_json_atomic(path, payload, mode=None):
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    write_bytes_atomic(path, encoded, mode=mode)


def ensure_directory(path, mode=0o777):
    with side_effect_transaction():
        os.makedirs(path, mode=mode, exist_ok=True)


def _read_response_limited(response):
    payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("FilamentHub response exceeds %d bytes" % MAX_RESPONSE_BYTES)
    return payload


# --------------------------------------------------------------------------- #
# Filesystem — resolve OrcaSlicer's data_dir from this file's location. Writes
# land under data_dir(), the one globally-allowed root during plugin execution
# (PluginAuditManager.cpp:install_hook).
# --------------------------------------------------------------------------- #
def resolve_data_dir():
    here = os.path.abspath(__file__).replace("\\", "/")
    parts = here.split("/")
    if "orca_plugins" in parts:
        return "/".join(parts[: parts.index("orca_plugins")])
    return os.path.dirname(os.path.dirname(here))


DATA_DIR = resolve_data_dir()


# Active user's preset folder under {data_dir}/user/<folder>/, derived from a
# user preset's file path via preset_bundle — the audit blocks OrcaSlicer.conf.
_user_preset_folder = None
# How the folder is known: "preset" when a saved user preset names it now,
# "host" when the host confirmed it by listing a bundle placed there.
_user_preset_folder_source = None
USER_FOLDER_CANDIDATE_LIMIT = 8
_USER_FOLDER_CHECK_PREFIX = "filamenthub-folder-check-"


def _preset_folder_from_file(preset_file):
    parts = os.path.normpath(preset_file or "").replace("\\", "/").split("/")
    if "user" in parts:
        idx = parts.index("user")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def refresh_user_preset_folder():
    """Resolve and cache the folder. UI thread only (reads preset_bundle)."""
    global _user_preset_folder, _user_preset_folder_source
    try:
        bundle = orca.host.preset_bundle()
        for collection in (bundle.filaments, bundle.printers, bundle.prints):
            for i in range(collection.size()):
                preset = collection.preset(i)
                if preset.is_user():
                    folder = _preset_folder_from_file(preset.file)
                    if folder:
                        _user_preset_folder = folder
                        _user_preset_folder_source = "preset"
                        return folder
    except Exception:
        pass
    if _user_preset_folder_source == "preset":
        # No saved preset names the folder any more (another account, or the
        # presets were deleted): what was read earlier is only a first guess.
        _user_preset_folder_source = None
    return _user_preset_folder


def resolve_user_preset_folder():
    """Use the folder observed from the live host, otherwise Orca's default.

    An old signed-in account directory may remain as the only non-default
    directory after Orca switches back to its ``default`` preset folder. Using
    that stale directory makes a successful sync write files into a bundle the
    running host never loads.
    """
    if _user_preset_folder:
        return _user_preset_folder
    return "default"


BUNDLE_ID = "filamenthub"
BUNDLE_NAME = "FilamentHub"


def _host_local_bundle_ids():
    """Local bundles of the host's active user folder, or None when it cannot say."""
    bundles = getattr(
        getattr(getattr(orca, "host", None), "preset", None), "bundles", None
    )
    list_ids = getattr(bundles, "list_ids", None)
    if not callable(list_ids):
        return None
    try:
        return set(list_ids())
    except Exception as exc:
        fh_log("local bundle listing failed: %s" % failure_text(exc))
        return None


def _user_folders():
    root = os.path.join(DATA_DIR, "user")
    try:
        return [
            name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name))
        ]
    except OSError:
        return []


def _user_folder_candidates():
    """Folders the host may be loading from: the current guess, then the most recently used."""
    root = os.path.join(DATA_DIR, "user")

    def modified(name):
        try:
            return os.path.getmtime(os.path.join(root, name))
        except OSError:
            return 0.0

    current = resolve_user_preset_folder()
    others = sorted(
        (name for name in _user_folders() if name != current), key=modified, reverse=True
    )
    return ([current] + others)[:USER_FOLDER_CANDIDATE_LIMIT]


def _remove_folder_check(metadata_path, created_directories=()):
    """Take a folder check away again, with the folders made only for it."""
    check_dir = os.path.dirname(metadata_path)
    with side_effect_transaction():
        for remove, path in (
            (os.remove, metadata_path),
            (os.rmdir, check_dir),
            *((os.rmdir, path) for path in created_directories),
        ):
            try:
                remove(path)
            except OSError:
                pass


def _host_loads_bundles_from(folder):
    """Whether ``folder`` is the host's active user folder.

    The host lists the local bundles of its active folder only, including ones
    added after it started. An empty bundle placed in ``folder`` for a moment
    is in that list exactly when the folder is the active one.
    """
    user_dir = os.path.join(DATA_DIR, "user", folder)
    local_dir = os.path.join(user_dir, "_local")
    check_id = _USER_FOLDER_CHECK_PREFIX + secrets.token_hex(4)
    metadata_path = os.path.join(local_dir, check_id, "bundle_metadata.json")
    created = [path for path in (local_dir, user_dir) if not os.path.isdir(path)]
    try:
        write_json_atomic(
            metadata_path,
            {
                "id": check_id,
                "name": BUNDLE_NAME,
                "version": "1.0.0",
                "description": "FilamentHub folder check",
                "author": "FilamentHub",
            },
        )
        listed = _host_local_bundle_ids()
        return listed is not None and check_id in listed
    except OSError:
        return False
    finally:
        _remove_folder_check(metadata_path, created)


def confirm_user_preset_folder():
    """Make sure the managed bundle goes where OrcaSlicer loads bundles from.

    A saved user preset names the active folder. A person with stock profiles
    only gives nothing to read it from, and once signed in to an account in
    OrcaSlicer the folder is no longer "default": presets written there are
    never loaded, however often the sync succeeds. The host is then asked
    which of the existing user folders is the active one.

    Call it before the bundle is written. From a worker thread the host call
    waits for the UI thread.
    """
    global _user_preset_folder, _user_preset_folder_source
    if _user_preset_folder_source == "preset":
        return _user_preset_folder

    def confirm():
        if _host_local_bundle_ids() is None:
            # A host that cannot list bundles: the guess is all there is.
            return None
        # A check left behind by a run that was cut short.
        for folder in _user_folders():
            local_dir = os.path.join(DATA_DIR, "user", folder, "_local")
            try:
                stale = [
                    name for name in os.listdir(local_dir)
                    if name.startswith(_USER_FOLDER_CHECK_PREFIX)
                ]
            except OSError:
                continue
            for name in stale:
                _remove_folder_check(os.path.join(local_dir, name, "bundle_metadata.json"))
        for folder in _user_folder_candidates():
            if _host_loads_bundles_from(folder):
                return folder
        return ""

    worker = globals().get("BACKGROUND_WORKER")
    run_if_current = getattr(worker, "run_if_current", None)
    try:
        if callable(run_if_current):
            found = run_if_current(confirm)
        else:
            ensure_worker_generation_active()
            found = confirm()
    except PluginLifecycleStopped:
        return resolve_user_preset_folder()
    if found:
        if found != resolve_user_preset_folder():
            # The folder's name is an account identifier and stays out of the log.
            fh_log("managed bundle folder corrected: the host loads from another user folder")
        _user_preset_folder = found
        _user_preset_folder_source = "host"
    elif found == "":
        fh_log("the host loads local bundles from none of the known user folders")
    return resolve_user_preset_folder()


def user_bundle_dir():
    # {data_dir}/user/<active-user>/_local/filamenthub/ — a registered "local
    # bundle". The slicer groups a preset in the dropdown by the bundle it belongs
    # to, and membership comes from this directory layout, not from any JSON field:
    # a bundle is a folder under _local/ that holds bundle_metadata.json plus a
    # filament/ subfolder (PresetBundle.cpp bundle loading). Presets written here
    # show under the "FilamentHub" group instead of "User presets".
    return os.path.join(DATA_DIR, "user", resolve_user_preset_folder(), "_local", BUNDLE_ID)


def profile_identity_registry_path():
    """Plugin-owned identity state, outside Orca's preset file collections."""
    return os.path.join(
        DATA_DIR,
        "user",
        resolve_user_preset_folder(),
        ".filamenthub",
        "profile_identity.json",
    )


def user_filament_dir():
    return os.path.join(user_bundle_dir(), "filament")


def user_machine_dir():
    return os.path.join(user_bundle_dir(), "machine")


def user_process_dir():
    return os.path.join(user_bundle_dir(), "process")


def ensure_bundle_metadata():
    # bundle_metadata.json registers _local/filamenthub/ as a bundle named
    # "FilamentHub"; without it the loader skips the folder entirely.
    bundle_dir = user_bundle_dir()
    meta_path = os.path.join(bundle_dir, "bundle_metadata.json")
    try:
        if not os.path.exists(meta_path):
            write_json_atomic(
                meta_path,
                {
                    "id": BUNDLE_ID,
                    "name": BUNDLE_NAME,
                    "version": "1.0.0",
                    "description": "FilamentHub community presets",
                    "author": "FilamentHub",
                },
            )
    except OSError:
        fh_log("managed local bundle metadata write failed")


def reload_managed_local_bundle_if_available():
    """Make the completed FilamentHub bundle live when the host supports it."""
    bundles = getattr(
        getattr(getattr(orca, "host", None), "preset", None), "bundles", None
    )
    reload_bundle = getattr(bundles, "reload_local", None)
    folder_source = (
        "host" if _user_preset_folder_source == "host"
        else "inferred" if _user_preset_folder else "default"
    )
    if not callable(reload_bundle):
        fh_log("managed local bundle reload API unavailable (folder_source=%s)" % folder_source)
        return False
    list_ids = getattr(bundles, "list_ids", None)

    def reload_bundle_now():
        if callable(list_ids):
            try:
                listed = list_ids()
            except Exception as exc:
                # The listing is a diagnostic; reload_local reports its own failure.
                fh_log(
                    "local bundle listing failed: %s (folder_source=%s)"
                    % (type(exc).__name__, folder_source)
                )
                listed = None
            if listed is not None and BUNDLE_ID not in listed:
                fh_log(
                    "managed local bundle is not offered by the host for reload "
                    "(host lists %d bundle(s), folder_source=%s, metadata_exists=%s)"
                    % (
                        len(listed),
                        folder_source,
                        os.path.isfile(os.path.join(user_bundle_dir(), "bundle_metadata.json")),
                    )
                )
                return False
        try:
            reload_bundle(BUNDLE_ID)
        except Exception as exc:
            fh_log(
                "managed local-bundle reload failed: %s (folder_source=%s)"
                % (type(exc).__name__, folder_source)
            )
            return False
        fh_log("managed local bundle reloaded")
        return True

    worker = globals().get("BACKGROUND_WORKER")
    run_if_current = getattr(worker, "run_if_current", None)
    try:
        if callable(run_if_current):
            return run_if_current(reload_bundle_now)
        ensure_worker_generation_active()
        return reload_bundle_now()
    except PluginLifecycleStopped:
        return False


def resolve_plugin_dir():
    """The plugin's install dir (orca_plugins/<name>), stable across package
    formats. A wheel runs from __whl_extracted__/<pkg>/ INSIDE the install dir
    and that cache is wiped on update.  This path is used to find legacy state;
    configure_plugin_storage() moves mutable files outside the replaceable
    install directory before normal plugin work starts."""
    here = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")
    parts = here.split("/")
    if "__whl_extracted__" in parts:
        return "/".join(parts[: parts.index("__whl_extracted__")])
    return here


PLUGIN_DIR = resolve_plugin_dir()
PLUGIN_STORAGE_DIR = PLUGIN_DIR
# Use a packaged adjacent icon when one exists. A wheel/single-file install falls
# back to Orca's default instead of writing an asset during normal plugin load.
ICON_PATH = os.path.join(PLUGIN_DIR, "filamenthub.svg")
PACKAGED_ICON_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "filamenthub.svg",
)
_ICON_SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20" stroke-width="1.25"><path d="M8.19,2.15c-3.11.84-5.49,3.22-6.15,6.18-.7,3.16.86,5.68,1.21,6.21" style="fill:none;stroke:#fff;stroke-linecap:round;stroke-miterlimit:10"/><line x1="8.19" y1="10" x2="1.87" y2="10" style="fill:none;stroke:#fff;stroke-linecap:round;stroke-miterlimit:10"/><line x1="10.95" y1="2.15" x2="10.95" y2="17.85" style="fill:none;stroke:#fff;stroke-linecap:round;stroke-miterlimit:10"/><path d="M16.91,6c.37.65,1.08,2.08,1.09,4.01.02,2.28-.94,3.92-1.35,4.54" style="fill:none;stroke:#fff;stroke-linecap:round;stroke-miterlimit:10"/><line x1="10.95" y1="10" x2="18" y2="10" style="fill:none;stroke:#fff;stroke-miterlimit:10"/></svg>'''


def ensure_icon():
    for candidate in (PACKAGED_ICON_PATH, ICON_PATH):
        if os.path.isfile(candidate):
            return candidate
    target = os.path.join(PLUGIN_STORAGE_DIR, "filamenthub.svg")
    try:
        write_bytes_atomic(target, _ICON_SVG)
    except OSError:
        return ""
    return target if os.path.isfile(target) else ""


def fallback_plugin_storage_dir():
    """Stable data root for hosts that do not expose private plugin storage.

    Orca replaces ``orca_plugins/<plugin>`` during an update, so mutable state
    must not remain inside that install directory.  Current plugin-capable
    builds keep it directly below the Orca data root instead.  An unfamiliar
    layout deliberately has no fallback: writing outside a known data root
    would be a worse failure than asking the user to reconnect.
    """
    plugins_root = os.path.dirname(os.path.abspath(PLUGIN_DIR))
    if os.path.basename(plugins_root).lower() != "orca_plugins":
        return ""
    data_root = os.path.dirname(plugins_root)
    return os.path.join(data_root, ".filamenthub", "orca-plugin")


_STORAGE_FILES = (
    ".auth.json", ".fh_sync.json", ".fh_imported.json", ".fh_printer_bundles.json",
    ".fh_workstation_key.json", ".fh_stock_alerts.json", ".fh_printer_connections.json",
    ".fh_bambu.json", ".fh_bambu_revoke.json", ".fh_flashforge.json",
    ".fh_moonraker_usage.json", ".fh_creality.json", ".fh_anycubic.json",
    ".fh_typed_addresses.json",
    ".fh_prusalink.json", ".fh_sdcp.json", ".fh_elegoo_mqtt.json",
    ".fh_slices.json", ".fh_slice_reports.json", ".fh_sent_prints.json",
)
_STORAGE_JOURNALS = (
    "bambu_usage", "flashforge_usage", "moonraker_usage", "creality_usage",
    "anycubic_usage", "prusalink_usage", "sdcp_usage", "elegoo_mqtt_usage",
)
_STORAGE_MIGRATION_FILE = ".fh_storage_migration.json"
_STORAGE_MIGRATION_LOCK = threading.RLock()
_LOCAL_RELEASE_WHEEL = re.compile(r"filamenthub-\d+\.\d+\.\d+-py3-none-any(?:\.whl)?", re.I)
_PREVIOUS_LOCAL_WHEEL_KEY = "filamenthub-0.2.10-py3-none-any"


def _storage_member(root, *parts):
    root = os.path.realpath(root)
    path = os.path.join(root, *parts)
    if os.path.normcase(os.path.realpath(path)) != os.path.normcase(path):
        raise OSError("Plugin storage migration cannot follow a redirected path")
    return path


def _has_plugin_storage_state(root):
    return bool(root and any(
        _storage_exists(os.path.join(root, name))
        for name in (*_STORAGE_FILES, *_STORAGE_JOURNALS, "slices")
    ))


def _storage_exists(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _copy_storage_file(source, target):
    """Copy a file atomically; an interrupted copy must not look complete."""
    if _storage_exists(target) or not _storage_exists(source):
        return
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    with open(source, "rb") as original:
        _replace_through_temporary(
            target, lambda copied: shutil.copyfileobj(original, copied), mode=0o600
        )


def _rebase_storage_slice_index(source, target):
    index_path = _storage_member(target, ".fh_slices.json")
    if not os.path.isfile(index_path):
        return
    try:
        with open(index_path, encoding="utf-8") as handle:
            index = json.load(handle)
    except ValueError:
        return  # Preserve the old bytes and let the regular cache reader handle them.
    if not isinstance(index, dict):
        return
    changed = False
    for key, entry in index.items():
        if not re.fullmatch(r"[0-9a-f]{64}", key) or not isinstance(entry, dict):
            continue
        old = entry.get("path")
        filename = key + ".gcode"
        expected = _storage_member(source, "slices", filename)
        copied = _storage_member(target, "slices", filename)
        if (isinstance(old, str) and os.path.isabs(old)
                and os.path.normcase(os.path.normpath(old)) == os.path.normcase(expected)
                and os.path.isfile(copied)):
            entry["path"] = copied
            changed = True
    if changed:
        write_json_atomic(index_path, index, mode=0o600)


def _copy_storage_tree(source, target):
    for name in (*_STORAGE_FILES, ".fh_sync.log"):
        _copy_storage_file(_storage_member(source, name), _storage_member(target, name))
    for folder in (*_STORAGE_JOURNALS, "slices"):
        legacy = _storage_member(source, folder)
        if not _storage_exists(legacy):
            continue
        suffix = ".gcode" if folder == "slices" else ".json"
        for name in os.listdir(legacy):
            if name.endswith(suffix):
                _copy_storage_file(
                    _storage_member(source, folder, name),
                    _storage_member(target, folder, name),
                )
    _rebase_storage_slice_index(source, target)


@contextmanager
def _lock_storage_migration(target):
    # Closing the file releases the OS lock even if the installer crashes.
    lock_path = _storage_member(target, ".fh_storage_migration.lock")
    with _STORAGE_MIGRATION_LOCK, open(lock_path, "a+b") as lock:
        if os.name == "nt":
            import msvcrt
        else:
            import fcntl

        deadline = time.monotonic() + 60
        while True:
            try:
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError) as exc:
                if time.monotonic() >= deadline:
                    raise OSError("Another Orca process is migrating FilamentHub storage") from exc
                time.sleep(0.1)
        yield


def _read_storage_migration(marker):
    try:
        with open(marker, encoding="utf-8") as handle:
            state = json.load(handle)
    except FileNotFoundError:
        return None
    if not isinstance(state, dict) or (
        state.get("complete") is not True and not isinstance(state.get("source"), str)
    ):
        raise OSError("Plugin storage migration marker is invalid")
    return state


def _migrate_plugin_storage(target, source_roots):
    """Choose one prior store and keep that choice through interrupted upgrades."""
    marker = _storage_member(target, _STORAGE_MIGRATION_FILE)
    with _lock_storage_migration(target):
        state = _read_storage_migration(marker)
        if state and state.get("complete") is True:
            return
        if state is None and _has_plugin_storage_state(target):
            write_json_atomic(marker, {"complete": True}, mode=0o600)
            return
        destination = os.path.normcase(os.path.realpath(target))
        candidates = tuple(dict.fromkeys(
            os.path.realpath(root) for root in source_roots() if root
            and os.path.normcase(os.path.realpath(root)) != destination
        ))
        if state is not None:
            source = state["source"]
            if source not in candidates or not os.path.isdir(source):
                raise OSError("Previous plugin storage is unavailable for migration")
        else:
            source = next((root for root in candidates if _has_plugin_storage_state(root)), None)
            if source:
                write_json_atomic(marker, {"source": source}, mode=0o600)
        if source:
            _copy_storage_tree(source, target)
        write_json_atomic(marker, {"complete": True}, mode=0o600)


def configure_plugin_storage():
    """Keep subscription isolation and give versioned local wheels a stable store."""
    global PLUGIN_STORAGE_DIR
    global SYNC_LOG_FILE, AUTH_FILE, BAMBU_CONFIG_FILE, BAMBU_REVOKE_FILE
    global FLASHFORGE_CONFIG_FILE, MOONRAKER_USAGE_CONFIG_FILE, CREALITY_CONFIG_FILE
    global SDCP_CONFIG_FILE, ELEGOO_MQTT_CONFIG_FILE, ANYCUBIC_CONFIG_FILE
    global TYPED_ADDRESS_FILE
    global IMPORTED_DRAFTS_FILE, SYNC_STATE_FILE
    global PRINTER_BUNDLE_STATE_FILE, WORKSTATION_KEY_FILE, STOCK_ALERT_STATE_FILE
    global _SLICE_INDEX_FILE, _SLICE_REPORT_OUTBOX_FILE, _SLICE_CACHE_DIR

    subscribed = "_subscribed" in PLUGIN_DIR.replace("\\", "/").split("/")
    fallback_root = "" if subscribed else fallback_plugin_storage_dir()
    plugins_root = os.path.dirname(os.path.abspath(PLUGIN_DIR))
    data_root = os.path.dirname(plugins_root)
    native_root = ""
    plugin_host = getattr(getattr(orca, "host", None), "plugin", None)
    storage = getattr(plugin_host, "storage", None)
    if callable(storage):
        try:
            path = storage()
            if path and os.path.isabs(path):
                native_root = os.path.abspath(path)
        except (OSError, RuntimeError, TypeError, ValueError):
            pass
    target_root = native_root or fallback_root
    local_wheel = bool(fallback_root and not DEV_CONTOUR
                      and _LOCAL_RELEASE_WHEEL.fullmatch(os.path.basename(PLUGIN_DIR)))
    if local_wheel:
        target_root = _storage_member(data_root, ".filamenthub", "orca-plugin-local")
    elif not native_root and fallback_root:
        target_root = _storage_member(data_root, ".filamenthub", "orca-plugin")
    if not target_root:
        if subscribed:
            raise OSError("Subscribed plugin storage is unavailable")
        return False

    def source_roots():
        if subscribed:
            return ()
        if local_wheel:
            previous = _storage_member(plugins_root, "plugin_data", _PREVIOUS_LOCAL_WHEEL_KEY)
            if _storage_exists(previous):
                return native_root, previous
        fallback = _storage_member(data_root, ".filamenthub", "orca-plugin") if fallback_root else ""
        return native_root, fallback, PLUGIN_DIR

    try:
        os.makedirs(target_root, mode=0o700, exist_ok=True)
        try:
            os.chmod(target_root, 0o700)
        except OSError:
            pass
    except OSError as exc:
        raise OSError("Plugin storage is unavailable") from exc
    _migrate_plugin_storage(target_root, source_roots)

    PLUGIN_STORAGE_DIR = target_root
    SYNC_LOG_FILE = os.path.join(target_root, ".fh_sync.log")
    AUTH_FILE = os.path.join(target_root, ".auth.json")
    BAMBU_CONFIG_FILE = os.path.join(target_root, ".fh_bambu.json")
    BAMBU_REVOKE_FILE = os.path.join(target_root, ".fh_bambu_revoke.json")
    FLASHFORGE_CONFIG_FILE = os.path.join(target_root, ".fh_flashforge.json")
    CREALITY_CONFIG_FILE = os.path.join(target_root, ".fh_creality.json")
    SDCP_CONFIG_FILE = os.path.join(target_root, ".fh_sdcp.json")
    ELEGOO_MQTT_CONFIG_FILE = os.path.join(target_root, ".fh_elegoo_mqtt.json")
    ANYCUBIC_CONFIG_FILE = os.path.join(target_root, ".fh_anycubic.json")
    TYPED_ADDRESS_FILE = os.path.join(target_root, ".fh_typed_addresses.json")
    MOONRAKER_USAGE_CONFIG_FILE = os.path.join(target_root, ".fh_moonraker_usage.json")
    IMPORTED_DRAFTS_FILE = os.path.join(target_root, ".fh_imported.json")
    SYNC_STATE_FILE = os.path.join(target_root, ".fh_sync.json")
    PRINTER_BUNDLE_STATE_FILE = os.path.join(target_root, ".fh_printer_bundles.json")
    WORKSTATION_KEY_FILE = os.path.join(target_root, ".fh_workstation_key.json")
    STOCK_ALERT_STATE_FILE = os.path.join(target_root, ".fh_stock_alerts.json")
    _SLICE_INDEX_FILE = os.path.join(target_root, ".fh_slices.json")
    _SLICE_REPORT_OUTBOX_FILE = os.path.join(target_root, ".fh_slice_reports.json")
    _SLICE_CACHE_DIR = os.path.join(target_root, "slices")
    return True


SYNC_LOG_FILE = os.path.join(PLUGIN_DIR, ".fh_sync.log")
SYNC_LOG_MAX_BYTES = 256 * 1024
SYNC_LOG_KEEP_BYTES = 128 * 1024


def redact_home(text):
    """Replace the user's home directory with ~ so a shared log carries no name."""
    home = os.path.expanduser("~")
    if not home or home == "~":
        return text
    return text.replace(home, "~").replace(home.replace("\\", "/"), "~")


def trim_sync_log():
    """Keep only the tail once the log grows past its cap."""
    try:
        if os.path.getsize(SYNC_LOG_FILE) <= SYNC_LOG_MAX_BYTES:
            return
        with open(SYNC_LOG_FILE, "rb") as fh:
            fh.seek(-SYNC_LOG_KEEP_BYTES, os.SEEK_END)
            tail = fh.read()
        write_bytes_atomic(SYNC_LOG_FILE, tail)
    except OSError:
        pass


def fh_log(msg):
    """Append one timestamped diagnostic line. Best-effort, never raises."""
    try:
        with side_effect_transaction():
            import datetime
            trim_sync_log()
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(SYNC_LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (stamp, redact_home(str(msg))))
    except (OSError, PluginLifecycleStopped):
        pass


def read_sync_log():
    """The log as text, empty when nothing has been written yet."""
    try:
        with open(SYNC_LOG_FILE, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


# A state that recurs on every poll is written when it changes, not each time:
# repeats used to push everything useful out of the part a report can carry.
_LOGGED_STATES = {}
_LOGGED_STATES_LOCK = threading.Lock()


def fh_log_change(key, state, msg):
    """Log ``msg`` only when ``state`` differs from the last one logged for ``key``."""
    with _LOGGED_STATES_LOCK:
        if key in _LOGGED_STATES and _LOGGED_STATES[key] == state:
            return False
        _LOGGED_STATES[key] = state
    fh_log(msg)
    return True


def forget_logged_state(key):
    with _LOGGED_STATES_LOCK:
        _LOGGED_STATES.pop(key, None)


# Addresses never go into the log, not even inside an exception message.
_LOG_ADDRESS_PATTERNS = (
    # Quoted names, IPv6 (anything with two colons among hex digits), IPv4 and
    # host names with a port, then any dotted name.
    re.compile(r"'[^']*'|\"[^\"]*\""),
    re.compile(r"\[?[0-9A-Fa-f]*:[0-9A-Fa-f]*:[0-9A-Fa-f:.%\w]*\]?"),
    re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+(?::\d+)?"),
)


def _safe_failure_detail(text):
    text = str(text or "")
    for pattern in _LOG_ADDRESS_PATTERNS:
        text = pattern.sub("[address]", text)
    return " ".join(text.split())[:120]


def network_failure_reason(exc):
    """Why no answer came: (category, detail), or None for a non-network error.

    The detail names the cause in the library's own words (a certificate check,
    an error number), never an address, a path or a key.
    """
    reason = getattr(exc, "reason", None)
    if isinstance(exc, urllib.error.URLError) and isinstance(reason, BaseException):
        exc = reason
    codes = []
    for attribute in ("errno", "winerror"):
        value = getattr(exc, attribute, None)
        if isinstance(value, int) and str(value) not in codes:
            codes.append(str(value))
    code = ("error " + "/".join(codes)) if codes else ""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "certificate", _safe_failure_detail(
            getattr(exc, "verify_message", "") or getattr(exc, "reason", "")
        )
    if isinstance(exc, ssl.SSLError):
        return "tls", _safe_failure_detail(getattr(exc, "reason", "") or code)
    if isinstance(exc, PermissionError):
        # OrcaSlicer's permission audit raises a plain PermissionError without
        # an error number; a firewall or antivirus blocking the socket comes
        # back from the system with one. The plugin's own subclasses (a printer
        # rejecting its access code) are not about the network path.
        if codes:
            return "blocked by the system (firewall or antivirus)", code
        if type(exc) is PermissionError:
            return "refused by OrcaSlicer permission", ""
        return None
    if isinstance(exc, socket.gaierror):
        return "name lookup", code
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout", code
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused", code
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "connection dropped", code
    if isinstance(exc, urllib.error.URLError):
        return "request", _safe_failure_detail(reason)
    if isinstance(exc, OSError):
        return "network", code or type(exc).__name__
    return None


def failure_text(exc):
    """An exception for the log: its class and, for the network, the cause."""
    name = type(exc).__name__
    reason = network_failure_reason(exc)
    if reason is None:
        return name
    category, detail = reason
    return "%s (%s%s)" % (name, category, ": " + detail if detail else "")


# Per destination: how requests that got no HTTP answer at all are failing.
_NETWORK_FAILURES = {}
_NETWORK_FAILURES_LOCK = threading.Lock()


def _network_target(url):
    """The destination's log label and private key; the address is never logged."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    api_host = (urllib.parse.urlsplit(API_BASE).hostname or "").lower()
    return ("FilamentHub" if host and host == api_host else "printer"), host


def note_network_failure(url, exc):
    """Log why a request got no answer, once per change of cause."""
    reason = network_failure_reason(exc) or (type(exc).__name__, "")
    label, host = _network_target(url)
    stamp = time.strftime("%H:%M:%S")
    with _NETWORK_FAILURES_LOCK:
        entry = _NETWORK_FAILURES.get(host)
        changed = entry is None or entry["reason"] != reason
        if entry is None:
            entry = _NETWORK_FAILURES[host] = {"label": label, "since": stamp, "count": 0}
        entry["reason"] = reason
        entry["count"] += 1
    if changed:
        category, detail = reason
        fh_log("network: %s unreachable, %s%s" % (label, category, ": " + detail if detail else ""))


def note_network_answer(url):
    """A destination that answered again closes its failure run in the log."""
    label, host = _network_target(url)
    with _NETWORK_FAILURES_LOCK:
        entry = _NETWORK_FAILURES.pop(host, None)
    if entry is not None:
        fh_log(
            "network: %s answers again after %d failed requests since %s (%s)"
            % (label, entry["count"], entry["since"], entry["reason"][0])
        )


def _network_state_line():
    with _NETWORK_FAILURES_LOCK:
        entries = [dict(entry) for entry in _NETWORK_FAILURES.values()]
    if not entries:
        return "no failures since start"
    parts = []
    for entry in sorted(entries, key=lambda item: item["label"]):
        category, detail = entry["reason"]
        parts.append(
            "%s failing since %s, %d requests, %s%s"
            % (entry["label"], entry["since"], entry["count"], category,
               ": " + detail if detail else "")
        )
    return "; ".join(parts)


def _thread_permission_state():
    if _THREADS_REFUSED:
        return "refused"
    if _THREAD_GRANT_SEEN:
        return "allowed"
    return "not asked yet" if _THREAD_PERMISSION_ASKED else "not audited by this OrcaSlicer"


def _printer_connections_line():
    """How many printers of each connection type this computer keeps."""
    counts = []

    def count(label, read):
        try:
            counts.append("%s %d" % (label, len(read())))
        except Exception as exc:
            counts.append("%s unreadable (%s)" % (label, type(exc).__name__))

    try:
        payload, status = load_bambu_config_diagnostic()
        counts.append("Bambu %d (%s)" % (len(payload.get("printers") or []), status))
    except Exception as exc:
        counts.append("Bambu unreadable (%s)" % type(exc).__name__)
    count("Klipper", _load_moonraker_usage_links)
    count("Flashforge", _load_flashforge_bindings)
    count("Anycubic", _load_anycubic_bindings)
    count("PrusaLink", _load_prusalink_bindings)
    count("Creality", _load_creality_bindings)
    for provider in PROFILE_LAN_PROVIDERS:
        count(provider, lambda provider=provider: _load_profile_lan_bindings(provider))
    return ", ".join(counts)


def _os_version_text():
    """The platform and, on Windows, its build: old builds lack newer root certificates."""
    get_version = getattr(sys, "getwindowsversion", None)
    if not callable(get_version):
        return sys.platform
    try:
        version = get_version()
        return "%s %d.%d.%d" % (sys.platform, version.major, version.minor, version.build)
    except (AttributeError, OSError, ValueError):
        return sys.platform


def _diagnostic_state_text():
    """What the person sees as the plugin's state, for whoever reads the report."""
    now = datetime.datetime.now().astimezone()
    offset = now.strftime("%z")
    return (
        "Server %s\nSigned in %s\nBackground threads %s\nPrinter connections %s\n"
        "Network %s\nReport made %s UTC%s:%s\n"
    ) % (
        urllib.parse.urlsplit(API_BASE).hostname or "unknown",
        "yes" if load_saved_auth() else "no",
        _thread_permission_state(),
        _printer_connections_line(),
        _network_state_line(),
        now.strftime("%Y-%m-%d %H:%M:%S"),
        offset[:3] or "+00",
        offset[3:] or "00",
    )


DIAGNOSTIC_REPORT_MAX_BYTES = 64 * 1024
# The log is written without credentials; these are a second line of defence
# for anything an exception message might have carried into it.
_DIAGNOSTIC_SECRET_PATTERNS = (
    (re.compile(r"(?i)\bbearer\s+\S+"), "Bearer [redacted]"),
    (re.compile(r"\bfhpb_[A-Za-z0-9_-]+"), "fhpb_[redacted]"),
    (re.compile(r"\bfhw_[A-Za-z0-9_-]+"), "fhw_[redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[redacted]"),
    (
        re.compile(
            r"(?i)\b(access[_ -]?code|api[_-]?key|password|passwd|secret|token)"
            r"(\s*[=:]\s*)[^\s,;]+"
        ),
        r"\1\2[redacted]",
    ),
)
_DIAGNOSTIC_UNSAFE_CHARACTERS = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f‎‏‪-‮⁦-⁩]"
)


def diagnostic_report_text():
    """The newest part of the log, prepared for a user-sent problem report."""
    header = (
        "FilamentHub plugin %s\nOrcaSlicer %s (%s)\nPython %s\nOS %s\n"
        "TLS certificates %s\nLanguage %s\n%s\n"
    ) % (
        PLUGIN_VERSION,
        _CACHED_HOST_VERSION or "unknown",
        _CACHED_HOST_BUILD or "unknown",
        ".".join(str(part) for part in sys.version_info[:3]),
        _os_version_text(),
        _SSL_CA_SOURCE,
        _CACHED_UI_LANGUAGE or "en",
        _diagnostic_state_text(),
    )
    text = redact_home(read_sync_log()).replace("\r\n", "\n")
    for pattern, replacement in _DIAGNOSTIC_SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = _DIAGNOSTIC_UNSAFE_CHARACTERS.sub("", text)
    budget = DIAGNOSTIC_REPORT_MAX_BYTES - len(header.encode("utf-8"))
    encoded = text.encode("utf-8")
    if len(encoded) > budget:
        tail = encoded[-budget:].decode("utf-8", errors="ignore")
        text = tail.split("\n", 1)[1] if "\n" in tail else tail
    return header + text


# These are import-time legacy locations. configure_plugin_storage() redirects
# them to durable private storage during capability registration. The page's
# own storage is partitioned and dies with the window.
AUTH_FILE = os.path.join(PLUGIN_DIR, ".auth.json")
BAMBU_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_bambu.json")
BAMBU_REVOKE_FILE = os.path.join(PLUGIN_DIR, ".fh_bambu_revoke.json")
FLASHFORGE_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_flashforge.json")
CREALITY_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_creality.json")
SDCP_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_sdcp.json")
ELEGOO_MQTT_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_elegoo_mqtt.json")
ANYCUBIC_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_anycubic.json")
TYPED_ADDRESS_FILE = os.path.join(PLUGIN_DIR, ".fh_typed_addresses.json")
MOONRAKER_USAGE_CONFIG_FILE = os.path.join(PLUGIN_DIR, ".fh_moonraker_usage.json")
PRINTER_BUNDLE_STATE_FILE = os.path.join(PLUGIN_DIR, ".fh_printer_bundles.json")
WORKSTATION_KEY_FILE = os.path.join(PLUGIN_DIR, ".fh_workstation_key.json")
STOCK_ALERT_STATE_FILE = os.path.join(PLUGIN_DIR, ".fh_stock_alerts.json")


def load_saved_auth():
    if not os.path.isfile(AUTH_FILE):
        return None
    try:
        with open(AUTH_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("accessToken"):
            return {"accessToken": data["accessToken"], "refreshToken": ""}
    except (OSError, ValueError):
        pass
    return None


def save_auth(access_token, _refresh_token=""):
    if not isinstance(access_token, str) or not (0 < len(access_token) <= MAX_TOKEN_LENGTH):
        return False
    try:
        write_json_atomic(AUTH_FILE, {"accessToken": access_token}, mode=0o600)
        return True
    except OSError:
        return False


def clear_auth():
    with side_effect_transaction():
        try:
            os.remove(AUTH_FILE)
        except OSError:
            pass


def clear_auth_if_current(rejected_token):
    """Forget a rejected capability unless the page has already saved a newer one."""
    saved = (load_saved_auth() or {}).get("accessToken") or ""
    if saved and rejected_token and secrets.compare_digest(saved, rejected_token):
        clear_auth()


def safe_filename(name):
    cleaned = "".join(
        "_" if ch in '<>[]:"/\\|?*' or ord(ch) < 32 else ch
        for ch in (name or "preset")
    ).strip(" ._")
    cleaned = cleaned[:MAX_FILENAME_LENGTH].rstrip(" ._") or "preset"
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved.update("COM%d" % index for index in range(1, 10))
    reserved.update("LPT%d" % index for index in range(1, 10))
    if cleaned.split(".", 1)[0].upper() in reserved:
        cleaned = "_" + cleaned
    return cleaned


def preset_id_from_sync_info(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("filamenthub:preset:"):
        tail = value[len("filamenthub:preset:"):]
        return int(tail) if tail.isdigit() else None
    if value.startswith("fhub:") and value.endswith(":filamenthub"):
        tail = value[len("fhub:"):-len(":filamenthub")]
        return int(tail) if tail.isdigit() else None
    return None


def preset_id_from_info_content(content):
    if not isinstance(content, str):
        return None
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "sync_info":
            return preset_id_from_sync_info(value)
    return None


def preset_version_id_from_info_content(content):
    if not isinstance(content, str):
        return None
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "fhub_version_id":
            normalized = value.strip()
            return int(normalized) if normalized.isdigit() else None
    return None


def preset_id_from_info_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return preset_id_from_info_content(fh.read())
    except (OSError, UnicodeDecodeError):
        pass
    return None


def preset_version_id_from_info_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return preset_version_id_from_info_content(fh.read())
    except (OSError, UnicodeDecodeError):
        return None


def managed_info_bytes(preset_id, version_id=None):
    content = "sync_info = filamenthub:preset:%d\n" % preset_id
    if isinstance(version_id, int) and version_id > 0:
        content += "fhub_version_id = %d\n" % version_id
    return content.encode("utf-8")


def write_managed_info(base, preset_id, token, version_id=None):
    """Persist durable identity even if the optional server .info is unavailable."""
    target = base + ".info"
    write_bytes_atomic(target, managed_info_bytes(preset_id, version_id))
    try:
        status, info = http_get(
            "/presets/%d/export/orcaslicer.info" % preset_id,
            token=token,
        )
        if status != 200:
            return
        decoded = info.decode("utf-8")
        if preset_id_from_info_content(decoded) == preset_id:
            lines = [
                line for line in decoded.splitlines()
                if not line.strip().startswith("fhub_version_id")
            ]
            if isinstance(version_id, int) and version_id > 0:
                lines.append("fhub_version_id = %d" % version_id)
            write_bytes_atomic(target, ("\n".join(lines) + "\n").encode("utf-8"))
    except (OSError, UnicodeDecodeError):
        pass


def managed_preset_id(json_path, profile):
    pid = preset_id_from_bundle(profile.get("bundle_id")) if isinstance(profile, dict) else None
    if pid is not None:
        return pid
    return preset_id_from_info_file(json_path[:-len(".json")] + ".info")


def _managed_info_claim(path):
    """Return (is_filamenthub_owned, preset_id) for one Orca .info file."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            content = fh.read()
    except (OSError, UnicodeDecodeError):
        return False, None
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key.strip() != "sync_info":
            continue
        value = value.strip()
        claimed = (
            value.startswith("filamenthub:preset:")
            or value.startswith("fhub:") and value.endswith(":filamenthub")
        )
        return claimed, preset_id_from_sync_info(value)
    return False, None


def preset_file_stems(folder):
    """Preset names in a folder: a preset is a .json plus an optional .info."""
    try:
        names = os.listdir(folder)
    except OSError:
        return set()
    return {
        name[:-len(extension)]
        for name in names
        for extension in (".json", ".info")
        if name.endswith(extension)
    }


def scan_managed_preset_artifacts(folder):
    """Inventory every strongly marked FilamentHub material artifact.

    Unlike ``scan_local_fh_presets``, this also sees orphan ``.info`` markers,
    malformed managed JSON and conflicting markers. Those cannot be used as a
    sync source, but they are still safe to remove from Orca's live bundle.
    """
    stems = preset_file_stems(folder)
    artifacts = []
    for stem in sorted(stems, key=str.casefold):
        json_path = os.path.join(folder, stem + ".json")
        info_path = os.path.join(folder, stem + ".info")
        profile = None
        bundle_claimed = False
        bundle_id = None
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as fh:
                    decoded = json.load(fh)
                if isinstance(decoded, dict):
                    profile = decoded
                    bundle_value = decoded.get("bundle_id")
                    bundle_claimed = (
                        isinstance(bundle_value, str)
                        and bundle_value.startswith("filamenthub:")
                    )
                    bundle_id = preset_id_from_bundle(bundle_value)
            except (OSError, ValueError):
                pass
        info_claimed, info_id = _managed_info_claim(info_path)
        claimed_ids = {value for value in (bundle_id, info_id) if value is not None}
        managed = bundle_claimed or info_claimed
        if not managed:
            continue
        markers_valid = (
            (not bundle_claimed or bundle_id is not None)
            and (not info_claimed or info_id is not None)
        )
        preset_id = next(iter(claimed_ids)) if len(claimed_ids) == 1 else None
        artifacts.append({
            "json_path": json_path if os.path.isfile(json_path) else None,
            "info_path": info_path if os.path.isfile(info_path) else None,
            "profile": profile,
            "preset_id": preset_id,
            "claimed_ids": claimed_ids,
            "healthy": (
                profile is not None
                and preset_id is not None
                and len(claimed_ids) == 1
                and markers_valid
            ),
        })
    return artifacts


def managed_preset_quarantine_dir():
    return os.path.join(
        os.path.dirname(profile_identity_registry_path()),
        "removed-presets",
    )


def _artifact_stems(artifact):
    return {
        os.path.basename(path)[:-len(extension)]
        for path, extension in (
            (artifact.get("json_path"), ".json"),
            (artifact.get("info_path"), ".info"),
        )
        if path
    }


def _quarantine_managed_preset_artifact(artifact, reason):
    with side_effect_transaction():
        return _quarantine_managed_preset_artifact_transaction(artifact, reason)


def _quarantine_managed_preset_artifact_transaction(artifact, reason):
    paths = [
        path for path in (artifact.get("json_path"), artifact.get("info_path"))
        if path and os.path.isfile(path)
    ]
    if not paths:
        return False
    batch = os.path.join(
        managed_preset_quarantine_dir(),
        "%s-%s-%s" % (
            time.strftime("%Y%m%d-%H%M%S"),
            safe_filename(reason),
            secrets.token_hex(4),
        ),
    )
    try:
        os.makedirs(batch, mode=0o700, exist_ok=False)
    except OSError as exc:
        fh_log("managed preset quarantine unavailable: %r" % exc)
        return False
    moved = []
    for source in paths:
        target = os.path.join(batch, os.path.basename(source))
        try:
            os.replace(source, target)
        except OSError as exc:
            fh_log("managed preset quarantine move failed: %r" % exc)
            for original, quarantined in reversed(moved):
                try:
                    os.replace(quarantined, original)
                except OSError as rollback_exc:
                    fh_log("managed preset quarantine rollback failed: %r" % rollback_exc)
            return False
        else:
            moved.append((source, target))
    fh_log("managed preset quarantined: reason=%s files=%d" % (reason, len(moved)))
    return len(moved) == len(paths)


def is_orca_transportable_value(value):
    """Whether ConfigBase::load_from_json can read this JSON value.

    Upstream accepts a string, or an array whose elements are all strings or all
    arrays (recursively) — parse_str_arr rejects a mixed-type array and any
    element that is neither string nor array.
    """
    if isinstance(value, str):
        return True
    if not isinstance(value, list):
        return False
    kinds = set("list" if isinstance(item, list) else type(item).__name__ for item in value)
    if len(kinds) > 1:
        return False
    return all(is_orca_transportable_value(item) for item in value)


def orca_transport_violations(profile):
    """Keys whose JSON value OrcaSlicer's config loader refuses.

    Orca reads the object in sorted key order. A bad array logs "invalid json
    array for <key>" and breaks the loop, silently dropping every
    alphabetically later key — name and type included — while still reporting
    success; a bad scalar type drops only that option. Either way the user sees
    a missing or quietly wrong preset, so the payload is checked again here
    before anything is written over a working file.
    """
    return sorted(
        key
        for key, value in profile.items()
        if not is_orca_transportable_value(value)
    )


def validate_filament_profile(profile):
    if not isinstance(profile, dict):
        raise ValueError("Preset export must be a JSON object")
    name = profile.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ValueError("Preset name must be a non-empty string")
    rejected = orca_transport_violations(profile)
    if rejected:
        raise ValueError(
            "OrcaSlicer cannot load these values: %s" % ", ".join(rejected))
    return profile


def _parent_name(profile):
    inherits = profile.get("inherits") if isinstance(profile, dict) else None
    if isinstance(inherits, list):
        inherits = inherits[0] if inherits else ""
    return inherits.strip() if isinstance(inherits, str) else ""


def _is_internal_fdm_parent(name):
    """Whether an Orca parent is a vendor-bundle implementation detail.

    Names beginning with ``fdm_`` are abstract/intermediate presets resolved only
    while Orca loads the vendor bundle that declares them. They are not present in
    the global user-preset collection, so a profile copied into our local bundle
    cannot inherit one even when another vendor contains the same name.
    """
    return isinstance(name, str) and name.startswith("fdm_")


def normalize_local_bundle_parent(profile, known_presets=None):
    """Keep only a parent that Orca can resolve from a local user bundle.

    A missing parent is valid: Orca starts from the type's default configuration
    and applies the profile overrides. ``known_presets`` is supplied for filament
    imports, where the host exposes the concrete installed preset names.
    """
    inherits = _parent_name(profile)
    unavailable = known_presets is not None and inherits not in known_presets
    if not inherits or _is_internal_fdm_parent(inherits) or unavailable:
        return profile.pop("inherits", None) is not None
    profile["inherits"] = inherits
    return False


FILAMENT_DISPLAY_SEPARATOR = " • "


def _filament_profile_text(profile, key):
    value = profile.get(key) if isinstance(profile, dict) else None
    if isinstance(value, list):
        value = value[0] if value else ""
    return value.strip() if isinstance(value, str) else ""


def _filament_material_type(profile):
    return _filament_profile_text(profile, "filament_type")


def _filament_brand(profile):
    return _filament_profile_text(profile, "filament_vendor")


def _filament_display_prefixes(profile):
    material_type = _filament_material_type(profile)
    brand = _filament_brand(profile)
    current_parts = [part for part in (material_type, brand) if part]
    prefixes = []
    if current_parts:
        prefixes.append(FILAMENT_DISPLAY_SEPARATOR.join(current_parts) + FILAMENT_DISPLAY_SEPARATOR)
    if material_type:
        legacy = material_type + FILAMENT_DISPLAY_SEPARATOR
        if legacy not in prefixes:
            prefixes.append(legacy)
    return prefixes


def filament_display_name(profile, source_name=None):
    """Return ``Type • Brand • Name`` without changing server identity."""
    name = source_name
    if not isinstance(name, str) or not name.strip():
        name = profile.get("name") if isinstance(profile, dict) else ""
    name = name.strip() if isinstance(name, str) else ""
    name = filament_source_name(profile, name)
    parts = [
        part
        for part in (_filament_material_type(profile), _filament_brand(profile), name)
        if part
    ]
    if not parts:
        return name
    return FILAMENT_DISPLAY_SEPARATOR.join(parts)


def filament_source_name(profile, display_name=None):
    """Remove only current/legacy automatic prefixes before an FH upload."""
    name = display_name
    if not isinstance(name, str) or not name.strip():
        name = profile.get("name") if isinstance(profile, dict) else ""
    name = name.strip() if isinstance(name, str) else ""
    for prefix in _filament_display_prefixes(profile):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _legacy_material_display_name(profile, source_name):
    name = filament_source_name(profile, source_name)
    material_type = _filament_material_type(profile)
    return (
        material_type + FILAMENT_DISPLAY_SEPARATOR + name
        if material_type and name
        else name
    )


def preset_file_path(folder, name, preset_id):
    """Path for a managed preset file. OrcaSlicer displays user presets by the
    file stem, so the stem must be the clean preset name; identity lives in the
    bundle_id inside the JSON. If the name is already taken by a file we don't
    own (the user's own preset, or another FilamentHub id), disambiguate with a
    short stable suffix instead of overwriting it."""
    stem = safe_filename(name) or ("FilamentHub preset %d" % int(preset_id))
    candidate = os.path.join(folder, stem + ".json")
    if not os.path.exists(candidate):
        return candidate
    try:
        with open(candidate, "r", encoding="utf-8") as fh:
            existing = json.load(fh)
        if isinstance(existing, dict) and managed_preset_id(candidate, existing) == int(preset_id):
            return candidate
    except (OSError, ValueError):
        pass
    return os.path.join(folder, "%s (FH-%d).json" % (stem, int(preset_id)))


def apply_managed_filename_identity(profile, path):
    """Keep Orca's JSON identity aligned with the filesystem-safe display stem."""
    name = os.path.basename(path)[:-len(".json")]
    profile["name"] = name
    profile["filament_settings_id"] = [name]
    return name


def remove_stale_preset_files(folder, preset_id, keep_path):
    """Move aside other files carrying this preset's managed identity — the old
    `__fh_<id>`-suffixed naming and leftovers from a rename on FilamentHub —
    so one preset never shows up twice in the dropdown. Touches only files
    whose bundle_id or .info sync marker we own. Quarantine keeps cleanup
    recoverable without leaving the broken copy in Orca's live preset folder."""
    ensure_side_effect_allowed()
    keep = os.path.normcase(os.path.abspath(keep_path))
    removed = 0
    for artifact in scan_managed_preset_artifacts(folder):
        path = artifact.get("json_path")
        if path and os.path.normcase(os.path.abspath(path)) == keep:
            continue
        if (
            artifact.get("preset_id") != int(preset_id)
            and int(preset_id) not in artifact.get("claimed_ids", set())
        ):
            continue
        ensure_side_effect_allowed()
        if _quarantine_managed_preset_artifact(artifact, "duplicate-%d" % int(preset_id)):
            removed += 1
    return removed


def rename_managed_preset_artifact(source, target, info_payload):
    """Atomically start a managed rename and finish its paired identity write."""
    with side_effect_transaction():
        try:
            os.replace(source, target)
        except OSError:
            return False
        try:
            write_bytes_atomic(target[:-len(".json")] + ".info", info_payload)
        except OSError:
            pass
        return True


def migrate_managed_filament_display_name(folder, preset_id, local_entry, remote):
    """Rename an untouched managed preset to ``Type • Brand • Name``.

    Bare server names and the earlier ``Type • Name`` labels are recognized.
    A name edited by the user in Orca remains a local change and follows the
    normal push path.
    """
    profile = local_entry.get("profile") if isinstance(local_entry, dict) else None
    path = local_entry.get("path") if isinstance(local_entry, dict) else None
    remote_name = (remote or {}).get("name")
    if not isinstance(profile, dict) or not path or not isinstance(remote_name, str):
        return False
    remote_name = remote_name.strip()
    if not remote_name or not _filament_material_type(profile):
        return False

    legacy_names = set()
    for candidate in (
        safe_filename(remote_name),
        safe_filename(_legacy_material_display_name(profile, remote_name)),
    ):
        if not candidate:
            continue
        legacy_names.add(candidate)
        legacy_names.add("%s (FH-%d)" % (candidate, int(preset_id)))
    current_name = str(profile.get("name") or "")
    current_stem = os.path.basename(path)[:-len(".json")]
    if current_name not in legacy_names or current_stem not in legacy_names:
        return False

    target = preset_file_path(
        folder,
        filament_display_name(profile, remote_name),
        preset_id,
    )
    if os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(path)):
        return False

    with side_effect_transaction():
        migrated_profile = dict(profile)
        name = apply_managed_filename_identity(migrated_profile, target)
        validate_filament_profile(migrated_profile)
        write_json_atomic(target, migrated_profile)
        write_bytes_atomic(
            target[:-len(".json")] + ".info",
            managed_info_bytes(preset_id, local_entry.get("version_id")),
        )
        remove_stale_preset_files(folder, preset_id, target)
        local_entry.update({
            "path": target,
            "profile": migrated_profile,
            "hash": preset_content_hash(migrated_profile),
        })
    return name


def quarantine_unwanted_managed_preset_files(folder, remote_ids, protected_ids=()):
    """Remove FilamentHub-owned artifacts absent from authoritative desired state.

    State-cache membership is deliberately irrelevant: old plugin versions and
    interrupted writes can lose that cache while leaving durable ownership in
    ``bundle_id`` or ``sync_info``. Unmarked files are never touched.
    ``protected_ids`` are presets imported while signed out that have not
    joined the account library yet; they stay until they do.
    """
    ensure_side_effect_allowed()
    wanted = {int(value) for value in remote_ids} | {int(value) for value in protected_ids}
    removed = 0
    removed_ids = set()
    kept_stems = set()
    for artifact in scan_managed_preset_artifacts(folder):
        preset_id = artifact.get("preset_id")
        if artifact.get("healthy") and preset_id in wanted:
            kept_stems.update(_artifact_stems(artifact))
            continue
        reason = "invalid-managed" if preset_id is None else "not-in-profile-%d" % preset_id
        ensure_side_effect_allowed()
        if _quarantine_managed_preset_artifact(artifact, reason):
            removed += 1
            if preset_id is not None:
                removed_ids.add(preset_id)

    # Everything left in this folder is ours too: Orca groups presets by bundle
    # directory, the user's own presets live elsewhere, and only this plugin writes
    # here. Older plugin versions wrote no ownership marker, so the scan above
    # cannot see those files and they would stay in the FilamentHub tab forever.
    for stem in preset_file_stems(folder) - kept_stems:
        json_path = os.path.join(folder, stem + ".json")
        info_path = os.path.join(folder, stem + ".info")
        leftover = {
            "json_path": json_path if os.path.isfile(json_path) else None,
            "info_path": info_path if os.path.isfile(info_path) else None,
        }
        ensure_side_effect_allowed()
        if _quarantine_managed_preset_artifact(leftover, "unmarked-bundle-file"):
            removed += 1
    return removed, removed_ids


def _managed_profile_info_claim(path, kind):
    prefix = "filamenthub:%s:" % kind
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                key, separator, value = line.partition("=")
                if separator and key.strip() == "sync_info":
                    value = value.strip()
                    claimed = (
                        value.startswith("filamenthub:machine:")
                        or value.startswith("filamenthub:process:")
                    )
                    if value.startswith(prefix):
                        tail = value[len(prefix):]
                        return claimed, int(tail) if tail.isdigit() else None
                    return claimed, None
    except OSError:
        pass
    return False, None


def _managed_profile_id_from_info(path, kind):
    return _managed_profile_info_claim(path, kind)[1]


MAX_BAMBU_BRIDGES = 8
_BAMBU_CONFIG_LOCK = threading.RLock()


def _normalized_bambu_serial(serial):
    value = str(serial or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{4,80}", value):
        return ""
    return value.upper()


def _valid_bambu_device_identity(identity):
    if not isinstance(identity, dict):
        return None
    kind = identity.get("kind")
    token = identity.get("token")
    if kind != "bambu_serial" or not re.fullmatch(r"[0-9a-f]{64}", str(token or "")):
        return None
    return {"kind": kind, "token": token}


def _bambu_device_identity(discovery_key, serial):
    canonical_serial = _normalized_bambu_serial(serial)
    if not canonical_serial:
        return None
    token = _printer_evidence_token(
        discovery_key,
        "device",
        "bambu_serial\0" + canonical_serial,
    )
    if token is None:
        return None
    return {"kind": "bambu_serial", "token": token}


def _assert_bambu_binding_available(
    payload,
    physical_printer_id,
    serial,
    device_identity=None,
):
    canonical_serial = _normalized_bambu_serial(serial)
    if serial and not canonical_serial:
        raise ValueError("invalid serial")
    identity = _valid_bambu_device_identity(device_identity)
    for item in payload.get("printers") or []:
        if item.get("physical_printer_id") == physical_printer_id:
            continue
        existing_serial = _normalized_bambu_serial(item.get("serial"))
        if canonical_serial and existing_serial == canonical_serial:
            raise ValueError("Bambu printer is already linked")
        existing_identity = _valid_bambu_device_identity(item.get("device_identity"))
        if identity and existing_identity == identity:
            raise ValueError("Bambu printer is already linked")


def _empty_bambu_config():
    return {
        "version": 1,
        "source_instance_id": secrets.token_urlsafe(24),
        "printers": [],
    }


def _bambu_material_write_enabled(config):
    """Preserve legacy bindings; a received report never enables writes.

    Before this setting existed, saved Bambu bindings allowed material writes.
    Missing fields retain that policy, not a claim about firmware support.
    New bindings always persist an explicit False unless the user opts in.
    """
    return isinstance(config, dict) and config.get("material_write_enabled", True) is True


def _bambu_connection_capabilities(config, report):
    capabilities = _bambu_capabilities(report)
    if not _bambu_material_write_enabled(config):
        capabilities.remove("write")
    return capabilities


def _bambu_material_write_choice(current, serial, requested):
    if requested is not None:
        if type(requested) is not bool:
            raise ValueError("invalid Bambu material write setting")
        return requested
    canonical_serial = _normalized_bambu_serial(serial)
    if (
        current is not None
        and canonical_serial
        and _normalized_bambu_serial(current.get("serial")) == canonical_serial
    ):
        return _bambu_material_write_enabled(current)
    return False


def load_bambu_config():
    """Read the private local bridge file without ever logging its contents."""
    payload, _status = load_bambu_config_diagnostic()
    return payload


def load_bambu_config_diagnostic():
    """Return local config and a non-secret health code for support/UI state."""
    try:
        with open(BAMBU_CONFIG_FILE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        fh_log_change("bambu_local_config", "missing", "bambu_local_config_missing")
        return _empty_bambu_config(), "missing"
    except OSError:
        fh_log_change("bambu_local_config", "unreadable", "bambu_local_config_unreadable")
        return _empty_bambu_config(), "unreadable"
    except ValueError:
        fh_log_change("bambu_local_config", "corrupt", "bambu_local_config_corrupt")
        return _empty_bambu_config(), "corrupt"
    # Never sanitize a partial/corrupt file into an apparently valid empty
    # store: a later mutation would otherwise erase recoverable credentials.
    valid = (
        isinstance(payload, dict)
        and payload.get("version") == 1
        and isinstance(payload.get("source_instance_id"), str)
        and 16 <= len(payload["source_instance_id"]) <= 100
        and isinstance(payload.get("printers"), list)
        and len(payload["printers"]) <= MAX_BAMBU_BRIDGES
    )
    seen = set()
    for item in payload["printers"] if valid else []:
        if not isinstance(item, dict):
            valid = False
            break
        physical_id = item.get("physical_printer_id")
        serial = item.get("serial", "")
        bridge_token = item.get("bridge_token", "")
        identity = item.get("device_identity")
        valid = (
            type(physical_id) is int and physical_id > 0 and physical_id not in seen
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and isinstance(item.get("host"), str) and 0 < len(item["host"]) <= 253
            and isinstance(item.get("access_code"), str)
            and 0 < len(item["access_code"]) <= 128
            and isinstance(serial, str)
            and (not serial or re.fullmatch(r"[A-Za-z0-9._-]{4,80}", serial))
            and isinstance(bridge_token, str) and len(bridge_token) <= 256
            and (identity is None or _valid_bambu_device_identity(identity) is not None)
            and ("bridge_source_instance_id" not in item or _valid_bridge_source(item["bridge_source_instance_id"]))
            and (
                "material_write_enabled" not in item
                or type(item["material_write_enabled"]) is bool
            )
        )
        if not valid:
            break
        seen.add(physical_id)
    if not valid:
        fh_log_change("bambu_local_config", "corrupt", "bambu_local_config_corrupt")
        return _empty_bambu_config(), "corrupt"
    fh_log_change("bambu_local_config", "valid", "bambu_local_config_valid")
    return payload, "valid"


def _load_bambu_config_for_mutation():
    """Load config without allowing a corrupt file to be overwritten."""
    payload, status = load_bambu_config_diagnostic()
    if status in {"corrupt", "unreadable"}:
        raise ValueError("bambu_local_config_" + status)
    return payload


def invalidate_bambu_bridge_token(physical_printer_id, expected_bridge_token):
    """Clear only the expected server token, preserving LAN credentials.

    The compare-and-swap prevents an old observer response from clearing a
    freshly paired token written by a later lifecycle.
    """
    if (
        type(physical_printer_id) is not int
        or physical_printer_id <= 0
        or not isinstance(expected_bridge_token, str)
        or not expected_bridge_token
    ):
        return False
    with _BAMBU_CONFIG_LOCK:
        payload, status = load_bambu_config_diagnostic()
        if status != "valid":
            return False
        binding = next(
            (
                item for item in payload["printers"]
                if item.get("physical_printer_id") == physical_printer_id
            ),
            None,
        )
        if binding is None or binding.get("bridge_token") != expected_bridge_token:
            return False
        binding["bridge_token"] = ""
        save_bambu_config(payload)
        fh_log("bambu_bridge_auth_rejected; bambu_bridge_repair_required")
        return True


def save_bambu_config(payload):
    write_json_atomic(BAMBU_CONFIG_FILE, payload, mode=0o600)


def adopt_bambu_bridge_move(config, desired):
    """Follow the server when it moved this connection to another printer card.

    Two FilamentHub cards of one printer can be merged; the connection then
    belongs to the kept card. The server answers this bridge token with the
    card and feed system it now reports to. The previous pair is remembered so
    the usage books named after it are found and their numbering continues.
    """
    printer_id = desired.get("physical_printer_id") if isinstance(desired, dict) else None
    system_id = desired.get("material_system_id") if isinstance(desired, dict) else None
    token = config.get("bridge_token")
    if (
        type(printer_id) is not int or printer_id <= 0
        or type(system_id) is not int or system_id <= 0
        or not isinstance(token, str) or not token
        or (printer_id, system_id) == (config.get("physical_printer_id"), config.get("material_system_id"))
    ):
        return False
    with _BAMBU_CONFIG_LOCK:
        payload, status = load_bambu_config_diagnostic()
        if status != "valid":
            return False
        entry = next((item for item in payload["printers"] if item.get("bridge_token") == token), None)
        if entry is None or any(
            item is not entry and item.get("physical_printer_id") == printer_id
            for item in payload["printers"]
        ):
            # Another local connection already holds that card; the person sorts it out.
            return False
        entry["moved_from"] = [entry["physical_printer_id"], entry["material_system_id"]]
        entry["physical_printer_id"] = printer_id
        entry["material_system_id"] = system_id
        save_bambu_config(payload)
    config["moved_from"] = entry["moved_from"]
    config["physical_printer_id"] = printer_id
    config["material_system_id"] = system_id
    fh_log("bambu_bridge_moved_to_merged_card")
    return True


def configure_bambu_bridge(
    physical_printer_id,
    material_system_id,
    host,
    access_code,
    serial="",
    bridge_token="",
    device_identity=None,
    *,
    material_write_enabled=None,
    bridge_source_instance_id=None,
    expected_binding=...,
    expected_source_instance_id=None,
):
    """Create or replace one local-only Bambu LAN binding."""
    if type(physical_printer_id) is not int or physical_printer_id <= 0:
        raise ValueError("invalid physical printer")
    if type(material_system_id) is not int or material_system_id <= 0:
        raise ValueError("invalid material system")
    host = str(host or "").strip()
    access_code = str(access_code or "").strip()
    serial = str(serial or "").strip()
    bridge_token = str(bridge_token or "").strip()
    if not host or len(host) > 253 or any(ch in host for ch in "/\\?#@"):
        raise ValueError("invalid LAN address")
    if not access_code or len(access_code) > 128:
        raise ValueError("invalid access code")
    if serial and not re.fullmatch(r"[A-Za-z0-9._-]{4,80}", serial):
        raise ValueError("invalid serial")
    if bridge_token and (not bridge_token.startswith("fhpb_") or len(bridge_token) > 256):
        raise ValueError("invalid bridge token")
    if bridge_source_instance_id is not None and not _valid_bridge_source(bridge_source_instance_id):
        raise ValueError("invalid bridge source")
    identity = _valid_bambu_device_identity(device_identity)
    if device_identity is not None and identity is None:
        raise ValueError("invalid Bambu device identity")

    with _BAMBU_CONFIG_LOCK:
        payload = _load_bambu_config_for_mutation()
        current = next((item for item in payload["printers"]
                        if item["physical_printer_id"] == physical_printer_id), None)
        selected_material_write = _bambu_material_write_choice(
            current, serial, material_write_enabled
        )
        if expected_binding is not ... and (
            current != expected_binding
            or payload["source_instance_id"] != expected_source_instance_id
        ):
            raise ValueError("Bambu binding changed during pairing")
        _assert_bambu_binding_available(
            payload,
            physical_printer_id,
            serial,
            identity,
        )
        printers = [
            item
            for item in payload["printers"]
            if item["physical_printer_id"] != physical_printer_id
        ]
        printer = dict(current or {})
        if _normalized_bambu_serial(printer.get("serial")) != _normalized_bambu_serial(serial):
            # The saved certificate belongs to a printer, not to its card.
            printer.pop("certificate", None)
        printer.update({
            "physical_printer_id": physical_printer_id,
            "material_system_id": material_system_id,
            "host": host,
            "access_code": access_code,
            "serial": serial,
            "bridge_token": bridge_token,
            "material_write_enabled": selected_material_write,
        })
        printer.pop("bridge_source_instance_id", None)
        if bridge_source_instance_id is not None:
            printer["bridge_source_instance_id"] = bridge_source_instance_id
        printer.pop("device_identity", None)
        if identity is not None:
            printer["device_identity"] = identity
        printers.append(printer)
        if len(printers) > MAX_BAMBU_BRIDGES:
            raise ValueError("too many Bambu bridges")
        payload["printers"] = printers
        save_bambu_config(payload)
        return payload


def remove_bambu_bridge(physical_printer_id, *, expected_binding=...):
    with _BAMBU_CONFIG_LOCK:
        payload = _load_bambu_config_for_mutation()
        current = next((item for item in payload["printers"]
                        if item["physical_printer_id"] == physical_printer_id), None)
        if expected_binding is not ... and current != expected_binding:
            return False
        before = len(payload["printers"])
        payload["printers"] = [
            item
            for item in payload["printers"]
            if item["physical_printer_id"] != physical_printer_id
        ]
        if len(payload["printers"]) != before:
            save_bambu_config(payload)
            return True
        return False


def invalidate_interrupted_bambu_binding(
    physical_printer_id, fresh_bridge_token, previous_payload, *, restore_hardware=False,
):
    """Clear the revoked session after an interrupted pair, keeping LAN state.

    A successful pair replaces the server-side token hash, so restoring the
    previous local token would only manufacture a dead "paired" connection.
    The lifecycle bypass clears the exact fresh token, or the byte-for-byte
    previous binding when persistence had not started yet. A later lifecycle's
    different binding is never touched.
    """
    if (
        not isinstance(physical_printer_id, int)
        or physical_printer_id <= 0
        or not isinstance(fresh_bridge_token, str)
        or not fresh_bridge_token.startswith("fhpb_")
        or not isinstance(previous_payload, dict)
    ):
        return False
    previous_binding = next(
        (
            dict(item)
            for item in previous_payload.get("printers") or []
            if item.get("physical_printer_id") == physical_printer_id
        ),
        None,
    )
    with _BAMBU_CONFIG_LOCK:
        current = _load_bambu_config_for_mutation()
        current_binding = next(
            (
                item
                for item in current["printers"]
                if item.get("physical_printer_id") == physical_printer_id
            ),
            None,
        )
        if current_binding is None:
            return False
        if (
            current_binding.get("bridge_token") != fresh_bridge_token
            and current_binding != previous_binding
        ):
            return False
        if restore_hardware and current_binding.get("bridge_token") == fresh_bridge_token:
            # A recovery identity conflict must not keep the tentative LAN device.
            if previous_binding is None:
                current["printers"].remove(current_binding)
            else:
                current_binding.clear()
                current_binding.update(previous_binding, bridge_token="")
        else:
            current_binding["bridge_token"] = ""
        encoded = json.dumps(current, ensure_ascii=False, indent=2).encode("utf-8")
        _write_bytes_atomic_unchecked(BAMBU_CONFIG_FILE, encoded, mode=0o600)
        return True


def managed_profile_id(json_path, profile, kind):
    pid = preset_id_from_bundle(profile.get("bundle_id")) if isinstance(profile, dict) else None
    if pid is not None:
        return pid
    return _managed_profile_id_from_info(json_path[:-len(".json")] + ".info", kind)


def managed_profile_file_path(folder, name, profile_id, kind):
    stem = safe_filename(name) or ("FilamentHub %s %d" % (kind, int(profile_id)))
    candidate = os.path.join(folder, stem + ".json")
    if not os.path.exists(candidate):
        return candidate
    try:
        with open(candidate, "r", encoding="utf-8") as fh:
            existing = json.load(fh)
        if managed_profile_id(candidate, existing, kind) == int(profile_id):
            return candidate
    except (OSError, ValueError):
        pass
    return os.path.join(
        folder,
        "%s (FH-%s-%d).json" % (stem, kind.capitalize(), int(profile_id)),
    )


def write_managed_profile_info(base, kind, profile_id):
    write_bytes_atomic(
        base + ".info",
        ("sync_info = filamenthub:%s:%d\n" % (kind, int(profile_id))).encode("utf-8"),
    )


def remove_stale_managed_profile_files(folder, profile_id, kind, keep_path):
    with side_effect_transaction():
        return _remove_stale_managed_profile_files_transaction(
            folder, profile_id, kind, keep_path
        )


def _remove_stale_managed_profile_files_transaction(
    folder, profile_id, kind, keep_path
):
    try:
        names = os.listdir(folder)
    except OSError:
        return
    keep = os.path.normcase(os.path.abspath(keep_path))
    for filename in names:
        if not filename.endswith(".json"):
            continue
        path = os.path.join(folder, filename)
        if os.path.normcase(os.path.abspath(path)) == keep:
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                profile = json.load(fh)
        except (OSError, ValueError):
            continue
        if managed_profile_id(path, profile, kind) != int(profile_id):
            continue
        for stale in (path, path[:-len(".json")] + ".info"):
            try:
                os.remove(stale)
            except OSError:
                pass


def repair_local_bundle_parents():
    """Repair legacy FilamentHub files that reference vendor-private parents.

    Only profiles carrying our durable ``bundle_id``/``.info`` identity are
    touched. The change becomes visible on this startup when plugins register
    before user presets are loaded; otherwise Orca picks it up on the next one.
    """
    repaired = 0
    for kind, folder in (
        ("filament", user_filament_dir()),
        ("machine", user_machine_dir()),
        ("process", user_process_dir()),
    ):
        try:
            filenames = os.listdir(folder)
        except OSError:
            continue
        for filename in filenames:
            if not filename.endswith(".json"):
                continue
            path = os.path.join(folder, filename)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    profile = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(profile, dict):
                continue
            if kind == "filament":
                profile_id = managed_preset_id(path, profile)
            else:
                profile_id = managed_profile_id(path, profile, kind)
            if profile_id is None or not _is_internal_fdm_parent(_parent_name(profile)):
                continue
            normalize_local_bundle_parent(profile)
            try:
                write_json_atomic(path, profile)
            except OSError:
                continue
            repaired += 1
    return repaired


def _validated_bundle_entries(bundle, key, kind, maximum):
    entries = bundle.get(key)
    if not isinstance(entries, list) or len(entries) > maximum:
        raise ValueError("Invalid %s profile list" % kind)
    validated = []
    expected_type = "machine" if kind == "machine" else "process"
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid %s profile entry" % kind)
        profile_id = entry.get("id")
        profile = entry.get("profile")
        if (
            isinstance(profile_id, bool)
            or not isinstance(profile_id, int)
            or profile_id <= 0
            or not isinstance(profile, dict)
        ):
            raise ValueError("Invalid %s profile identity" % kind)
        profile = dict(profile)
        name = profile.get("name") or entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid %s profile name" % kind)
        profile_type = profile.get("type")
        if profile_type not in (None, expected_type):
            raise ValueError("Invalid %s profile type" % kind)
        profile["type"] = expected_type
        normalize_local_bundle_parent(profile)
        profile["bundle_id"] = "filamenthub:%d" % profile_id
        rejected = orca_transport_violations(profile)
        if rejected:
            raise ValueError(
                "OrcaSlicer cannot load these %s profile values: %s"
                % (kind, ", ".join(rejected))
            )
        validated.append({"id": profile_id, "name": name.strip(), "profile": profile})
    return validated


MAX_TRACKED_PRINTER_BUNDLES = 100
MAX_TRACKED_RECOVERY_ARTIFACTS = (
    MAX_MACHINE_BUNDLE_PROFILES + MAX_PROCESS_BUNDLE_PROFILES
)


def _empty_printer_bundle_state():
    return {"version": 2, "printers": [], "scopes": []}


def _validated_profile_ids(values, maximum):
    if not isinstance(values, list) or len(values) > maximum:
        return None
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return None
        if value not in result:
            result.append(value)
    return result


def load_printer_bundle_state():
    """Load scoped ownership state; v1 remains readable for local cleanup."""
    try:
        with open(PRINTER_BUNDLE_STATE_FILE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return _empty_printer_bundle_state()
    if not isinstance(payload, dict) or payload.get("version") not in (1, 2):
        return _empty_printer_bundle_state()
    printers = []
    seen = set()
    for item in payload.get("printers") or []:
        if not isinstance(item, dict):
            continue
        physical_id = item.get("physical_printer_id")
        machines = _validated_profile_ids(
            item.get("machine_profile_ids"), MAX_MACHINE_BUNDLE_PROFILES
        )
        processes = _validated_profile_ids(
            item.get("process_profile_ids"), MAX_PROCESS_BUNDLE_PROFILES
        )
        if (
            isinstance(physical_id, bool)
            or not isinstance(physical_id, int)
            or physical_id <= 0
            or physical_id in seen
            or machines is None
            or processes is None
            or (not machines and not processes)
        ):
            continue
        seen.add(physical_id)
        printers.append({
            "physical_printer_id": physical_id,
            "machine_profile_ids": machines,
            "process_profile_ids": processes,
        })
        if len(printers) >= MAX_TRACKED_PRINTER_BUNDLES:
            break
    scopes = []
    if payload.get("version") == 2:
        for raw_scope in payload.get("scopes") or []:
            if not isinstance(raw_scope, dict):
                continue
            owner_user_id = raw_scope.get("owner_user_id")
            source_instance_id = raw_scope.get("source_instance_id")
            account_id = _valid_uuid(raw_scope.get("account_id"))
            server_origin = raw_scope.get("server_origin")
            if (
                isinstance(owner_user_id, bool)
                or not isinstance(owner_user_id, int)
                or owner_user_id <= 0
                or not isinstance(source_instance_id, str)
                or not 16 <= len(source_instance_id) <= 100
                or account_id is None
                or not isinstance(server_origin, str)
                or not server_origin
            ):
                continue
            artifacts = []
            seen_artifacts = set()
            for artifact in raw_scope.get("artifacts") or []:
                if not isinstance(artifact, dict):
                    continue
                kind = artifact.get("kind")
                profile_id = artifact.get("profile_id")
                key = (kind, profile_id)
                content_hash = artifact.get("content_hash")
                name = artifact.get("name")
                if (
                    kind not in ("machine", "process")
                    or isinstance(profile_id, bool)
                    or not isinstance(profile_id, int)
                    or profile_id <= 0
                    or key in seen_artifacts
                    or not isinstance(content_hash, str)
                    or len(content_hash) != 64
                    or not isinstance(name, str)
                ):
                    continue
                seen_artifacts.add(key)
                artifacts.append({
                    "kind": kind,
                    "profile_id": profile_id,
                    "name": name[:200],
                    "content_hash": content_hash,
                })
                if len(artifacts) >= MAX_TRACKED_RECOVERY_ARTIFACTS:
                    break
            scopes.append({
                "server_origin": server_origin.rstrip("/"),
                "owner_user_id": owner_user_id,
                "source_instance_id": source_instance_id,
                "account_id": account_id,
                "artifacts": artifacts,
            })
            if len(scopes) >= 20:
                break
    return {"version": 2, "printers": printers, "scopes": scopes}


def save_printer_bundle_state(payload):
    write_json_atomic(PRINTER_BUNDLE_STATE_FILE, payload, mode=0o600)


def printer_bundle_profile_ids(bundle):
    if not isinstance(bundle, dict):
        raise ValueError("Printer bundle must be a JSON object")
    if bundle.get("format") not in (
        "filamenthub.orcaslicer.printer-bundle",
        "filamenthub.orcaslicer.printer-recovery",
    ) or bundle.get("version") != 1:
        raise ValueError("Unsupported printer bundle format")
    machines = _validated_bundle_entries(
        bundle, "machine_profiles", "machine", MAX_MACHINE_BUNDLE_PROFILES
    )
    processes = _validated_bundle_entries(
        bundle, "process_profiles", "process", MAX_PROCESS_BUNDLE_PROFILES
    )
    if not machines and not processes:
        raise ValueError("Printer bundle has no profiles")
    return {
        "machine": [entry["id"] for entry in machines],
        "process": [entry["id"] for entry in processes],
    }


def remember_installed_printer_bundle(physical_printer_id, profile_ids):
    state = load_printer_bundle_state()
    state["printers"] = [
        item for item in state["printers"]
        if item["physical_printer_id"] != int(physical_printer_id)
    ]
    state["printers"].append({
        "physical_printer_id": int(physical_printer_id),
        "machine_profile_ids": list(profile_ids["machine"]),
        "process_profile_ids": list(profile_ids["process"]),
    })
    if len(state["printers"]) > MAX_TRACKED_PRINTER_BUNDLES:
        state["printers"] = state["printers"][-MAX_TRACKED_PRINTER_BUNDLES:]
    save_printer_bundle_state(state)


def _managed_profile_artifacts(folder, kind):
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    stems = {
        name[:-len(extension)]
        for name in names
        for extension in (".json", ".info")
        if name.endswith(extension)
    }
    artifacts = []
    for stem in stems:
        json_path = os.path.join(folder, stem + ".json")
        info_path = os.path.join(folder, stem + ".info")
        profile = None
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as handle:
                    candidate = json.load(handle)
                if isinstance(candidate, dict):
                    profile = candidate
            except (OSError, ValueError):
                pass
        json_id = (
            preset_id_from_bundle(profile.get("bundle_id"))
            if isinstance(profile, dict) else None
        )
        bundle_value = profile.get("bundle_id") if isinstance(profile, dict) else None
        bundle_claimed = (
            isinstance(bundle_value, str)
            and bundle_value.startswith("filamenthub:")
        )
        info_claimed, info_id = _managed_profile_info_claim(info_path, kind)
        if not bundle_claimed and not info_claimed:
            continue
        claimed = {value for value in (json_id, info_id) if value is not None}
        profile_id = next(iter(claimed)) if len(claimed) == 1 else None
        markers_valid = (
            (not bundle_claimed or json_id is not None)
            and (not info_claimed or info_id is not None)
        )
        artifacts.append({
            "json_path": json_path if os.path.isfile(json_path) else None,
            "info_path": info_path if os.path.isfile(info_path) else None,
            "profile": profile,
            "profile_id": profile_id,
            "healthy": (
                profile is not None
                and profile_id is not None
                and len(claimed) == 1
                and markers_valid
            ),
        })
    return artifacts


def installed_managed_profile_ids(folder, kind):
    return {
        artifact["profile_id"]
        for artifact in _managed_profile_artifacts(folder, kind)
        if artifact["healthy"]
    }


def installed_printer_bundle_ids(physical_printer_ids):
    wanted = set(physical_printer_ids)
    machines = installed_managed_profile_ids(user_machine_dir(), "machine")
    processes = installed_managed_profile_ids(user_process_dir(), "process")
    installed = set()
    for item in load_printer_bundle_state()["printers"]:
        if item["physical_printer_id"] not in wanted:
            continue
        if (
            set(item["machine_profile_ids"]).issubset(machines)
            and set(item["process_profile_ids"]).issubset(processes)
        ):
            installed.add(item["physical_printer_id"])
    return installed


def printer_bundle_profiles_present(profile_ids):
    return (
        set(profile_ids["machine"]).issubset(
            installed_managed_profile_ids(user_machine_dir(), "machine")
        )
        and set(profile_ids["process"]).issubset(
            installed_managed_profile_ids(user_process_dir(), "process")
        )
    )


def remove_installed_printer_bundle(physical_printer_id):
    with side_effect_transaction():
        return _remove_installed_printer_bundle_transaction(physical_printer_id)


def _remove_installed_printer_bundle_transaction(physical_printer_id):
    """Quarantine only FH-owned profiles no other installed printer needs."""
    state = load_printer_bundle_state()
    current = next(
        (
            item for item in state["printers"]
            if item["physical_printer_id"] == int(physical_printer_id)
        ),
        None,
    )
    if current is None:
        return {"machine": 0, "process": 0}

    others = [item for item in state["printers"] if item is not current]
    protected = {
        "machine": {
            profile_id for item in others for profile_id in item["machine_profile_ids"]
        },
        "process": {
            profile_id for item in others for profile_id in item["process_profile_ids"]
        },
    }
    wanted = {
        "machine": set(current["machine_profile_ids"]) - protected["machine"],
        "process": set(current["process_profile_ids"]) - protected["process"],
    }
    counts = {"machine": 0, "process": 0}
    for kind, folder in (
        ("machine", user_machine_dir()),
        ("process", user_process_dir()),
    ):
        for artifact in _managed_profile_artifacts(folder, kind):
            if artifact["profile_id"] not in wanted[kind]:
                continue
            if not _quarantine_managed_preset_artifact(
                artifact,
                "printer-%d-%s-%d" % (
                    int(physical_printer_id), kind, artifact["profile_id"]
                ),
            ):
                raise OSError("could not quarantine managed %s profile" % kind)
            counts[kind] += 1

    state["printers"] = others
    save_printer_bundle_state(state)
    return counts


def prepare_printer_bundle_install(bundle):
    if not isinstance(bundle, dict):
        raise ValueError("Printer bundle must be a JSON object")
    if bundle.get("format") not in (
        "filamenthub.orcaslicer.printer-bundle",
        "filamenthub.orcaslicer.printer-recovery",
    ) or bundle.get("version") != 1:
        raise ValueError("Unsupported printer bundle format")

    machines = _validated_bundle_entries(
        bundle, "machine_profiles", "machine", MAX_MACHINE_BUNDLE_PROFILES
    )
    processes = _validated_bundle_entries(
        bundle, "process_profiles", "process", MAX_PROCESS_BUNDLE_PROFILES
    )
    if not machines and not processes:
        raise ValueError("Printer bundle has no profiles")

    prepared = []
    machine_names = {}
    for entry in machines:
        path = managed_profile_file_path(
            user_machine_dir(), entry["name"], entry["id"], "machine"
        )
        local_name = os.path.basename(path)[:-len(".json")]
        machine_names[entry["profile"].get("name") or entry["name"]] = local_name
        entry["profile"]["name"] = local_name
        entry["profile"]["printer_settings_id"] = local_name
        prepared.append(("machine", entry["id"], path, entry["profile"]))

    for entry in processes:
        path = managed_profile_file_path(
            user_process_dir(), entry["name"], entry["id"], "process"
        )
        local_name = os.path.basename(path)[:-len(".json")]
        entry["profile"]["name"] = local_name
        entry["profile"]["print_settings_id"] = local_name
        compatible = entry["profile"].get("compatible_printers")
        if isinstance(compatible, list):
            entry["profile"]["compatible_printers"] = [
                machine_names.get(str(name), str(name)) for name in compatible
            ]
        prepared.append(("process", entry["id"], path, entry["profile"]))
    return prepared


def install_printer_bundle(
    bundle, physical_printer_id=None, replace_existing_ids=False
):
    with side_effect_transaction():
        return _install_printer_bundle_transaction(
            bundle,
            physical_printer_id=physical_printer_id,
            replace_existing_ids=replace_existing_ids,
        )


def _install_printer_bundle_transaction(
    bundle, physical_printer_id=None, replace_existing_ids=False
):
    profile_ids = printer_bundle_profile_ids(bundle)
    prepared = prepare_printer_bundle_install(bundle)
    confirm_user_preset_folder()
    ensure_bundle_metadata()
    counts = {"machine": 0, "process": 0}
    os.makedirs(user_bundle_dir(), mode=0o700, exist_ok=True)
    # Keep staging on the same volume as the live local bundle: os.replace is
    # atomic only within one filesystem (and Windows rejects cross-volume moves).
    stage_root = tempfile.mkdtemp(prefix=".printer-recovery-", dir=user_bundle_dir())
    staged = []
    backups = []
    installed = []
    try:
        for index, (kind, profile_id, path, profile) in enumerate(prepared):
            stage_base = os.path.join(stage_root, "%03d-%s-%d" % (index, kind, profile_id))
            staged_json = stage_base + ".json"
            staged_info = stage_base + ".info"
            write_json_atomic(staged_json, profile)
            write_managed_profile_info(stage_base, kind, profile_id)
            with open(staged_json, "r", encoding="utf-8") as handle:
                verified = json.load(handle)
            if managed_profile_id(staged_json, verified, kind) != profile_id:
                raise ValueError("Staged managed profile identity mismatch")
            staged.append((kind, profile_id, path, staged_json, staged_info))

        rollback_root = os.path.join(stage_root, "rollback")
        os.makedirs(rollback_root, mode=0o700, exist_ok=True)
        for kind, profile_id, path, staged_json, staged_info in staged:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            target_info = path[:-len(".json")] + ".info"
            replacement_targets = [path, target_info]
            if replace_existing_ids:
                for artifact in _managed_profile_artifacts(
                    os.path.dirname(path), kind
                ):
                    if artifact.get("profile_id") != profile_id:
                        continue
                    replacement_targets.extend(
                        candidate
                        for candidate in (
                            artifact.get("json_path"),
                            artifact.get("info_path"),
                        )
                        if candidate
                    )
            seen_targets = set()
            for target in replacement_targets:
                normalized_target = os.path.normcase(os.path.abspath(target))
                if normalized_target in seen_targets:
                    continue
                seen_targets.add(normalized_target)
                if not os.path.isfile(target):
                    continue
                backup = os.path.join(
                    rollback_root,
                    "%03d-%s" % (len(backups), os.path.basename(target)),
                )
                os.replace(target, backup)
                backups.append((target, backup))
            os.replace(staged_json, path)
            installed.append((path, staged_json))
            os.replace(staged_info, target_info)
            installed.append((target_info, staged_info))
            counts[kind] += 1
        if backups:
            quarantine_root = managed_preset_quarantine_dir()
            os.makedirs(quarantine_root, mode=0o700, exist_ok=True)
            durable_rollback = os.path.join(
                quarantine_root,
                "%s-printer-recovery-replaced-%s" % (
                    time.strftime("%Y%m%d-%H%M%S"),
                    secrets.token_hex(4),
                ),
            )
            os.replace(rollback_root, durable_rollback)
    except Exception:
        for target, staged_path in reversed(installed):
            if os.path.isfile(target):
                try:
                    os.replace(target, staged_path)
                except OSError as exc:
                    fh_log("printer recovery rollback move failed: %r" % exc)
        for target, backup in reversed(backups):
            if os.path.isfile(backup):
                try:
                    os.replace(backup, target)
                except OSError as exc:
                    fh_log("printer recovery rollback restore failed: %r" % exc)
        raise
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
    if physical_printer_id is not None:
        remember_installed_printer_bundle(physical_printer_id, profile_ids)
    return counts


def _managed_profile_content_hash(profile):
    encoded = json.dumps(
        profile,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _recovery_scope_from_bundle(bundle):
    if (
        not isinstance(bundle, dict)
        or bundle.get("format") != "filamenthub.orcaslicer.printer-recovery"
        or bundle.get("version") != 1
    ):
        raise ValueError("Unsupported printer recovery format")
    raw = bundle.get("scope")
    if not isinstance(raw, dict):
        raise ValueError("Printer recovery scope is missing")
    owner_user_id = raw.get("owner_user_id")
    source_instance_id = raw.get("source_instance_id")
    account_id = _valid_uuid(raw.get("account_id"))
    if (
        isinstance(owner_user_id, bool)
        or not isinstance(owner_user_id, int)
        or owner_user_id <= 0
        or not isinstance(source_instance_id, str)
        or not 16 <= len(source_instance_id) <= 100
        or account_id is None
    ):
        raise ValueError("Invalid printer recovery scope")
    return {
        "server_origin": account_origin(),
        "owner_user_id": owner_user_id,
        "source_instance_id": source_instance_id,
        "account_id": account_id,
    }


def _scope_matches(left, right):
    return all(
        left.get(key) == right.get(key)
        for key in (
            "server_origin",
            "owner_user_id",
            "source_instance_id",
            "account_id",
        )
    )


def _recovery_bundle_journal_artifacts(bundle):
    artifacts = []
    seen = set()
    for key, kind, maximum in (
        ("machine_profiles", "machine", MAX_MACHINE_BUNDLE_PROFILES),
        ("process_profiles", "process", MAX_PROCESS_BUNDLE_PROFILES),
    ):
        entries = _validated_bundle_entries(bundle, key, kind, maximum)
        raw_by_id = {
            entry.get("id"): entry
            for entry in bundle.get(key) or []
            if isinstance(entry, dict)
        }
        for entry in entries:
            artifact_key = (kind, entry["id"])
            if artifact_key in seen:
                raise ValueError("Printer recovery contains duplicate profiles")
            seen.add(artifact_key)
            raw = raw_by_id.get(entry["id"]) or {}
            expected_hash = raw.get("content_hash")
            actual_hash = _managed_profile_content_hash(raw.get("profile"))
            if (
                not isinstance(expected_hash, str)
                or len(expected_hash) != 64
                or expected_hash != actual_hash
            ):
                raise ValueError("Printer recovery content hash mismatch")
            artifacts.append({
                "kind": kind,
                "profile_id": entry["id"],
                "name": entry["name"],
                "content_hash": expected_hash,
            })
    if not artifacts:
        raise ValueError("Printer recovery has no profiles")
    return artifacts


def remember_recovered_profiles(scope, artifacts):
    state = load_printer_bundle_state()
    current = next(
        (item for item in state["scopes"] if _scope_matches(item, scope)),
        None,
    )
    if current is None:
        current = dict(scope, artifacts=[])
        state["scopes"].append(current)
    merged = {
        (item["kind"], item["profile_id"]): item
        for item in current["artifacts"]
    }
    for artifact in artifacts:
        merged[(artifact["kind"], artifact["profile_id"])] = dict(artifact)
    current["artifacts"] = list(merged.values())[-MAX_TRACKED_RECOVERY_ARTIFACTS:]
    state["scopes"] = state["scopes"][-20:]
    save_printer_bundle_state(state)


def _assert_recovery_install_is_owned(scope, artifacts):
    """Refuse to adopt or overwrite managed files from an ambiguous scope."""
    wanted = {(item["kind"], item["profile_id"]) for item in artifacts}
    state = load_printer_bundle_state()
    current = next(
        (item for item in state["scopes"] if _scope_matches(item, scope)),
        None,
    )
    current_by_key = {
        (item["kind"], item["profile_id"]): item
        for item in (current or {}).get("artifacts", [])
    }
    foreign_keys = {
        (item["kind"], item["profile_id"])
        for saved_scope in state["scopes"]
        if not _scope_matches(saved_scope, scope)
        for item in saved_scope["artifacts"]
    }
    found = {}
    conflicts = set()
    for kind, folder in (
        ("machine", user_machine_dir()),
        ("process", user_process_dir()),
    ):
        for artifact in _managed_profile_artifacts(folder, kind):
            key = (kind, artifact.get("profile_id"))
            if key not in wanted:
                continue
            found[key] = found.get(key, 0) + 1
            if (
                key not in current_by_key
                or key in foreign_keys
                or not artifact.get("healthy")
            ):
                conflicts.add(key)
    conflicts.update(key for key, count in found.items() if count != 1)
    if conflicts:
        raise ValueError(
            "Conflicting local managed profiles must be removed before recovery"
        )
    return {
        key: current_by_key[key]["content_hash"]
        for key, count in found.items()
        if count == 1 and key in current_by_key
    }


def install_printer_recovery(bundle):
    with side_effect_transaction():
        return _install_printer_recovery_transaction(bundle)


def _install_printer_recovery_transaction(bundle):
    scope = _recovery_scope_from_bundle(bundle)
    if scope["source_instance_id"] != plugin_source_instance_id():
        raise ValueError("Printer recovery belongs to another Orca installation")
    registry = load_profile_identity_registry()
    if scope["account_id"] != registry["account_id"]:
        raise ValueError("Printer recovery belongs to another Orca account")
    artifacts = _recovery_bundle_journal_artifacts(bundle)
    installed_hashes = _assert_recovery_install_is_owned(scope, artifacts)
    unchanged = {
        (item["kind"], item["profile_id"])
        for item in artifacts
        if installed_hashes.get((item["kind"], item["profile_id"]))
        == item["content_hash"]
    }
    write_bundle = dict(bundle)
    write_bundle["machine_profiles"] = [
        item for item in bundle.get("machine_profiles") or []
        if ("machine", item.get("id")) not in unchanged
    ]
    write_bundle["process_profiles"] = [
        item for item in bundle.get("process_profiles") or []
        if ("process", item.get("id")) not in unchanged
    ]
    if write_bundle["machine_profiles"] or write_bundle["process_profiles"]:
        counts = install_printer_bundle(
            write_bundle, replace_existing_ids=True
        )
    else:
        counts = {"machine": 0, "process": 0}
    remember_recovered_profiles(scope, artifacts)
    return scope, [
        dict(
            item,
            unchanged=(item["kind"], item["profile_id"]) in unchanged,
        )
        for item in artifacts
    ], counts


def _recovery_artifact_key(kind, artifact):
    stems = sorted(_artifact_stems(artifact), key=str.casefold)
    encoded = (kind + "\0" + "\0".join(stems)).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:32]


def current_printer_recovery_state(owner_user_id, original_observations=None):
    registry = load_profile_identity_registry()
    save_profile_identity_registry(registry)
    scope = {
        "server_origin": account_origin(),
        "owner_user_id": int(owner_user_id),
        "source_instance_id": plugin_source_instance_id(),
        "account_id": registry["account_id"],
    }
    state = load_printer_bundle_state()
    current = next(
        (item for item in state["scopes"] if _scope_matches(item, scope)),
        None,
    )
    current_by_key = {
        (item["kind"], item["profile_id"]): item
        for item in (current or {}).get("artifacts", [])
    }
    foreign_keys = {
        (item["kind"], item["profile_id"])
        for saved_scope in state["scopes"]
        if not _scope_matches(saved_scope, scope)
        for item in saved_scope["artifacts"]
    }
    artifacts = []
    for kind, folder in (
        ("machine", user_machine_dir()),
        ("process", user_process_dir()),
    ):
        for artifact in _managed_profile_artifacts(folder, kind):
            profile_id = artifact.get("profile_id")
            key = (kind, profile_id)
            journal = current_by_key.get(key)
            ownership = (
                "current"
                if journal is not None
                else "foreign"
                if profile_id is not None and key in foreign_keys
                else "untracked"
            )
            profile = artifact.get("profile")
            artifacts.append({
                "artifactKey": _recovery_artifact_key(kind, artifact),
                "kind": kind,
                "profileId": profile_id,
                "name": (
                    profile.get("name")
                    if isinstance(profile, dict) and isinstance(profile.get("name"), str)
                    else (
                        sorted(_artifact_stems(artifact), key=str.casefold)[0]
                        if _artifact_stems(artifact)
                        else "Managed profile"
                    )
                ),
                "contentHash": journal.get("content_hash") if journal else None,
                "ownership": ownership,
                "healthy": bool(artifact.get("healthy")),
            })
    return {
        "context": scope,
        "artifacts": artifacts,
        "originalObservations": original_observations or {},
    }


def observe_recovery_originals():
    """Read original user profiles on the UI thread without contacting FH."""
    observed = {}
    for kind in ("machine", "process"):
        items, complete = scan_user_profiles_checked(kind)
        if not complete:
            observed[kind] = {"complete": False, "presentLocalProfileIds": []}
            continue
        _account_id, identified, saved = reconcile_local_profile_identities(
            kind, items, authoritative=True
        )
        observed[kind] = {
            "complete": bool(saved),
            "presentLocalProfileIds": [
                item["local_profile_id"] for item in identified
                if item.get("local_profile_id")
            ] if saved else [],
        }
    return observed


def remove_printer_recovery_artifacts(artifact_keys):
    with side_effect_transaction():
        return _remove_printer_recovery_artifacts_transaction(artifact_keys)


def _remove_printer_recovery_artifacts_transaction(artifact_keys):
    wanted = set(artifact_keys)
    removed = []
    failed = []
    for kind, folder in (
        ("machine", user_machine_dir()),
        ("process", user_process_dir()),
    ):
        for artifact in _managed_profile_artifacts(folder, kind):
            artifact_key = _recovery_artifact_key(kind, artifact)
            if artifact_key not in wanted:
                continue
            result = {
                "artifactKey": artifact_key,
                "kind": kind,
                "profileId": artifact.get("profile_id"),
            }
            if _quarantine_managed_preset_artifact(
                artifact, "printer-recovery-%s" % artifact_key
            ):
                removed.append(result)
            else:
                failed.append(result)

    remaining = {
        (kind, artifact.get("profile_id"))
        for kind, folder in (
            ("machine", user_machine_dir()),
            ("process", user_process_dir()),
        )
        for artifact in _managed_profile_artifacts(folder, kind)
        if artifact.get("profile_id") is not None
    }
    state = load_printer_bundle_state()
    for saved_scope in state["scopes"]:
        saved_scope["artifacts"] = [
            item
            for item in saved_scope["artifacts"]
            if (item["kind"], item["profile_id"]) in remaining
        ]
    state["printers"] = [
        dict(
            item,
            machine_profile_ids=[
                profile_id
                for profile_id in item["machine_profile_ids"]
                if ("machine", profile_id) in remaining
            ],
            process_profile_ids=[
                profile_id
                for profile_id in item["process_profile_ids"]
                if ("process", profile_id) in remaining
            ],
        )
        for item in state["printers"]
        if any(
            (kind, profile_id) in remaining
            for kind, ids_key in (
                ("machine", "machine_profile_ids"),
                ("process", "process_profile_ids"),
            )
            for profile_id in item[ids_key]
        )
    ]
    save_printer_bundle_state(state)
    return {"removed": removed, "failed": failed}


def ensure_parent_exists(profile, known_presets):
    """Remove a parent that the local FilamentHub bundle cannot resolve."""
    normalize_local_bundle_parent(profile, known_presets)


def restore_remote_parent_for_upload(profile, preset_id, token):
    """Restore a locally omitted parent before updating the canonical preset."""
    upload = dict(profile)
    inherits = _parent_name(upload)
    if inherits and not _is_internal_fdm_parent(inherits):
        return upload

    status, body = http_get(
        "/presets/%d/export/orcaslicer.json" % int(preset_id), token=token)
    if status != 200:
        return None
    try:
        remote = json.loads(body.decode("utf-8"))
    except (TypeError, ValueError):
        return None
    if not isinstance(remote, dict):
        return None
    remote_parent = _parent_name(remote)
    if remote_parent:
        upload["inherits"] = remote_parent
    else:
        upload.pop("inherits", None)
    return upload


def ensure_filament_colour(profile):
    """Orca colours the filament (swatch and plate) by `filament_colour`, but the
    export currently fills only `default_filament_colour`. Mirror whichever is set
    into the other so the shown colour matches what was picked on FilamentHub."""
    fc = profile.get("filament_colour")
    dc = profile.get("default_filament_colour")
    if not fc and dc:
        profile["filament_colour"] = dc
    elif not dc and fc:
        profile["default_filament_colour"] = fc


# --------------------------------------------------------------------------- #
# HTTP (stdlib only). Returns (status, bytes).
# --------------------------------------------------------------------------- #
# Headers that authenticate this workstation or a local printer. They travel as
# urllib "unredirected" headers: sent to the requested origin and left out of
# any request a redirect creates, so no response can forward them elsewhere.
# urllib itself drops a request body on 301/302/303 and refuses to follow
# 307/308 for anything but GET and HEAD.
_CREDENTIAL_HEADERS = frozenset({
    "authorization",
    "x-filamenthub-bridge-token",
    "x-api-key",
    # The access code of an Elegoo Centauri Carbon 2.
    "x-token",
})


def _plugin_request(url, data=None, headers=None, method="GET"):
    """Build a request whose credentials stay with the requested origin."""
    request = urllib.request.Request(url, data=data, method=method)
    for name, value in (headers or {}).items():
        if name.lower() in _CREDENTIAL_HEADERS:
            request.add_unredirected_header(name, value)
        else:
            request.add_header(name, value)
    return request


def _urlopen_noted(request, timeout):
    """Open a request; a failure before any HTTP answer is logged with its cause."""
    try:
        response = urllib.request.urlopen(request, timeout=timeout, context=_SSL_CTX)
    except urllib.error.HTTPError:
        note_network_answer(request.full_url)
        raise
    except (OSError, ValueError) as exc:
        note_network_failure(request.full_url, exc)
        raise
    note_network_answer(request.full_url)
    return response


def _urlopen_authorized(request, timeout):
    with external_operation():
        pass
    return _urlopen_noted(request, timeout)


def http_get(path, token=None):
    headers = {"Accept": "application/json", "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = _plugin_request(API_BASE + path, headers=headers, method="GET")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return 0, str(exc).encode("utf-8", errors="replace")


def http_post_json(path, token, payload):
    data = json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = _plugin_request(API_BASE + path, data=data, headers=headers, method="POST")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return 0, str(exc).encode("utf-8", errors="replace")


def http_patch(path, token):
    headers = {"Accept": "application/json",
               "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = _plugin_request(API_BASE + path, data=b"", headers=headers, method="PATCH")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return 0, str(exc).encode("utf-8", errors="replace")


def begin_filament_sync_report(token, device_fingerprint):
    """Reserve the next version on the existing device sync contour."""
    status, body = http_post_json(
        "/orcaslicer/sync-plan",
        token,
        {
            "device_fingerprint": device_fingerprint,
            "preset_type": "filament",
            "include_changes": False,
            "chunked_report": True,
        },
    )
    if status != 200:
        fh_log("sync observation plan rejected: status=%s" % status)
        return None
    try:
        response = json.loads(body.decode("utf-8")) or {}
        sync_version = response.get("sync_version")
        report_id = str(uuid.UUID(str(response.get("report_id"))))
    except (AttributeError, UnicodeDecodeError, ValueError):
        sync_version = None
        report_id = None
    if not isinstance(sync_version, int) or sync_version < 1 or not report_id:
        fh_log("sync observation plan returned no usable report")
        return None
    return sync_version, report_id


def complete_filament_sync_report(
    token,
    device_fingerprint,
    sync_version,
    report_id,
    results,
):
    """Send retry-safe chunks without exposing paths or raw exceptions."""
    chunks = [
        results[offset:offset + SYNC_REPORT_CHUNK_SIZE]
        for offset in range(0, len(results), SYNC_REPORT_CHUNK_SIZE)
    ] or [[]]
    chunk_count = len(chunks)
    retryable_statuses = {0, 408, 425, 429, 500, 502, 503, 504}
    for chunk_index, chunk_results in enumerate(chunks):
        payload = {
            "device_fingerprint": device_fingerprint,
            "sync_version": sync_version,
            "report_id": report_id,
            "chunk_index": chunk_index,
            "chunk_count": chunk_count,
            "results": chunk_results,
        }
        accepted = None
        last_status = 0
        for attempt in range(SYNC_REPORT_CHUNK_RETRIES):
            last_status, body = http_post_json(
                "/orcaslicer/sync-complete/chunk",
                token,
                payload,
            )
            if last_status == 200:
                try:
                    candidate = json.loads(body.decode("utf-8")) or {}
                except (AttributeError, UnicodeDecodeError, ValueError):
                    candidate = None
                if (
                    isinstance(candidate, dict)
                    and candidate.get("sync_version") == sync_version
                    and candidate.get("report_id") == report_id
                    and candidate.get("chunk_index") == chunk_index
                    and candidate.get("chunk_count") == chunk_count
                ):
                    accepted = candidate
                    break
            if (
                last_status not in retryable_statuses
                or attempt + 1 >= SYNC_REPORT_CHUNK_RETRIES
            ):
                break
            time.sleep(SYNC_REPORT_RETRY_SECONDS * (2 ** attempt))
        if accepted is None:
            fh_log(
                "sync observation chunk %d/%d rejected: status=%s"
                % (chunk_index + 1, chunk_count, last_status)
            )
            return False
        if chunk_index + 1 == chunk_count and not accepted.get("complete"):
            fh_log("sync observation report remained incomplete after final chunk")
            return False
    return True


def mark_sync_report_failed(contours, overall_status):
    """Make a failed device report explicit without hiding local sync results."""
    if overall_status == "success":
        overall_status = "warning"
    for item in contours:
        if item.get("kind") != "filament":
            continue
        if item.get("status") == "success":
            item["status"] = "warning"
        item["summary"] = "%s, %s" % (
            item.get("summary") or ui_text("summaryNothing"),
            ui_text("summaryReportFailed"),
        )
        break
    return overall_status


def _bridge_retry_after_seconds(headers):
    """Read how long the server asked this adapter to wait, in seconds.

    FilamentHub answers a throttled bridge with a numeric Retry-After, so the
    HTTP-date form is not parsed: an unreadable value simply leaves the caller
    on its own backoff.
    """
    raw_value = headers.get("Retry-After") if headers is not None else None
    try:
        return max(0.0, float(raw_value))
    except (TypeError, ValueError):
        return None


def http_post_bridge_json(path, bridge_token, payload):
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
        "X-FilamentHub-Bridge-Token": bridge_token,
    }
    req = _plugin_request(API_BASE + path, data=data, headers=headers, method="POST")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp), None
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES), _bridge_retry_after_seconds(exc.headers)
    except (OSError, ValueError, urllib.error.URLError):
        return 0, b"", None


def http_get_bridge_json(path, bridge_token):
    headers = {
        "Accept": "application/json",
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
        "X-FilamentHub-Bridge-Token": bridge_token,
    }
    req = _plugin_request(API_BASE + path, headers=headers, method="GET")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError):
        return 0, b""


def _http_delete_bridge(path, bridge_token, allow_retired_generation=False):
    headers = {
        "Accept": "application/json",
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
        "X-FilamentHub-Bridge-Token": bridge_token,
    }
    req = _plugin_request(API_BASE + path, headers=headers, method="DELETE")
    try:
        opener = (
            _urlopen_noted(req, HTTP_TIMEOUT)
            if allow_retired_generation
            else _urlopen_authorized(req, HTTP_TIMEOUT)
        )
        with opener as resp:
            return resp.getcode()
    except urllib.error.HTTPError as exc:
        return exc.code
    except (OSError, ValueError, urllib.error.URLError):
        return 0


def http_delete_bridge(path, bridge_token):
    return _http_delete_bridge(path, bridge_token)


_BAMBU_REVOKE_LOCK = threading.RLock()


def _valid_fresh_bridge_token(bridge_token):
    return (
        isinstance(bridge_token, str)
        and bridge_token.startswith("fhpb_")
        and len(bridge_token) <= 256
    )


def _normalize_bridge_recovery_code(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    matched = re.fullmatch(r"FHR-([0-9a-f]{64})", value.strip(), flags=re.IGNORECASE)
    return "FHR-" + matched[1].lower() if matched else None


def _valid_bridge_setup_code(value: object) -> bool:
    return bool(_normalize_bridge_recovery_code(value)) or (
        isinstance(value, str) and 8 <= len(value) <= 32
    )


def _valid_bridge_source(value: object) -> bool:
    return isinstance(value, str) and value == value.strip() and 16 <= len(value) <= 100


def _bridge_binding_source(binding, local_source: str) -> str:
    saved = binding.get("bridge_source_instance_id")
    return saved if _valid_bridge_source(saved) else local_source


def _bridge_binding_source_field(binding) -> dict:
    saved = binding.get("bridge_source_instance_id")
    return {"bridge_source_instance_id": saved} if _valid_bridge_source(saved) else {}


def _recover_orca_bridge(
    code: str, provider: str, physical_printer_id: int, material_system_id: int,
    expected_source: str | None = None,
) -> dict | None:
    normalized = _normalize_bridge_recovery_code(code)
    if (
        not normalized
        or type(physical_printer_id) is not int or physical_printer_id <= 0
        or type(material_system_id) is not int or material_system_id <= 0
        or (expected_source is not None and not _valid_bridge_source(expected_source))
    ):
        return None
    payload = {
        "recovery_code": normalized,
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "provider": provider,
        "transport": "orca_plugin_lan",
        "plugin_version": PLUGIN_VERSION,
    }
    if expected_source is not None:
        payload["source_instance_id"] = expected_source
    status, body = http_post_json("/printer-bridge/recover", "", payload)
    recovered = _decode_json_object(body) if status == 200 else None
    if not isinstance(recovered, dict):
        return None
    source = recovered.get("source_instance_id")
    key = recovered.get("printer_discovery_key")
    if (
        not _valid_fresh_bridge_token(recovered.get("bridge_token"))
        or not _valid_bridge_source(source)
        or (expected_source is not None and source != expected_source)
        or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
        or type(recovered.get("physical_printer_id")) is not int
        or recovered["physical_printer_id"] != physical_printer_id
        or type(recovered.get("material_system_id")) is not int
        or recovered["material_system_id"] != material_system_id
        or recovered.get("provider") != provider
        or recovered.get("transport") != "orca_plugin_lan"
    ):
        # This response did not prove which connector the credential belongs to.
        return None
    return recovered


def _find_local_bridge_binding(bindings, physical_printer_id):
    return next((entry for entry in bindings if entry["physical_printer_id"] == physical_printer_id), None)


def _request_orca_bridge(
    code, provider, physical_printer_id, material_system_id, local_source, capabilities, previous,
):
    if _normalize_bridge_recovery_code(code):
        expected_source = _bridge_binding_source(previous, local_source) if previous else None
        return _recover_orca_bridge(code, provider, physical_printer_id, material_system_id, expected_source)
    status, body = http_post_json(
        "/printer-bridge/pair", "", {
            "pairing_code": code,
            "provider": provider,
            "transport": "orca_plugin_lan",
            "source_instance_id": local_source,
            "plugin_version": PLUGIN_VERSION,
            "capabilities": capabilities,
        }
    )
    return _decode_json_object(body) if status == 200 else None


def _load_pending_bambu_revokes(now=None):
    """Read bounded compensation state without exposing tokens to diagnostics."""
    now = time.time() if now is None else float(now)
    try:
        if os.path.getsize(BAMBU_REVOKE_FILE) > BAMBU_REVOKE_STATE_MAX_BYTES:
            return []
        with open(BAMBU_REVOKE_FILE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, TypeError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    entries = []
    seen = set()
    for raw in payload.get("pending") or []:
        if not isinstance(raw, dict):
            continue
        token = raw.get("token")
        created_at = raw.get("created_at")
        next_retry_at = raw.get("next_retry_at")
        attempts = raw.get("attempts")
        if (
            not _valid_fresh_bridge_token(token)
            or token in seen
            or isinstance(created_at, bool)
            or not isinstance(created_at, (int, float))
            or not 0 < created_at < float("inf")
            or isinstance(next_retry_at, bool)
            or not isinstance(next_retry_at, (int, float))
            or not 0 <= next_retry_at < float("inf")
            or isinstance(attempts, bool)
            or not isinstance(attempts, int)
            or not 0 <= attempts <= 10000
        ):
            continue
        seen.add(token)
        entries.append({
            "token": token,
            "created_at": float(created_at),
            "next_retry_at": float(next_retry_at),
            "attempts": attempts,
        })
        if len(entries) >= BAMBU_REVOKE_MAX_PENDING:
            break
    return entries


def _write_pending_bambu_revokes(entries):
    """Persist only exact fresh tokens plus bounded retry metadata.

    This is a narrow lifecycle compensation, so it intentionally uses the
    unchecked atomic writer after validating every field above. It never stores
    a caller-supplied endpoint, printer address, access code or account token.
    """
    payload = {"version": 1, "pending": entries[:BAMBU_REVOKE_MAX_PENDING]}
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    _write_bytes_atomic_unchecked(BAMBU_REVOKE_FILE, encoded, mode=0o600)


def queue_fresh_bambu_revoke(bridge_token, now=None, attempts=None):
    if not _valid_fresh_bridge_token(bridge_token):
        return False
    now = time.time() if now is None else float(now)
    attempt_count = BAMBU_REVOKE_ATTEMPTS if attempts is None else int(attempts)
    attempt_count = min(max(attempt_count, 0), 10000)
    with _BAMBU_REVOKE_LOCK:
        entries = _load_pending_bambu_revokes(now)
        existing = next(
            (item for item in entries if item["token"] == bridge_token), None
        )
        if existing is None:
            if len(entries) >= BAMBU_REVOKE_MAX_PENDING:
                return False
            existing = {
                "token": bridge_token,
                "created_at": now,
                "next_retry_at": now + BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS,
                "attempts": attempt_count,
            }
            entries.append(existing)
        else:
            existing["attempts"] = max(existing["attempts"], attempt_count)
        try:
            _write_pending_bambu_revokes(entries)
        except OSError:
            return False
    wake_pending_bambu_revoke_scheduler()
    return True


def can_queue_fresh_bambu_revoke(now=None):
    now = time.time() if now is None else float(now)
    with _BAMBU_REVOKE_LOCK:
        return len(_load_pending_bambu_revokes(now)) < BAMBU_REVOKE_MAX_PENDING


def discard_pending_bambu_revoke(bridge_token, now=None):
    if not _valid_fresh_bridge_token(bridge_token):
        return False
    now = time.time() if now is None else float(now)
    with _BAMBU_REVOKE_LOCK:
        entries = _load_pending_bambu_revokes(now)
        kept = [item for item in entries if item["token"] != bridge_token]
        if len(kept) == len(entries):
            return False
        try:
            _write_pending_bambu_revokes(kept)
        except OSError:
            return False
    return True


def _try_revoke_fresh_bridge_token(bridge_token, authorize=None):
    status = 0
    for _attempt in range(BAMBU_REVOKE_ATTEMPTS):
        if authorize is not None:
            authorize()
        status = _http_delete_bridge(
            "/printer-bridge/connection",
            bridge_token,
            allow_retired_generation=True,
        )
        if status in {204, 401}:
            break
    return status


def revoke_fresh_bridge_token(bridge_token):
    """Compensate one just-accepted pair even if its worker was unloaded.

    This bypass is deliberately limited to the fixed connection endpoint and a
    newly returned bridge credential. Stored/user-selected connections still
    use ``http_delete_bridge`` and cannot be removed by a retired generation.
    A failed bounded attempt is retained in private state for a later lifecycle.
    """
    if not _valid_fresh_bridge_token(bridge_token):
        return 0
    status = _try_revoke_fresh_bridge_token(bridge_token)
    if status in {204, 401}:
        discard_pending_bambu_revoke(bridge_token)
    else:
        queue_fresh_bambu_revoke(bridge_token)
    return status


def retry_pending_bambu_revokes(now=None, authorize=None):
    """Retry due exact-token compensations and merge concurrent queue writes."""
    now = time.time() if now is None else float(now)
    with _BAMBU_REVOKE_LOCK:
        snapshot = _load_pending_bambu_revokes(now)
    updates = {}
    for entry in snapshot:
        if entry["next_retry_at"] > now:
            continue
        try:
            status = _try_revoke_fresh_bridge_token(
                entry["token"], authorize=authorize
            )
        except PluginLifecycleStopped:
            break
        if status in {204, 401}:
            updates[entry["token"]] = None
            continue
        attempts = min(entry["attempts"] + BAMBU_REVOKE_ATTEMPTS, 10000)
        exponent = min(attempts // BAMBU_REVOKE_ATTEMPTS, 12)
        delay = min(
            BAMBU_REVOKE_BACKOFF_INITIAL_SECONDS * (2 ** exponent),
            BAMBU_REVOKE_BACKOFF_MAX_SECONDS,
        )
        updates[entry["token"]] = {
            **entry,
            "attempts": attempts,
            "next_retry_at": now + delay,
        }
    with _BAMBU_REVOKE_LOCK:
        current = _load_pending_bambu_revokes(now)
        merged = {item["token"]: item for item in current}
        for token, update in updates.items():
            if update is None:
                merged.pop(token, None)
            elif token in merged:
                merged[token] = update
        entries = list(merged.values())
        try:
            _write_pending_bambu_revokes(entries)
        except OSError:
            return {"retried": len(updates), "remaining": len(current)}
    return {"retried": len(updates), "remaining": len(entries)}


def _next_pending_bambu_revoke_at(now=None):
    now = time.time() if now is None else float(now)
    with _BAMBU_REVOKE_LOCK:
        entries = _load_pending_bambu_revokes(now)
    if not entries:
        return None
    return min(item["next_retry_at"] for item in entries)


class BambuRevokeScheduler:
    """Own one cancellable timer for the nearest durable compensation retry."""

    def __init__(self):
        self._lock = threading.RLock()
        self._timer = None
        self._generation = 0
        self._active = False
        self._running = False

    def _schedule_locked(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._active or self._running:
            return
        retry_at = _next_pending_bambu_revoke_at()
        if retry_at is None:
            return
        if not background_threads_permitted():
            _DEFERRED_BACKGROUND.add("bambu revoke retry")
            return
        generation = self._generation
        timer = threading.Timer(
            min(
                max(0.0, retry_at - time.time()),
                BAMBU_REVOKE_BACKOFF_MAX_SECONDS,
            ),
            self._fire,
            args=(generation,),
        )
        timer.name = "filamenthub-bambu-revoke"
        timer.daemon = True
        if not start_audited_thread(timer, "Bambu revoke retry"):
            return
        self._timer = timer

    def start(self):
        with self._lock:
            if self._active:
                self._schedule_locked()
                return False
            self._active = True
            self._generation += 1
            self._schedule_locked()
            return True

    def stop(self):
        with self._lock:
            self._active = False
            self._generation += 1
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    def wake(self):
        with self._lock:
            if not self._active:
                return False
            self._schedule_locked()
            return True

    def _fire(self, generation):
        with self._lock:
            if not self._active or generation != self._generation:
                return
            self._timer = None
            self._running = True
        try:
            retry_pending_bambu_revokes(
                authorize=lambda: self._authorize_retry(generation)
            )
        finally:
            with self._lock:
                self._running = False
                if self._active:
                    self._schedule_locked()

    def _authorize_retry(self, generation):
        """Authorize one DELETE start without holding the lock during I/O."""
        with self._lock:
            if not self._active or generation != self._generation:
                raise PluginLifecycleStopped(
                    "Bambu revoke scheduler generation has stopped"
                )


BAMBU_REVOKE_SCHEDULER = BambuRevokeScheduler()


def wake_pending_bambu_revoke_scheduler():
    """Reschedule only while this plugin lifecycle remains loaded."""
    runtime_lock = globals().get("_PLUGIN_RUNTIME_LOCK")
    if runtime_lock is None:
        return False
    with runtime_lock:
        if not globals().get("_PLUGIN_RUNTIME_ACTIVE", False):
            return False
        return BAMBU_REVOKE_SCHEDULER.wake()


def http_post_file(path, token, file_path, field="file", file_name=""):
    """Send one file to FilamentHub the way a browser upload would.

    The G-code never passes through the page: it goes from this machine straight
    to the server, so a 25 MB slice costs nothing in the WebView.
    """
    ensure_worker_generation_active()
    boundary = "----FilamentHub" + secrets.token_hex(16)
    name = file_name or os.path.basename(file_path)
    crlf = chr(13) + chr(10)
    with open(file_path, "rb") as fh:
        content = fh.read()
    head = (
        "--" + boundary + crlf
        + 'Content-Disposition: form-data; name="' + field + '"; filename="' + name + '"' + crlf
        + "Content-Type: application/octet-stream" + crlf + crlf
    )
    tail = crlf + "--" + boundary + "--" + crlf
    body = head.encode("utf-8") + content + tail.encode("utf-8")
    return _send_multipart(path, token, boundary, body)


def _send_multipart(path, token, boundary, body, max_response_bytes=MAX_RESPONSE_BYTES):
    headers = {
        "Accept": "application/json",
        "Content-Type": "multipart/form-data; boundary=" + boundary,
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    req = _plugin_request(API_BASE + path, data=body, headers=headers, method="POST")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT * 4) as resp:
            payload = resp.read(max_response_bytes + 1)
            if len(payload) > max_response_bytes:
                raise ValueError("FilamentHub response exceeds %d bytes" % max_response_bytes)
            return resp.getcode(), payload
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return 0, str(exc).encode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Slice excerpts. The site needs the slicer's summary and configuration at the
# ends of a G-code file (or a few metadata entries of a sliced 3MF) plus the
# totals of every move. All of it is cut out here, so the whole file, often
# hundreds of megabytes, never leaves this computer.
#
# The cut mirrors frontend/src/utils/gcodeExcerpt.ts and the contract read by
# backend/app/services/calculator_gcode_excerpt_service.py.
# --------------------------------------------------------------------------- #
_MIB = 1024 * 1024
_SLICE_WHOLE_BYTES = 5 * _MIB
_SLICE_HEAD_BYTES = 1 * _MIB
_SLICE_TAIL_BYTES = 4 * _MIB
_SLICE_REQUEST_BYTES = 24 * _MIB
_SLICE_REQUEST_OVERHEAD = 256 * 1024 + 64 * 1024
_SLICE_READ_CHUNK = 1 * _MIB
_SLICE_DECOMPRESSED_LIMIT = 2048 * _MIB
_SLICE_RESPONSE_BYTES = 16 * _MIB
_SLICE_SUPPORTED_NAMES = (".gcode.3mf", ".gcode.gz", ".gcode", ".txt")
_SLICE_ENTRY_RULES = (
    (re.compile(r"metadata/slice_info\.config"), 2 * _MIB, False),
    (re.compile(r"metadata/project_settings\.config"), 4 * _MIB, False),
    (re.compile(r"metadata/model_settings\.config"), 1 * _MIB, False),
    (re.compile(r"metadata/plate_\d{1,6}\.json"), 1 * _MIB, False),
    (re.compile(r"metadata/plate_\d{1,6}(?:_small)?\.png"), 8 * _MIB, True),
)
_SLICE_PLATE_GCODE_RE = re.compile(r"metadata/plate_(\d{1,6})\.gcode")
_SLICE_SLICE_INFO_PATH = "metadata/slice_info.config"
_SLICE_ERR_INVALID = "ERR_GCODE_EXCERPT_INVALID"
_SLICE_ERR_TOO_LARGE = "ERR_GCODE_EXCERPT_TOO_LARGE"
_SLICE_ERR_UNSUPPORTED = "ERR_GCODE_UNSUPPORTED_FILE"


class SliceExcerptError(Exception):
    """The slice cannot be cut into a request the site accepts; `code` is an apiErrors key."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class SliceToolpathLimit(Exception):
    """The file is valid G-code, but its summary would not fit the contract with the site."""


# Everything `str.splitlines` ends a line on, so a line is the same line here as on the site.
_SLICE_LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85  ")
_SLICE_SUPPORT_ROLE_RE = re.compile(
    r"^(?:TYPE|FEATURE):\s*(Support(?:\s+interface)?)\s*$", re.IGNORECASE
)
_SLICE_LABEL_START_RE = re.compile(r"^start printing object, unique label id: *([0-9]+)$")
_SLICE_LABEL_STOP_RE = re.compile(r"^stop printing object, unique label id: *([0-9]+)$")
_SLICE_LABEL_NAME_RE = re.compile(r"^stop printing object (.+) id:([0-9]+) copy ([0-9]+)$")
_SLICE_OBJECT_NAME_RE = re.compile(r"\bNAME=([^\s]+)", re.IGNORECASE)
_SLICE_EXCLUDE_START_RE = re.compile(r"^EXCLUDE_OBJECT_START\b.*?\bNAME=([^\s]+)", re.IGNORECASE)
_SLICE_EXCLUDE_END_RE = re.compile(r"^EXCLUDE_OBJECT_END\b", re.IGNORECASE)
_SLICE_NUMBER = r"-?(?:\d+(?:\.\d*)?|\.\d+)"
_SLICE_MOVE_RE = re.compile(r"^(?:G0|G1|G2|G3)\b.*?\bE(" + _SLICE_NUMBER + ")", re.IGNORECASE)
_SLICE_RESET_RE = re.compile(r"^G92\b.*?\bE(" + _SLICE_NUMBER + ")", re.IGNORECASE)
_SLICE_TOOL_RE = re.compile(r"^T(\d+)\b", re.IGNORECASE)
_SLICE_TOOLPATH_VERSION = 1
_SLICE_TOOLPATH_TOOLS = 256
_SLICE_TOOLPATH_ROLES = 64
_SLICE_TOOLPATH_OBJECTS = 1024
_SLICE_TOOLPATH_NAME_CHARS = 200
_SLICE_TOOLPATH_TOOL_INDEX = 65535
_SLICE_TOOLPATH_LINE_CHARS = 4 * _MIB
_SLICE_TOOLPATH_PAYLOAD_BYTES = 256 * 1024


class SliceToolpathWalker:
    """Totals of every move of a sliced file, in constant memory.

    The line walk is `ToolpathEvidence.consume` of
    backend/app/services/calculator_gcode_parser.py, which the plugin cannot
    import. tests/test_slicing_storage.py runs both over the shared parity
    fixtures, so a change on one side that is not made on the other fails.
    The limits are the ones the site enforces on the summary it receives.
    """

    def __init__(self):
        self._relative_extrusion = False
        self._current_tool = 0
        self._observed_tool = None
        self._observed_toolchange_count = 0
        self._current_role = "unclassified"
        self._current_object = None
        self._current_label = None
        self._last_absolute_e = {}
        self._retraction_debt = {}
        self._by_tool_role = {}
        self._by_tool_object = {}
        self._by_tool_label = {}
        self._object_names = {}
        self._support_roles = {}
        self._labels = {}
        self._label_names = {}
        self._carry = ""

    def push(self, text):
        """Feed the next piece of text; pieces may end anywhere, even inside a line end."""
        if self._carry:
            text = self._carry + text
            self._carry = ""
        if not text:
            return
        # A "\r" at the edge may be half of "\r\n"; the next piece settles it.
        held = ""
        if text.endswith("\r"):
            text, held = text[:-1], "\r"
        lines = text.splitlines()
        if text and text[-1] not in _SLICE_LINE_BREAKS:
            self._carry = lines.pop() + held
            if len(self._carry) > _SLICE_TOOLPATH_LINE_CHARS:
                raise SliceToolpathLimit("line")
        else:
            self._carry = held
        consume = self._consume
        for line in lines:
            consume(line.strip())

    def finish(self):
        """Read what is left and return the summary the site expects."""
        for line in self._carry.splitlines():
            self._consume(line.strip())
        self._carry = ""
        self._settle_labels()
        return {
            "version": _SLICE_TOOLPATH_VERSION,
            "extrusion_by_tool_role": {
                str(tool): dict(self._by_tool_role[tool]) for tool in sorted(self._by_tool_role)
            },
            "extrusion_by_tool_object": {
                str(tool): dict(self._by_tool_object[tool])
                for tool in sorted(self._by_tool_object)
            },
            "observed_tool": self._observed_tool,
            "observed_toolchange_count": self._observed_toolchange_count,
            "object_names": list(self._object_names),
            "support_roles": list(self._support_roles),
        }

    @staticmethod
    def _checked_name(name):
        if len(name) > _SLICE_TOOLPATH_NAME_CHARS:
            raise SliceToolpathLimit("name")
        return name

    @staticmethod
    def _add(amounts, name, consumed, limit, reason):
        previous = amounts.get(name)
        if previous is None:
            if len(amounts) >= limit:
                raise SliceToolpathLimit(reason)
            SliceToolpathWalker._checked_name(name)
            previous = 0.0
        total = previous + consumed
        if total == math.inf:
            raise SliceToolpathLimit("value")
        amounts[name] = total

    def _add_object_name(self, name):
        if name in self._object_names:
            return
        if len(self._object_names) >= _SLICE_TOOLPATH_OBJECTS:
            raise SliceToolpathLimit("objects")
        self._object_names[self._checked_name(name)] = None

    def _consume(self, stripped):
        if not stripped:
            return

        if stripped[0] == ";":
            comment = stripped[1:].lstrip()
            first = comment[:1]
            if first in ("T", "t"):
                if comment[:5].lower() == "type:":
                    self._set_role(comment, 5)
            elif first in ("F", "f"):
                if comment[:8].lower() == "feature:":
                    self._set_role(comment, 8)
            elif first == "s":
                self._consume_label_marker(comment)
            return

        if ";" in stripped:
            command = stripped.split(";", 1)[0].strip()
            if not command:
                return
        else:
            command = stripped

        head = command[0]
        if head in "Mm":
            upper_command = command.upper()
            if upper_command == "M82":
                self._relative_extrusion = False
            elif upper_command == "M83":
                self._relative_extrusion = True
            return

        if head in "Ee":
            start_match = _SLICE_EXCLUDE_START_RE.match(command)
            if start_match:
                self._current_object = start_match.group(1)
            elif _SLICE_EXCLUDE_END_RE.match(command):
                self._current_object = None
            elif stripped[:21].upper() == "EXCLUDE_OBJECT_DEFINE":
                name_match = _SLICE_OBJECT_NAME_RE.search(stripped)
                if name_match:
                    self._add_object_name(name_match.group(1))
            return

        if head in "Tt":
            tool_match = _SLICE_TOOL_RE.match(command)
            if tool_match:
                next_tool = int(tool_match.group(1))
                if next_tool > _SLICE_TOOLPATH_TOOL_INDEX:
                    raise SliceToolpathLimit("tool_index")
                if self._observed_tool is not None and next_tool != self._observed_tool:
                    self._observed_toolchange_count += 1
                self._observed_tool = next_tool
                self._current_tool = next_tool
            return

        if head not in "Gg":
            return

        if command[1:3] == "92":
            reset_match = _SLICE_RESET_RE.match(command)
            if reset_match:
                self._last_absolute_e[self._current_tool] = float(reset_match.group(1))
            return

        # Only a move that names an extruder axis can match; checking for the
        # letter first keeps the regex off the bulk of a file's lines.
        if "E" not in command and "e" not in command:
            return
        move_match = _SLICE_MOVE_RE.match(command)
        if not move_match:
            return

        tool = self._current_tool
        extrusion_value = float(move_match.group(1))
        if self._relative_extrusion:
            delta = extrusion_value
        else:
            delta = extrusion_value - self._last_absolute_e.get(tool, 0.0)
            self._last_absolute_e[tool] = extrusion_value

        debt = self._retraction_debt.get(tool, 0.0)
        if delta < 0:
            self._retraction_debt[tool] = debt + abs(delta)
            return
        if delta <= 0:
            return

        recovery = min(debt, delta)
        self._retraction_debt[tool] = max(0.0, debt - recovery)
        consumed = delta - recovery
        if consumed <= 0:
            return

        roles = self._by_tool_role.get(tool)
        if roles is None:
            if len(self._by_tool_role) >= _SLICE_TOOLPATH_TOOLS:
                raise SliceToolpathLimit("tools")
            roles = self._by_tool_role[tool] = {}
        self._add(roles, self._current_role, consumed, _SLICE_TOOLPATH_ROLES, "roles")
        if self._current_label is not None:
            labels = self._by_tool_label.setdefault(tool, {})
            self._add(labels, self._current_label, consumed, _SLICE_TOOLPATH_OBJECTS, "objects")
        elif self._current_object is not None:
            objects = self._by_tool_object.setdefault(tool, {})
            self._add(objects, self._current_object, consumed, _SLICE_TOOLPATH_OBJECTS, "objects")

    def _set_role(self, comment, prefix_length):
        role = comment[prefix_length:].strip().lower()
        if not role:
            return
        self._current_role = role
        if role.startswith("support"):
            match = _SLICE_SUPPORT_ROLE_RE.match(comment)
            if match:
                name = match.group(1).lower()
                if name not in self._support_roles:
                    if len(self._support_roles) >= _SLICE_TOOLPATH_ROLES:
                        raise SliceToolpathLimit("support_roles")
                    self._support_roles[self._checked_name(name)] = None

    def _consume_label_marker(self, comment):
        if comment.startswith("start printing object, unique label id:"):
            match = _SLICE_LABEL_START_RE.match(comment)
            if match:
                self._current_label = match.group(1).lstrip("0") or "0"
                if self._current_label not in self._labels:
                    if len(self._labels) >= _SLICE_TOOLPATH_OBJECTS:
                        raise SliceToolpathLimit("objects")
                    self._labels[self._current_label] = None
        elif comment.startswith("stop printing object"):
            if _SLICE_LABEL_STOP_RE.match(comment):
                self._current_label = None
            elif self._current_label is not None:
                match = _SLICE_LABEL_NAME_RE.match(comment)
                if match:
                    # Same shape as an EXCLUDE_OBJECT name, so copies of a part group as one.
                    self._label_names.setdefault(
                        self._current_label,
                        "%s_id_%s_copy_%s" % match.groups(),
                    )

    def _settle_labels(self):
        """Fold the label-keyed counts into the object counts under the names the file gave."""
        if not self._labels and not self._by_tool_label:
            return
        raw_names = {
            label: self._label_names.get(label, "label %s" % label) for label in self._labels
        }
        for raw_name in raw_names.values():
            self._add_object_name(raw_name)
        for tool, amounts in self._by_tool_label.items():
            objects = self._by_tool_object.setdefault(tool, {})
            for label, amount in amounts.items():
                self._add(objects, raw_names[label], amount, _SLICE_TOOLPATH_OBJECTS, "objects")
        self._labels.clear()
        self._label_names.clear()
        self._by_tool_label.clear()


def _serialize_slice_toolpath(value):
    """The JSON text sent to the site; refuses what the site would refuse."""
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except ValueError:
        raise SliceToolpathLimit("value")
    if len(text.encode("utf-8")) > _SLICE_TOOLPATH_PAYLOAD_BYTES:
        raise SliceToolpathLimit("size")
    return text


def _slice_source_kind(path):
    with open(path, "rb") as fh:
        magic = fh.read(4)
    if magic[:2] == b"PK":
        return "3mf"
    if magic[:2] == b"\x1f\x8b":
        return "gzip"
    if magic == _BINARY_GCODE_MAGIC:
        return "binary"
    return "plain"


class _SliceProgress:
    """Report how far a long read has got, rarely enough to cost nothing."""

    def __init__(self, report, total):
        self._report = report
        self._total = max(1, total)
        self._last_fraction = -1.0
        self._last_at = 0.0

    def update(self, consumed):
        if self._report is None:
            return
        fraction = min(1.0, consumed / self._total)
        now = time.monotonic()
        if fraction - self._last_fraction >= 0.01 and now - self._last_at >= 0.3:
            self._last_fraction = fraction
            self._last_at = now
            self._report(fraction)


def _yield_to_host():
    """Let the host's own Python threads run between chunks of a long read."""
    ensure_worker_generation_active()
    time.sleep(0.0005)


def _plain_slice_excerpt(path, kind, progress):
    """Head, tail and the walk of every move of a text G-code, in one pass."""
    total_size = os.path.getsize(path)
    head = bytearray()
    tail_chunks = []
    tail_length = 0
    total = 0
    walker = None if kind == "binary" else SliceToolpathWalker()
    decoder = codecs.getincrementaldecoder("utf-8-sig")("replace")
    meter = _SliceProgress(progress, total_size)

    with open(path, "rb") as raw:
        reader = gzip.GzipFile(fileobj=raw) if kind == "gzip" else raw
        try:
            while True:
                _yield_to_host()
                chunk = reader.read(_SLICE_READ_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > _SLICE_DECOMPRESSED_LIMIT:
                    raise SliceExcerptError(_SLICE_ERR_TOO_LARGE)
                if len(head) < _SLICE_HEAD_BYTES:
                    head += chunk[: _SLICE_HEAD_BYTES - len(head)]
                tail_chunks.append(chunk)
                tail_length += len(chunk)
                # Drop the oldest chunk only while the tail stays long enough without it.
                while len(tail_chunks) > 1 and tail_length - len(tail_chunks[0]) >= _SLICE_TAIL_BYTES:
                    tail_length -= len(tail_chunks.pop(0))
                if walker is not None:
                    try:
                        walker.push(decoder.decode(chunk))
                    except SliceToolpathLimit:
                        walker = None
                meter.update(raw.tell())
        except (OSError, EOFError, zlib.error):
            raise SliceExcerptError(_SLICE_ERR_INVALID)

    if total == 0:
        raise SliceExcerptError(_SLICE_ERR_INVALID)
    toolpath = None
    if walker is not None:
        try:
            walker.push(decoder.decode(b"", True))
            toolpath = _serialize_slice_toolpath(walker.finish())
        except SliceToolpathLimit:
            toolpath = None

    if total <= _SLICE_WHOLE_BYTES:
        # The tail buffer reaches back at least to where the head ends.
        whole = bytes(head)
        if total > len(head):
            whole += b"".join(tail_chunks)[len(head) - (total - tail_length):]
        parts = [("head", "head.gcode", whole)]
    else:
        # The oldest chunk is only kept while it overlaps the tail, so
        # trimming it leaves exactly the last tail bytes.
        tail_chunks[0] = tail_chunks[0][tail_length - _SLICE_TAIL_BYTES:]
        parts = [
            ("head", "head.gcode", bytes(head)),
            ("tail", "tail.gcode", b"".join(tail_chunks)),
        ]
    return {"container": "plain_gcode", "parts": parts, "toolpath": toolpath}


def _slice_entry_rule(name_lower):
    for priority, (pattern, limit, thumbnail) in enumerate(_SLICE_ENTRY_RULES):
        if pattern.fullmatch(name_lower):
            return priority, limit, thumbnail
    return None


def _walk_slice_plates(archive, plates, progress):
    """Walk each plate's G-code as a stream; the plate itself is never sent."""
    meter = _SliceProgress(progress, sum(info.file_size for _, info in plates))
    consumed = 0
    evidence = {}
    for plate_index, info in plates:
        key = str(plate_index)
        if key in evidence:
            raise SliceToolpathLimit("plate")
        walker = SliceToolpathWalker()
        decoder = codecs.getincrementaldecoder("utf-8-sig")("replace")
        read = 0
        with archive.open(info) as stream:
            while True:
                _yield_to_host()
                chunk = stream.read(_SLICE_READ_CHUNK)
                if not chunk:
                    break
                read += len(chunk)
                if read > _SLICE_DECOMPRESSED_LIMIT:
                    raise SliceToolpathLimit("size")
                walker.push(decoder.decode(chunk))
                meter.update(consumed + read)
        walker.push(decoder.decode(b"", True))
        if read != info.file_size:
            raise SliceToolpathLimit("plate")
        consumed += read
        evidence[key] = walker.finish()
    return _serialize_slice_toolpath(evidence)


def _sliced_3mf_excerpt(path, progress):
    """The metadata entries of a sliced 3MF and the walk of each plate's G-code."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile, NotImplementedError):
        raise SliceExcerptError(_SLICE_ERR_INVALID)
    with archive:
        entries = []
        plates = []
        seen = set()
        walkable = True
        plate_names = set()
        for info in archive.infolist():
            name_lower = info.filename.lower()
            plate = _SLICE_PLATE_GCODE_RE.fullmatch(name_lower)
            if plate is not None:
                # A plate that cannot be walked costs the figures per part,
                # never the summary.
                if (
                    name_lower in plate_names
                    or info.flag_bits & 0x1
                    or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                ):
                    walkable = False
                plate_names.add(name_lower)
                plates.append((int(plate.group(1)), info))
                continue
            rule = _slice_entry_rule(name_lower)
            if rule is None:
                continue
            if (
                name_lower in seen
                or info.flag_bits & 0x1
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            ):
                raise SliceExcerptError(_SLICE_ERR_INVALID)
            seen.add(name_lower)
            entries.append((rule, info))
        if _SLICE_SLICE_INFO_PATH not in seen:
            raise SliceExcerptError(_SLICE_ERR_INVALID)

        budget = _SLICE_REQUEST_BYTES - _SLICE_REQUEST_OVERHEAD
        used = 0
        parts = []
        for (_priority, limit, thumbnail), info in sorted(entries, key=lambda item: item[0][0]):
            # A thumbnail that does not fit is left out; any other entry that
            # does not fit makes the file unusable.
            if info.file_size > limit or used + info.file_size > budget:
                if thumbnail:
                    continue
                raise SliceExcerptError(_SLICE_ERR_TOO_LARGE)
            try:
                with archive.open(info) as stream:
                    data = stream.read(limit + 1)
            except (OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
                raise SliceExcerptError(_SLICE_ERR_INVALID)
            if len(data) != info.file_size:
                raise SliceExcerptError(_SLICE_ERR_INVALID)
            used += len(data)
            parts.append(("entry", info.filename, data))

        toolpath = None
        if plates and walkable:
            try:
                toolpath = _walk_slice_plates(
                    archive, sorted(plates, key=lambda item: item[0]), progress
                )
            except (SliceToolpathLimit, OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
                toolpath = None
    return {"container": "gcode_3mf", "parts": parts, "toolpath": toolpath}


def build_slice_excerpt(path, file_name, progress=None):
    """Cut what a quote needs out of a sliced file; raises SliceExcerptError.

    Returns the form fields and file parts of the excerpt request. A walk that
    cannot be completed leaves `toolpath` out, so the site answers with the
    summary alone, as it does for a file dropped in the browser.
    """
    name = "".join(
        char for char in os.path.basename(file_name or path) if ord(char) >= 32
    ).strip()
    lower = name.lower()
    suffix = next((ext for ext in _SLICE_SUPPORTED_NAMES if lower.endswith(ext)), None)
    if suffix is None:
        raise SliceExcerptError(_SLICE_ERR_UNSUPPORTED)
    if len(name) > 255:
        name = name[: 255 - len(suffix)] + name[len(name) - len(suffix):]
        lower = name.lower()
    kind = _slice_source_kind(path)
    if (kind == "3mf") != lower.endswith(".gcode.3mf"):
        raise SliceExcerptError(_SLICE_ERR_INVALID)
    size = os.path.getsize(path)
    if kind == "3mf":
        excerpt = _sliced_3mf_excerpt(path, progress)
    else:
        excerpt = _plain_slice_excerpt(path, kind, progress)
    fields = [
        ("file_name", name),
        ("file_size_bytes", str(size)),
        ("container", excerpt["container"]),
    ]
    if excerpt["toolpath"] is not None:
        fields.append(("toolpath", excerpt["toolpath"]))
    return fields, excerpt["parts"]


def encode_slice_excerpt(fields, parts):
    """Multipart body of an excerpt request, refused if it outgrows the site's cap."""
    boundary = "----FilamentHub" + secrets.token_hex(16)
    crlf = b"\r\n"
    chunks = []
    for name, value in fields:
        chunks.append(
            ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n' % (boundary, name)).encode("utf-8")
            + value.encode("utf-8")
            + crlf
        )
    for field, filename, data in parts:
        safe_name = filename.replace("\r", "").replace("\n", "").replace('"', "%22")
        chunks.append(
            (
                '--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n" % (boundary, field, safe_name)
            ).encode("utf-8")
            + data
            + crlf
        )
    chunks.append(("--%s--\r\n" % boundary).encode("ascii"))
    body = b"".join(chunks)
    if len(body) > _SLICE_REQUEST_BYTES:
        raise SliceExcerptError(_SLICE_ERR_TOO_LARGE)
    return boundary, body


def http_post_slice_excerpt(token, fields, parts):
    """Send the parts of a slice to FilamentHub's reader of them; returns (status, bytes)."""
    ensure_worker_generation_active()
    try:
        boundary, body = encode_slice_excerpt(fields, parts)
    except SliceExcerptError as exc:
        return 413, json.dumps({"detail": {"code": exc.code}}).encode("utf-8")
    return _send_multipart(
        "/orcaslicer/slices/excerpts/parse",
        token,
        boundary,
        body,
        max_response_bytes=_SLICE_RESPONSE_BYTES,
    )


def _preset_scalar(value):
    """Return one stable Orca identity value from scalar/list config options."""
    if isinstance(value, (list, tuple)):
        value = next((item for item in value if item not in (None, "")), "")
    return str(value or "").strip()


def _compatibility_strings(value):
    """Project Orca compatibility options onto the backend list contract."""
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        return None
    normalized = []
    for item in values:
        if not isinstance(item, str):
            continue
        item = item.strip()
        if item and item not in normalized:
            normalized.append(item)
    return normalized or None


def _compatibility_condition(value):
    """Project Orca's scalar/vector host representations onto one condition."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return None


def _http_error_shape(body):
    """Return validation locations/types without logging rejected profile data."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return ""
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        code = detail.get("code")
        return str(code)[:100] if isinstance(code, str) else ""
    if not isinstance(detail, list):
        return ""
    summaries = []
    for item in detail[:5]:
        if not isinstance(item, dict):
            continue
        location = item.get("loc")
        error_type = item.get("type")
        if not isinstance(location, (list, tuple)) or not isinstance(error_type, str):
            continue
        path = ".".join(str(part) for part in location)
        summaries.append("%s:%s" % (path[:160], error_type[:80]))
    return ", ".join(summaries)


def _preset_config_value(preset, key):
    try:
        return preset.config_value(key)
    except Exception:
        return None


def _profile_settings_fingerprint(settings):
    """Hash a sanitized technical delta for conservative server matching."""
    try:
        reduced = {
            key: value
            for key, value in settings.items()
            if key not in {"bundle_id", "fhub_id", "fhub_source", "updated_at"}
        }
        blob = json.dumps(
            reduced,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()
    except Exception:
        return ""


class PrinterObservationSnapshot(list):
    """A partial host read must never retire previously known connections."""

    complete = False


def observe_printer_presets():
    """What OrcaSlicer knows about the machines this person has (UI thread —
    reads preset_bundle). Two kinds of entry, and printhost_apikey is in neither:

    * every saved user preset, including distinct endpoints/names;
    * visible system presets. Orca marks the models enabled by the person in its
      setup separately from the rest of each vendor bundle, so visibility is the
      evidence that a stock machine belongs in the user's workspace.
    """
    return _resolve_printer_observations(_snapshot_printer_observations())


def _snapshot_printer_observations():
    observed_connections = PrinterObservationSnapshot()
    identity_items = []
    identity_observations = []
    try:
        bundle = orca.host.preset_bundle()
        # The preset selected right now: the site can then offer the machine the
        # person is actually slicing on instead of asking them to pick again.
        try:
            current_name = bundle.current_printer_preset().name or ""
        except Exception:
            current_name = ""
        printers = bundle.printers
        for i in range(printers.size()):
            preset = printers.preset(i)
            model = _preset_scalar(_preset_config_value(preset, "printer_model"))
            try:
                is_user = bool(preset.is_user())
            except Exception:
                is_user = False
            host = _preset_config_value(preset, "print_host") if is_user else ""
            if not model and not host:
                continue
            is_current = preset.name == current_name
            try:
                is_system = bool(preset.is_system)
            except Exception:
                is_system = not is_user
            try:
                is_visible = bool(preset.is_visible)
            except Exception:
                # Older hosts did not expose visibility. Keep the selected
                # profile working there without treating an entire vendor
                # bundle as the user's printer list.
                is_visible = False
            observation = {
                "preset_name": str(preset.name or "")[:200],
                "printer_settings_id": _preset_scalar(
                    _preset_config_value(preset, "printer_settings_id")
                    or _preset_config_value(preset, "setting_id")
                )[:200],
                "inherits": _preset_scalar(_preset_config_value(preset, "inherits"))[:200],
                "printer_model": model[:200],
                "nozzle_diameter": _preset_scalar(
                    _preset_config_value(preset, "nozzle_diameter")
                    or _preset_config_value(preset, "printer_variant")
                )[:20],
                "vendor_id": str(getattr(preset, "bundle_id", "") or "")[:100],
                "profile_fingerprint": None,
                "print_host": _preset_scalar(host)[:500],
                "host_type": _preset_scalar(_preset_config_value(preset, "host_type"))[:50],
                "is_system": is_system,
                "is_visible": is_visible,
                "is_current": is_current,
            }
            if is_user:
                try:
                    analysis = analyze_user_profile(printers, preset, "machine")
                except Exception:
                    analysis = None
                if analysis is not None:
                    identity_items.append({
                        "name": str(preset.name or ""),
                        "locator": _local_profile_locator(
                            preset, "machine", preset.name
                        ),
                        # Connection keys were already removed by the analysis;
                        # changing an IP therefore preserves this identity.
                        "settings": analysis["settings"],
                    })
                    identity_observations.append(observation)
                    observation["inherits"] = analysis["inherits"][:200]
                    if analysis["parent_vendor_id"]:
                        observation["vendor_id"] = analysis["parent_vendor_id"][:100]
                    observation["has_technical_changes"] = (
                        analysis["has_technical_changes"]
                        if analysis["parent_resolved"]
                        else None
                    )
                    if (
                        analysis["parent_resolved"]
                        and analysis["has_technical_changes"]
                    ):
                        observation["profile_fingerprint"] = (
                            _profile_settings_fingerprint(analysis["settings"]) or None
                        )
            if (
                observation["print_host"]
                or is_user
                or is_current
                or (is_system and is_visible)
            ):
                # A user may have several physical printers of one model. Each
                # endpoint or named user profile is its own observation and must
                # survive the sync. A visible stock profile represents a model
                # explicitly enabled in Orca's setup, not every vendor preset.
                observed_connections.append(observation)
    except Exception as exc:
        error = str(exc)
    else:
        error = None
    return observed_connections, identity_items, identity_observations, error


def _resolve_printer_observations(snapshot):
    observed_connections, identity_items, identity_observations, error = snapshot
    if error is not None:
        fh_log("printer observation scan failed: %s" % error)
        return observed_connections
    try:
        if identity_items:
            account_id, identity_items, registry_saved = (
                reconcile_local_profile_identities(
                    "machine", identity_items, authoritative=True
                )
            )
            if registry_saved:
                for observation, identity in zip(
                    identity_observations, identity_items
                ):
                    observation["connection_ref"] = local_profile_external_id(
                        account_id, identity["local_profile_id"]
                    )[:120]
        observed_connections.complete = True
    except Exception as exc:
        fh_log("printer observation scan failed: %s" % exc)
    return observed_connections


def _bambu_host_hint(value):
    """Return only a host name/IP from Orca's local print_host setting."""
    raw = _preset_scalar(value).strip()
    if not raw or len(raw) > 500 or any(ch in raw for ch in "\\\r\n?#@"):
        return ""
    try:
        parsed = urllib.parse.urlsplit(
            raw if "://" in raw else "//" + raw,
            allow_fragments=False,
        )
        if parsed.username or parsed.password or parsed.path not in {"", "/"}:
            return ""
        host = parsed.hostname or ""
    except (TypeError, ValueError):
        return ""
    host = host.strip().strip("[]").rstrip(".")
    if not host or len(host) > 253 or any(ch in host for ch in "/\\?#@"):
        return ""
    return host


def bambu_host_candidates(observations, context, physical_printer_id):
    """Select bounded, local-only Bambu address hints for one physical printer.

    A server binding may identify the exact Orca preset. If it cannot, only the
    currently selected printer preset is offered as a convenience. Addresses
    remain inside the host-owned local dialog and are never posted to FilamentHub.
    """
    bindings = context.get("bindings") if isinstance(context, dict) else []
    bound_refs = {
        item.get("connection_ref")
        for item in bindings or []
        if isinstance(item, dict)
        and item.get("status") == "bound"
        and item.get("physical_printer_id") == physical_printer_id
        and isinstance(item.get("connection_ref"), str)
    }
    observations = [item for item in observations or [] if isinstance(item, dict)
                    and (not item.get("host_type") or item.get("host_type") == "bambu")]
    selected = [
        item for item in observations
        if item.get("connection_ref") in bound_refs and _bambu_host_hint(item.get("print_host"))
    ]
    if not selected:
        selected = [
            item for item in observations
            if item.get("is_current") is True and _bambu_host_hint(item.get("print_host"))
        ]
    candidates = []
    seen = set()
    for item in selected:
        host = _bambu_host_hint(item.get("print_host"))
        if not host or host.lower() in seen:
            continue
        seen.add(host.lower())
        candidates.append({
            "host": host,
            "label": str(
                item.get("preset_name") or item.get("printer_model") or host
            )[:200],
        })
        if len(candidates) >= 16:
            break
    return candidates


_DISCOVERY_SERVICES = {"_moonraker._tcp.local": "moonraker", "_octoprint._tcp.local": "octoprint"}
_DISCOVERY_LIMIT = 64


def _discovery_address(value):
    try:
        address = ipaddress.ip_address(value)
        lan = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")
        if address.version == 4 and any(address in ipaddress.ip_network(net) for net in lan) and not (
            address.is_multicast or address.is_unspecified or address.is_loopback
        ):
            return str(address)
    except ValueError:
        pass
    return ""


def _bambu_announcement(packet, sender):
    """Advertisements are local hints, never authenticated device identity."""
    if len(packet) > 8192 or not _discovery_address(sender):
        return None
    text = packet.decode("utf-8", errors="replace")
    if not text.splitlines() or text.splitlines()[0].upper() not in {"NOTIFY * HTTP/1.1", "HTTP/1.1 200 OK"}:
        return None
    headers = {}
    for line in text.splitlines()[1:]:
        key, separator, value = line.partition(":")
        if separator:
            key = key.strip().lower()
            if key in headers:
                return None
            headers[key] = value.strip()
    if not (headers.get("devname.bambu.com") or "bambulab" in headers.get("nt", "").lower()
            or "bambulab" in headers.get("st", "").lower()):
        return None
    marker = headers.get("nt", headers.get("st", "")).lower()
    if marker and not re.fullmatch(
        r"urn:bambulab-com:device:3dprinter:\d+",
        marker,
    ):
        return None
    host = _bambu_host_hint(headers.get("location", sender))
    # Never follow a Location advertised on behalf of another host.
    if host != sender:
        return None
    serial = _normalized_bambu_serial(headers.get("usn", "").removeprefix("uuid:").split("::")[0])
    name = headers.get("devname.bambu.com", "Bambu Lab")
    if any(ord(ch) < 32 for ch in name):
        return None
    return {"provider": "bambu", "host": host, "serial": serial,
            "label": name[:200], "source": "network"}


def _dns_name(packet, offset):
    labels, visited, end = [], set(), None
    for _ in range(128):
        if offset >= len(packet) or offset in visited:
            raise ValueError("invalid DNS name")
        visited.add(offset)
        length = packet[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("invalid DNS pointer")
            end = end or offset + 2
            offset = ((length & 63) << 8) | packet[offset + 1]
            continue
        if length > 63 or offset + length + 1 > len(packet):
            raise ValueError("invalid DNS label")
        offset += 1
        if not length:
            name = ".".join(labels)
            if len(name) > 253:
                raise ValueError("DNS name too long")
            return name, end or offset
        label = packet[offset:offset + length].decode("utf-8", errors="strict")
        if any(ord(ch) < 32 for ch in label):
            raise ValueError("invalid DNS text")
        labels.append(label)
        offset += length
    raise ValueError("DNS compression limit")


def _mdns_records(packet):
    if not 12 <= len(packet) <= 9000:
        return []
    try:
        _id, flags, questions, answers, authority, additional = struct.unpack("!6H", packet[:12])
        if not flags & 0x8000 or flags & 0x000F or questions > 64 or answers + authority + additional > 256:
            return []
        offset, records = 12, []
        for _ in range(questions):
            _name, offset = _dns_name(packet, offset)
            offset += 4
        for _ in range(answers + authority + additional):
            name, offset = _dns_name(packet, offset)
            kind, klass, ttl, size = struct.unpack_from("!HHIH", packet, offset)
            offset += 10
            end = offset + size
            if end > len(packet):
                return []
            value = None
            if klass & 0x7FFF == 1 and ttl:
                if kind == 12:
                    value, consumed = _dns_name(packet, offset)
                    if consumed > end:
                        return []
                elif kind == 33 and size >= 7:
                    _priority, _weight, port = struct.unpack_from("!HHH", packet, offset)
                    target, consumed = _dns_name(packet, offset + 6)
                    if consumed > end:
                        return []
                    value = (target.lower(), port)
                elif kind == 1 and size == 4:
                    value = socket.inet_ntoa(packet[offset:end])
                elif kind == 16:
                    value, cursor = {}, offset
                    while cursor < end:
                        length = packet[cursor]
                        cursor += 1
                        if cursor + length > end:
                            return []
                        item = packet[cursor:cursor + length].decode("utf-8", errors="replace")
                        key, separator, val = item.partition("=")
                        if separator:
                            value[key.lower()] = val
                        cursor += length
            if value is not None:
                records.append((name.lower(), kind, value))
            offset = end
        return records
    except (ValueError, UnicodeError, struct.error, OSError):
        return []


def _mdns_query(names):
    questions = []
    for name, kind in names:
        labels = name.rstrip(".").split(".")
        encoded = [label.encode("utf-8") for label in labels]
        if not encoded or any(not label or len(label) > 63 for label in encoded):
            continue
        questions.append(b"".join(bytes([len(label)]) + label for label in encoded)
                         + b"\0" + struct.pack("!HH", kind, 0x8001))
    return struct.pack("!6H", 0, 0, len(questions), 0, 0, 0) + b"".join(questions)


def _mdns_candidates(records):
    services, targets, addresses, texts = {}, {}, {}, {}
    for name, kind, value in records:
        if kind == 12 and name in _DISCOVERY_SERVICES:
            services[value.lower()] = _DISCOVERY_SERVICES[name]
        elif kind == 33:
            targets[name] = value
        elif kind == 1 and _discovery_address(value):
            addresses[name] = value
        elif kind == 16:
            texts[name] = value
    candidates = []
    for name, provider in services.items():
        target, port = targets.get(name, ("", 0))
        host = addresses.get(target)
        if not host or not 0 < port <= 65535:
            continue
        txt = texts.get(name, {})
        path = txt.get("route_prefix" if provider == "moonraker" else "path", "/") or "/"
        if provider == "moonraker" and not path.startswith("/"):
            path = "/" + path
        if not path.startswith("/") or path.startswith("//") or any(ch in path for ch in "\\?#@") or any(ord(ch) < 32 for ch in path):
            path = "/"
        scheme = "http"
        https_port = txt.get("https_port", "")
        if provider == "moonraker" and https_port.isdigit() and 0 < int(https_port) <= 65535:
            scheme, port = "https", int(https_port)
        label = name.split("._", 1)[0][:200]
        candidates.append({"provider": provider, "host": host, "hostname": target,
                           "print_host": "%s://%s:%s%s" % (scheme, host, port, path),
                           "label": label, "source": "network"})
    return candidates[:_DISCOVERY_LIMIT]


# A search opens a dozen sockets, and OrcaSlicer may ask the person about each.
# After it refuses one, a search nobody pressed a button for is not run again
# this soon.
_LAN_SEARCH_QUIET_KEY = "lan-search"


def lan_search_refused_lately():
    """Whether a search nobody asked for should be left out for now."""
    return _host_permission_quiet(_LAN_SEARCH_QUIET_KEY)


# OrcaSlicer asks about every socket address it has not been told of. The
# search therefore uses a fixed set of addresses, and the plugin names all of
# them in the one request it makes while loading.
_LAN_SEARCH_BROADCASTS = ("255.255.255.255", "192.168.0.255", "192.168.1.255")
_MDNS_ADDRESS = ("224.0.0.251", 5353)
# Sockets listen on every network card. The address is spelled out: OrcaSlicer
# cannot match an empty host against what it has already allowed, and asked
# about ('', 2021) again on every start.
_LAN_SEARCH_LISTEN_HOST = "0.0.0.0"
# Set once OrcaSlicer has taken that request; an older host is searched as before.
_LAN_SEARCH_DECLARED = False


def _computer_name():
    """The name this computer's addresses are looked up by in a declared search.

    Windows lists them for the empty name, which names no address to ask
    about. Elsewhere the lookup needs the computer's own name, so the name is
    declared with the rest; it is read without a socket call.
    """
    try:
        name = str(os.uname().nodename or "").strip()
    except (AttributeError, OSError):
        return ""
    if len(name) > 253 or any(ch in name for ch in " \t\r\n/\\?#@:()[]'\""):
        return ""
    return name


def lan_search_socket_targets():
    """Every socket address the search touches, as OrcaSlicer names them."""
    # OrcaSlicer allows a host with all its ports, so the one listening
    # address also covers the other ports the search listens on.
    targets = [str((_LAN_SEARCH_LISTEN_HOST, 2021))]
    targets.extend(str((address, FLASHFORGE_DISCOVERY_PORT)) for address in _LAN_SEARCH_BROADCASTS)
    targets.append(str(_MDNS_ADDRESS))
    name = _computer_name()
    if name:
        # Its addresses tell which network cards to search through.
        targets.append(name)
    return targets


def discover_lan_printers(duration=4.0):
    """One bounded local search; no subnet sweep, credentials or device commands.

    A socket OrcaSlicer refuses ends the search: the sockets after it would
    each bring one more question. Callers that search without the person
    asking check ``lan_search_refused_lately`` first.
    """
    sockets, records, found, flashforge = [], {}, {}, {}
    record_count = 0
    complete = True
    refused = False
    deadline = time.monotonic() + min(5.0, max(0.1, duration))
    try:
        ensure_worker_generation_active()
        try:
            with external_operation():
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sockets.append((sock, "bambu"))
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((_LAN_SEARCH_LISTEN_HOST, 2021))
                sock.setblocking(False)
        except OSError as exc:
            complete = False
            refused = _host_denied(exc)
            if sockets:
                sockets.pop()[0].close()
        interfaces = []
        try:
            if not refused:
                with external_operation():
                    own_name = _computer_name() if _LAN_SEARCH_DECLARED else socket.gethostname()
                    interfaces = sorted({item[4][0] for item in socket.getaddrinfo(
                        own_name, None, socket.AF_INET, socket.SOCK_DGRAM,
                    ) if _discovery_address(item[4][0])})[:8]
        except OSError as exc:
            refused = _host_denied(exc)
        try:
            if refused:
                raise PermissionError("local search refused")
            with external_operation():
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sockets.append((sock, "flashforge"))
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((_LAN_SEARCH_LISTEN_HOST, FLASHFORGE_DISCOVERY_LISTEN_PORT))
                except OSError as exc:
                    if _host_denied(exc):
                        raise
                    # OrcaSlicer may be searching at this moment; any port receives the answer.
                    sock.bind((_LAN_SEARCH_LISTEN_HOST, 0))
                sock.setblocking(False)
                # Each network's own broadcast address would be one more question.
                for address in _flashforge_broadcast_addresses(
                    () if _LAN_SEARCH_DECLARED else interfaces
                ):
                    try:
                        sock.sendto(FLASHFORGE_DISCOVERY_MESSAGE, (address, FLASHFORGE_DISCOVERY_PORT))
                    except OSError as exc:
                        if _host_denied(exc):
                            refused = True
                            break
                        continue
        except OSError as exc:
            complete = False
            refused = refused or _host_denied(exc)
            if sockets and sockets[-1][1] == "flashforge":
                sockets.pop()[0].close()
        for interface in interfaces or ["0.0.0.0"]:
            if refused:
                complete = False
                break
            sock = None
            try:
                with external_operation():
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    # The network card is chosen by an option, not by binding to
                    # its address: that address would be one more question.
                    sock.bind((_LAN_SEARCH_LISTEN_HOST, 0))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
                    sock.setblocking(False)
                    sock.sendto(_mdns_query([(name, 12) for name in _DISCOVERY_SERVICES]), _MDNS_ADDRESS)
                sockets.append((sock, "mdns"))
            except OSError as exc:
                complete = False
                refused = _host_denied(exc)
                if sock is not None:
                    sock.close()
        _note_host_permission(_LAN_SEARCH_QUIET_KEY, refused)
        asked, packets = set(), 0
        while sockets and time.monotonic() < deadline and packets < 512:
            ensure_worker_generation_active()
            ready, _, _ = select.select([item[0] for item in sockets], [], [], min(0.2, max(0, deadline - time.monotonic())))
            for sock in ready:
                packets += 1
                try:
                    with external_operation():
                        packet, sender = sock.recvfrom(9001)
                except BlockingIOError:
                    continue
                if not _discovery_address(sender[0]):
                    continue
                kind = next(kind for candidate, kind in sockets if candidate is sock)
                if kind == "flashforge":
                    serial = flashforge_discovery_serial(packet)
                    if serial and len(flashforge) < MAX_FLASHFORGE_BRIDGES * 2:
                        flashforge[sender[0]] = serial
                elif kind == "bambu":
                    item = _bambu_announcement(packet, sender[0])
                    if item and len(found) < _DISCOVERY_LIMIT:
                        found[(item["provider"], item["serial"] or item["host"])] = item
                else:
                    if sender[1] != 5353:
                        continue
                    new_records = _mdns_records(packet)
                    accepted = new_records[:max(0, 1024 - record_count)]
                    records.setdefault((sock, sender[0]), []).extend(accepted)
                    record_count += len(accepted)
                    follow = []
                    for name, kind, value in new_records:
                        wanted = []
                        if kind == 12 and name in _DISCOVERY_SERVICES:
                            wanted = [(value, 33), (value, 16)]
                        elif kind == 33 and any(name.endswith("." + service) for service in _DISCOVERY_SERVICES):
                            wanted = [(value[0], 1)]
                        for question in wanted:
                            if (sock, question) not in asked and len(asked) < 64:
                                asked.add((sock, question))
                                follow.append(question)
                    if follow:
                        with external_operation():
                            sock.sendto(_mdns_query(follow), _MDNS_ADDRESS)
        for batch in records.values():
            for item in _mdns_candidates(batch):
                if len(found) < _DISCOVERY_LIMIT:
                    found[(item["provider"], item["print_host"])] = item
        return list(found.values()), complete and packets < 512 and len(found) < _DISCOVERY_LIMIT and record_count < 1024
    except OSError:
        for batch in records.values():
            for item in _mdns_candidates(batch):
                if len(found) < _DISCOVERY_LIMIT:
                    found[(item["provider"], item["print_host"])] = item
        return list(found.values()), False
    finally:
        for sock, _kind in sockets:
            sock.close()
        # What Flashforge printers answered fills in serial numbers their profiles lack.
        _remember_flashforge_answers(flashforge)


def observe_local_moonraker_connections(observations):
    """Collect local-only Moonraker access for observed user machine presets.

    The server receives the stable ``connection_ref`` through the normal printer
    observation payload.  The endpoint and API key stay in this in-memory list
    and are never added to that payload or written by FilamentHub.
    """
    connections, error = _snapshot_local_moonraker_connections()
    return _resolve_local_moonraker_connections(observations, connections, error)


# OrcaSlicer printer agents that talk to the printer through Moonraker. Qidi
# and Snapmaker profiles keep host_type "octoprint" ("Octo/Klipper") and name
# their agent instead. Creality's agent has its own adapter and is left out.
MOONRAKER_PRINTER_AGENTS = frozenset({"moonraker", "qidi", "snapmaker"})

# Connection types that may front a Klipper printer without saying so:
# "Octo/Klipper" (Moonraker's OctoPrint emulation, also a real OctoPrint) and
# ElegooLink (Neptune 4 series run Moonraker; Centauri Carbon speaks SDCP).
# Only the printer's own answer tells them apart.
KLIPPER_CANDIDATE_HOST_TYPES = frozenset({"octoprint", "elegoolink"})
KLIPPER_PROFILE_PROBE_LIMIT = 8
MOONRAKER_DEFAULT_PORT = 7125


def _user_printer_connections():
    """Yield ``(name, host, host_type, printer_agent, api_key, model)`` per user printer preset (UI thread)."""
    printers = orca.host.preset_bundle().printers
    for index in range(printers.size()):
        preset = printers.preset(index)
        try:
            if not bool(preset.is_user()):
                continue
        except Exception:
            continue
        host = _preset_scalar(_preset_config_value(preset, "print_host"))
        if not host:
            continue
        yield (
            str(preset.name or ""), host,
            _preset_scalar(_preset_config_value(preset, "host_type")).lower(),
            _preset_scalar(_preset_config_value(preset, "printer_agent")).lower(),
            _preset_scalar(_preset_config_value(preset, "printhost_apikey")),
            _preset_scalar(_preset_config_value(preset, "printer_model")),
        )


def _snapshot_local_moonraker_connections():
    connections = []
    try:
        for name, host, host_type, printer_agent, api_key, _model in _user_printer_connections():
            if host_type == "moonraker" or printer_agent in MOONRAKER_PRINTER_AGENTS:
                connections.append((name, host, api_key))
    except Exception as exc:
        return connections, str(exc)
    return connections, None


def _snapshot_klipper_profile_hosts():
    """User presets whose connection may be Moonraker behind another type (UI thread).

    The list stays in memory for one printer-setup request and is never sent
    to FilamentHub.
    """
    hosts = []
    try:
        for name, host, host_type, printer_agent, api_key, model in _user_printer_connections():
            if (
                host_type in KLIPPER_CANDIDATE_HOST_TYPES
                and printer_agent not in MOONRAKER_PRINTER_AGENTS
                # A Centauri runs no Moonraker: its own SDCP or MQTT search asks it.
                and not model.startswith("Elegoo Centauri")
            ):
                hosts.append({"label": name[:200], "print_host": host, "api_key": api_key})
    except Exception as exc:
        fh_log("local Klipper profile scan failed: %s" % failure_text(exc))
    return hosts


def _moonraker_answer(connection):
    """Classify one short read of ``/server/info`` without the address or body.

    ``"moonraker"``: Moonraker answered. ``"moonraker_auth"``: it refused without
    a key. Anything else is a reason the address is not offered as Klipper.

    Sources: Moonraker b559b9a8 registers ``/server/info`` with ``klippy_state``
    and ``moonraker_version`` (moonraker/server.py:119, :526, :532) and refuses
    an unauthenticated request with 401 (components/authorization.py:926).
    OctoPrint fd4f9478 has no such route and no catch-all (server/views.py), so
    a real OctoPrint answers 404; its API refuses access with 403.
    """
    status, body, error = _moonraker_json(connection, "/server/info", timeout=3)
    result = body.get("result") if status == 200 and isinstance(body, dict) else None
    if isinstance(result, dict) and ("klippy_state" in result or "moonraker_version" in result):
        return "moonraker"
    if status == 401:
        return "moonraker_auth"
    return "status_%s" % status if status else _network_error_kind(error)


def _typed_moonraker_connection(typed, local):
    """The Klipper printer at the address typed on the page (worker thread).

    A connection OrcaSlicer or an earlier setup already has for this address is
    used as it is: it may hold an API key. ``None`` means the address leads
    outside the local network, and only the plugin's own window may open that.
    """
    base = _moonraker_base_url(typed)
    parsed = urllib.parse.urlsplit(base)
    # Without a port the printer answers through its web page; an image without
    # one, or with another page on port 80, has Moonraker on its own port only.
    bases = [base]
    if parsed.port is None and parsed.scheme == "http" and not parsed.path:
        bases.append("%s:%d" % (base, MOONRAKER_DEFAULT_PORT))
    for item in local:
        try:
            if _moonraker_base_url(item.get("print_host")) in bases:
                return item
        except ValueError:
            continue
    try:
        _resolved_lan_address(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
        )
    except PermissionError as exc:
        raise ValueError(HOST_PERMISSION_PENDING) from exc
    except OSError as exc:
        raise ValueError("unreachable") from exc
    except ValueError:
        return None
    connection = {
        "connection_ref": "local-" + uuid.uuid4().hex, "print_host": base,
        "api_key": "", "label": "Moonraker", "typed": True,
    }
    if len(bases) > 1 and _moonraker_answer(connection) not in {"moonraker", "moonraker_auth"}:
        direct = dict(connection, print_host=bases[1])
        if _moonraker_answer(direct) in {"moonraker", "moonraker_auth"}:
            return direct
    return connection


def _resolve_local_moonraker_connections(observations, connections, error):
    if error is not None:
        fh_log("local Moonraker scan failed: %s" % error)
    by_preset = {}
    for observation in observations or []:
        connection_ref = observation.get("connection_ref")
        host = _preset_scalar(observation.get("print_host"))
        name = str(observation.get("preset_name") or "")
        if connection_ref and host:
            by_preset.setdefault((name, host), []).append(connection_ref)
    candidates = {}
    ambiguous = set()
    for name, host, api_key in connections:
        refs = by_preset.get((name, host)) or []
        if len(refs) != 1:
            continue
        connection_ref = refs[0]
        candidate = {
            "connection_ref": connection_ref,
            "print_host": host,
            "api_key": api_key,
        }
        if connection_ref in candidates and candidates[connection_ref] != candidate:
            ambiguous.add(connection_ref)
        else:
            candidates[connection_ref] = candidate
    return [
        candidate
        for connection_ref, candidate in candidates.items()
        if connection_ref not in ambiguous
    ]


_LOCAL_SETUP_LOCK = threading.RLock()


def _local_setup_config():
    path = os.path.join(os.path.dirname(AUTH_FILE), ".fh_printer_connections.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.loads(handle.read(1024 * 1024))
    except FileNotFoundError:
        value = {"version": 1, "connections": []}
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(
        value.get("connections"), list,
    ) or len(value["connections"]) > 256 or not all(
        isinstance(item, dict) for item in value["connections"]
    ):
        raise ValueError("Invalid local printer connection store")
    for item in value["connections"]:
        identity = item.get("device_identity")
        if (
            not all(isinstance(item.get(key), str) and item[key] for key in (
                "account_scope", "connection_ref", "print_host",
            ))
            or type(item.get("physical_printer_id")) is not int
            or item["physical_printer_id"] < 1
            or not isinstance(item.get("api_key", ""), str)
            or (identity is not None and (
                not isinstance(identity, dict)
                or identity.get("kind") != "moonraker_instance"
                or not isinstance(identity.get("token"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", identity["token"])
            ))
        ):
            raise ValueError("Invalid local printer connection store")
    return path, value


def printer_setup_context(token):
    source = plugin_source_instance_id()
    status, value = _filamenthub_json_get(
        "/orcaslicer/printer-connections/setup-context?source_instance_id="
        + urllib.parse.quote(source, safe=""), token,
    )
    if status != 200 or not isinstance(value, dict) or value.get("source_instance_id") != source:
        raise ValueError("auth" if status in {401, 403} else "setup_context")
    key = value.get("discovery_key")
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) or not isinstance(
        value.get("bindings"), list,
    ):
        raise ValueError("setup_context")
    value["account_scope"] = hashlib.sha256((account_origin() + "\0" + key).encode()).hexdigest()
    _remember_workshop_key(value.get("shared_discovery_key"))
    if not isinstance(value.get("workshop_identities"), list):
        value["workshop_identities"] = []
    return value


def setup_inventory_linked(context, connection_ref, snapshot):
    if not snapshot or snapshot.get("spoolman_support") != "pull":
        return False
    digest = snapshot.get("inventory_key_digest")
    return bool(digest and any(
        item.get("connection_ref") == connection_ref and item.get("status") == "bound"
        and item.get("inventory_key_digest") == digest for item in context["bindings"]
    ))


def local_setup_connections(context):
    """Only this account's still-bound connections may address the local network."""
    with _LOCAL_SETUP_LOCK:
        _path, config = _local_setup_config()
    owned = {
        item.get("connection_ref"): item.get("physical_printer_id")
        for item in context["bindings"] if isinstance(item, dict) and item.get("status") == "bound"
    }
    return [
        dict(item) for item in config["connections"]
        if isinstance(item, dict) and item.get("account_scope") == context["account_scope"]
        and owned.get(item.get("connection_ref")) == item.get("physical_printer_id")
        and isinstance(item.get("physical_printer_id"), int)
    ]


def verified_local_setup_connections(token):
    # Nothing configured: do not add cloud requests to every existing HH action.
    with _LOCAL_SETUP_LOCK:
        _path, config = _local_setup_config()
    if not config["connections"]:
        return []
    context = printer_setup_context(token)
    verified = []
    for connection in local_setup_connections(context):
        expected = connection.get("device_identity")
        if not expected:
            continue
        identity = _observe_moonraker_identity(connection)
        actual = _printer_evidence_token(
            context["discovery_key"], "device", "moonraker_instance\0" + str(identity),
        ) if identity else None
        if actual != expected.get("token"):
            continue
        verified.append(connection)
    return verified


def save_local_setup_connection(context, connection, physical_printer_id, evidence):
    if not evidence.get("device_identity"):
        raise ValueError("identity_unavailable")
    with _LOCAL_SETUP_LOCK:
        path, config = _local_setup_config()
        items = [item for item in config["connections"] if not (
            item.get("account_scope") == context["account_scope"]
            and item.get("connection_ref") == connection["connection_ref"]
        )]
        if len(items) >= 256:
            raise ValueError("Local printer connection limit reached")
        items.append({
            "account_scope": context["account_scope"],
            "connection_ref": connection["connection_ref"],
            "physical_printer_id": physical_printer_id,
            "print_host": connection["print_host"], "api_key": connection.get("api_key", ""),
            "device_identity": evidence.get("device_identity"),
            "label": connection.get("label", "Moonraker"),
        })
        write_json_atomic(path, {"version": 1, "connections": items}, mode=0o600)


def _network_error_kind(error):
    """Name a failed request's cause without the address or body it may carry."""
    text = str(error or "").lower()
    if not text:
        return "none"
    if text in {HOST_PERMISSION_PENDING, "invalid json"}:
        return text.replace(" ", "_")
    for kind, needles in (
        ("timeout", ("timed out", "timeout", "10060")),
        ("refused", ("refused", "10061")),
        ("dns", ("getaddrinfo", "name or service", "nodename", "11001")),
        ("unreachable", ("unreachable", "10065", "10051", "no route")),
        ("tls", ("ssl", "certificate")),
        ("address", ("address", "port", "route prefix")),
    ):
        if any(needle in text for needle in needles):
            return kind
    return "other"


def probe_printer_setup(context, connection, origin):
    """Read capabilities first; absent MMU is not inferred from a failed request."""
    status, body, error = _moonraker_json(connection, "/printer/objects/list")
    result = body.get("result")
    objects = result.get("objects") if isinstance(result, dict) else None
    if status != 200 or not isinstance(objects, list):
        fh_log("printer setup probe: objects status=%s error=%s" % (
            status, _network_error_kind(error)))
        if error == HOST_PERMISSION_PENDING:
            raise ValueError(HOST_PERMISSION_PENDING)
        raise ValueError("printer_auth" if status in {401, 403} else "unreachable")
    snapshot = None
    if "mmu" in objects:
        snapshot = read_happy_hare_snapshot(connection)
    elif _qidi_box_present(objects):
        snapshot = read_qidi_box_snapshot(connection)
    elif _snapmaker_present(objects):
        snapshot = read_snapmaker_snapshot(connection)
    identity = _observe_moonraker_identity(connection)
    if origin == "local_manual" and not identity:
        fh_log("printer setup probe: Moonraker instance_id unavailable")
        raise ValueError("identity_unavailable")
    evidence = {
        "source_instance_id": context["source_instance_id"],
        "connection_ref": connection["connection_ref"], "origin": origin,
        "provider": "moonraker",
        "endpoint_token": _connection_endpoint_token(
            context["discovery_key"], connection["print_host"], "moonraker",
        ),
    }
    host_token = _connection_host_token(context["discovery_key"], connection["print_host"])
    if host_token and context.get("accepts_host_token") is True:
        # An older site refuses evidence fields it does not know.
        evidence["host_token"] = host_token
    if identity:
        evidence["device_identity"] = {
            "kind": "moonraker_instance",
            "token": _printer_evidence_token(
                context["discovery_key"], "device", "moonraker_instance\0" + identity,
            ),
        }
        _with_shared_identity(
            evidence, "moonraker_instance", identity, context.get("shared_discovery_key") or "",
        )
    return evidence, snapshot


# Moonraker, Happy Hare and QIDI Box: what the printer objects mean is a pure
# protocol matter and lives in its own adapter module. What follows here is the
# part that needs the plugin: requests, credentials and the FilamentHub upload.
# fh-bundle: filamenthub_moonraker
from filamenthub_moonraker import (
    HAPPY_HARE_STATUS_OBJECTS,
    MOONRAKER_BYPASS_PROVIDER_INDEX,
    MOONRAKER_STATUS_OBJECTS,
    MOONRAKER_USAGE_PROVIDERS,
    SNAPMAKER_HEADS,
    _QIDI_DICT_PATH,
    _moonraker_base_url,
    _physical_tag_uid,
    _qidi_box_present,
    _snapmaker_present,
    is_snapmaker_status,
    moonraker_feed_mark,
    moonraker_feed_slots,
    moonraker_feed_switches,
    moonraker_loaded_slot,
    moonraker_printer,
    moonraker_reports_usage_itself,
    moonraker_spoolman_link,
    moonraker_spoolman_server,
    moonraker_usage,
    moonraker_usage_capabilities,
    moonraker_usage_query,
    parse_happy_hare_status,
    parse_qidi_box_slots,
    qidi_box_loaded_slot,
    qidi_box_query,
    qidi_box_variables,
    parse_snapmaker_slots,
    snapmaker_active_head,
    snapmaker_material,
    snapmaker_query,
    snapmaker_switch_mark,
)
# fh-bundle-end


HOST_PERMISSION_PENDING = "host_permission"
# Work nobody asked for (a sync, a background read) leaves an address alone
# this long after OrcaSlicer refused it: every further call can put one more
# question in front of the person while the first is still unanswered.
HOST_PERMISSION_QUIET_SECONDS = 900.0
_HOST_PERMISSION_QUIET = {}
_HOST_PERMISSION_QUIET_LOCK = threading.Lock()


def _host_permission_quiet(host):
    """Whether unattended work should leave this address alone for now."""
    with _HOST_PERMISSION_QUIET_LOCK:
        return time.monotonic() < _HOST_PERMISSION_QUIET.get(host, 0.0)


def _note_host_permission(host, refused):
    """Remember that OrcaSlicer refused this address, or that it answered since."""
    with _HOST_PERMISSION_QUIET_LOCK:
        newly_refused = refused and time.monotonic() >= _HOST_PERMISSION_QUIET.get(host, 0.0)
        if refused:
            _HOST_PERMISSION_QUIET[host] = time.monotonic() + HOST_PERMISSION_QUIET_SECONDS
        else:
            _HOST_PERMISSION_QUIET.pop(host, None)
    if newly_refused:
        # The address itself stays out of the log: logs travel with problem reports.
        fh_log(
            "host_permission: %s is waiting for OrcaSlicer's answer"
            % ("the printer search" if host == _LAN_SEARCH_QUIET_KEY else "a printer address")
        )


# OrcaSlicer remembers an allowed URL that has a path, a query or a port as
# that one URL, and an allowed socket as that one address. Only a bare
# ``scheme://host`` is remembered for the whole printer: every path, every port
# and its direct connections. So a printer is asked about in that form, once,
# before the first real call to it.
#
# A call made while the question is still on screen is refused and puts the
# same question up again. The page repeats a step within a second or two, so
# for this long after a refusal the address is not asked about again.
PRINTER_ADDRESS_REPEAT_SECONDS = 5.0
_PRINTER_ADDRESS_ASKED = {}
_PRINTER_ADDRESS_LOCK = threading.Lock()
# No handlers: it reports the address to OrcaSlicer and opens nothing.
_PRINTER_ADDRESS_QUESTION = urllib.request.OpenerDirector()


def printer_address_origin(address, scheme="http"):
    """``scheme://host`` of a printer address or URL; "" when it has no plain host."""
    text = str(address or "").strip()
    if "://" not in text:
        try:
            bare_ipv6 = ipaddress.ip_address(text).version == 6
        except ValueError:
            bare_ipv6 = False
        text = "%s://%s" % (scheme, "[%s]" % text if bare_ipv6 else text)
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    host = parsed.hostname or ""
    if parsed.scheme not in {"http", "https"} or not host:
        return ""
    if any(ch in host for ch in " \t\r\n/\\?#@%"):
        return ""
    return "%s://%s" % (parsed.scheme, "[%s]" % host if ":" in host else host)


def ask_for_printer_address(address, scheme="http"):
    """Have OrcaSlicer ask about a printer's whole address, once.

    Returns when the address is allowed. Raises PermissionError while the
    person has not answered yet or has refused. Nothing is sent to the printer.
    """
    origin = printer_address_origin(address, scheme)
    if not origin:
        return
    with _PRINTER_ADDRESS_LOCK:
        if time.monotonic() < _PRINTER_ADDRESS_ASKED.get(origin, 0.0):
            raise PermissionError("printer address is waiting for OrcaSlicer's answer")
    try:
        _PRINTER_ADDRESS_QUESTION.open(origin)
    except PermissionError:
        with _PRINTER_ADDRESS_LOCK:
            _PRINTER_ADDRESS_ASKED[origin] = time.monotonic() + PRINTER_ADDRESS_REPEAT_SECONDS
        raise
    with _PRINTER_ADDRESS_LOCK:
        _PRINTER_ADDRESS_ASKED.pop(origin, None)
    remember_printer_origin(origin)


# OrcaSlicer forgets every grant when the plugin is installed or updated. The
# printers it was allowed to reach are kept here so that the next load declares
# them in its one combined question, instead of each printer bringing its own
# question in the middle of work. The file sits below Orca's data folder, which
# a plugin reads and writes without asking, at a path known before
# orca.host.plugin.storage() exists. A subscription keeps one file per Orca
# account, as its storage does.
PRINTER_ORIGIN_MEMORY_LIMIT = 16
PRINTER_ORIGIN_MEMORY_DAYS = 180
_PRINTER_ORIGIN_MEMORY = None
_PRINTER_ORIGIN_MEMORY_LOCK = threading.Lock()


def printer_origin_memory_path():
    """Where remembered printer addresses live; "" in an unfamiliar layout."""
    parts = os.path.abspath(PLUGIN_DIR).replace("\\", "/").split("/")
    lowered = [part.lower() for part in parts]
    if "orca_plugins" not in lowered:
        return ""
    index = len(lowered) - 1 - lowered[::-1].index("orca_plugins")
    data_root = "/".join(parts[:index])
    if not data_root:
        return ""
    scope = "local"
    if index + 2 < len(parts) and parts[index + 1] == "_subscribed":
        account = parts[index + 2]
        if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", account) is None:
            return ""
        scope = "account-" + account
    return os.path.join(data_root, ".filamenthub", "printer-origins", scope + ".json")


def _read_printer_origin_memory():
    path = printer_origin_memory_path()
    if not path:
        return {}
    try:
        with open(path, "rb") as stream:
            raw = stream.read(64 * 1024 + 1)
        decoded = json.loads(raw.decode("utf-8")) if len(raw) <= 64 * 1024 else None
    except (OSError, ValueError):
        return {}
    origins = decoded.get("origins") if isinstance(decoded, dict) else None
    if not isinstance(origins, dict):
        return {}
    oldest = (datetime.date.today() - datetime.timedelta(days=PRINTER_ORIGIN_MEMORY_DAYS)).isoformat()
    kept = {
        origin: day for origin, day in origins.items()
        if isinstance(origin, str) and isinstance(day, str)
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day >= oldest
        and printer_address_origin(origin) == origin
    }
    newest = sorted(kept, key=lambda origin: (kept[origin], origin), reverse=True)
    return {origin: kept[origin] for origin in newest[:PRINTER_ORIGIN_MEMORY_LIMIT]}


def remembered_printer_origins():
    """Printer addresses allowed before, newest first, for the load question."""
    global _PRINTER_ORIGIN_MEMORY
    with _PRINTER_ORIGIN_MEMORY_LOCK:
        if _PRINTER_ORIGIN_MEMORY is None:
            _PRINTER_ORIGIN_MEMORY = _read_printer_origin_memory()
        return sorted(
            _PRINTER_ORIGIN_MEMORY,
            key=lambda origin: (_PRINTER_ORIGIN_MEMORY[origin], origin),
            reverse=True,
        )


def remember_printer_origin(origin):
    """Note an allowed printer address; written at most once a day per address."""
    global _PRINTER_ORIGIN_MEMORY
    today = datetime.date.today().isoformat()
    with _PRINTER_ORIGIN_MEMORY_LOCK:
        if _PRINTER_ORIGIN_MEMORY is None:
            _PRINTER_ORIGIN_MEMORY = _read_printer_origin_memory()
        if _PRINTER_ORIGIN_MEMORY.get(origin) == today:
            return
        updated = dict(_PRINTER_ORIGIN_MEMORY)
        updated[origin] = today
        newest = sorted(updated, key=lambda item: (updated[item], item), reverse=True)
        updated = {item: updated[item] for item in newest[:PRINTER_ORIGIN_MEMORY_LIMIT]}
        path = printer_origin_memory_path()
        if path:
            payload = json.dumps(
                {"version": 1, "origins": updated}, sort_keys=True, indent=1
            ).encode("utf-8")
            try:
                os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
                write_bytes_atomic(path, payload, mode=0o600)
            except (OSError, RuntimeError) as exc:
                # The printer still works; only the next update asks about it again.
                fh_log("printer address memory not saved: %s" % failure_text(exc))
                return
        _PRINTER_ORIGIN_MEMORY = updated


# OrcaSlicer writes each slice to a file of its own below <temp>/orcaslicer_model,
# outside the data folder, and the name changes with every launch and plate.
# Outside the slicing step OrcaSlicer judges a read of that file on its own, so
# keeping a copy for printers that count no filament would ask about every new
# file. The folder is declared in the load question instead: the one the host
# was last seen using, and until then the temporary folder it will use.
ORCA_SLICE_FOLDER_NAME = "orcaslicer_model"


def _orca_slice_folder_of(path):
    """The orcaslicer_model folder a host G-code file lies in, or ""."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return ""
    parts = os.path.normpath(path).split(os.sep)
    lowered = [part.lower() for part in parts]
    if ORCA_SLICE_FOLDER_NAME not in lowered[:-1]:
        return ""
    index = len(lowered) - 1 - lowered[::-1].index(ORCA_SLICE_FOLDER_NAME)
    return os.sep.join(parts[: index + 1])


def orca_slice_folder_memory_path():
    memory = printer_origin_memory_path()
    if not memory:
        return ""
    return os.path.join(
        os.path.dirname(os.path.dirname(memory)), "slice-folder", os.path.basename(memory)
    )


def _remembered_orca_slice_folder():
    path = orca_slice_folder_memory_path()
    if not path:
        return ""
    try:
        with open(path, "rb") as stream:
            raw = stream.read(4096 + 1)
        decoded = json.loads(raw.decode("utf-8")) if len(raw) <= 4096 else None
    except (OSError, ValueError):
        return ""
    folder = decoded.get("folder") if isinstance(decoded, dict) else None
    if not isinstance(folder, str) or not folder:
        return ""
    probe = os.path.join(folder, "x.gcode")
    return folder if _orca_slice_folder_of(probe) == os.path.normpath(folder) else ""


def _expected_orca_slice_folder():
    """<temp>/orcaslicer_model as the host computes it, without touching the disk."""
    try:
        candidates = tempfile._candidate_tempdir_list()
    except Exception:
        return ""
    for base in candidates:
        if isinstance(base, str) and os.path.isabs(base) and os.path.isdir(base):
            if sys.platform != "win32" and hasattr(os, "getuid"):
                base = os.path.join(base, "orcaslicer_%d" % os.getuid())
            return os.path.normpath(os.path.join(base, ORCA_SLICE_FOLDER_NAME))
    return ""


def orca_slice_read_targets():
    """Folder trees the load question asks to read, for the host's slice files."""
    targets = []
    for folder in (_remembered_orca_slice_folder(), _expected_orca_slice_folder()):
        if folder:
            tree = os.path.join(folder, "*")
            if tree not in targets:
                targets.append(tree)
    return targets


def remember_orca_slice_folder(gcode_path):
    """Note the folder the host writes slices to, for the next load question."""
    folder = _orca_slice_folder_of(gcode_path)
    path = orca_slice_folder_memory_path()
    if not folder or not path or folder == _remembered_orca_slice_folder():
        return
    payload = json.dumps({"version": 1, "folder": folder}, indent=1).encode("utf-8")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        write_bytes_atomic(path, payload, mode=0o600)
    except (OSError, RuntimeError) as exc:
        fh_log("slice folder memory not saved: %s" % failure_text(exc))


_UNATTENDED_READS = threading.local()


@contextmanager
def unattended_printer_reads():
    """Mark every printer read inside as work no person is waiting for.

    A sync reads several things from one Klipper printer. Each of them would
    put its own question in front of the person about an address OrcaSlicer
    has just refused, so inside this block a refused address is left alone.
    """
    previous = getattr(_UNATTENDED_READS, "active", False)
    _UNATTENDED_READS.active = True
    try:
        yield
    finally:
        _UNATTENDED_READS.active = previous


def _moonraker_json(
    connection, path, payload=None, timeout=None, raw_text=False, unattended=False
):
    """Call only the endpoint read from Orca's local machine preset.

    ``unattended`` marks a call no person is waiting for: it is skipped, as
    still awaiting permission, while the address was refused a moment ago.
    """
    host_key = str(connection.get("print_host") or "").strip().lower()
    unattended = unattended or getattr(_UNATTENDED_READS, "active", False)
    if unattended and _host_permission_quiet(host_key):
        return 0, {}, HOST_PERMISSION_PENDING
    base_url = _moonraker_base_url(connection.get("print_host"))
    headers = {
        "Accept": "application/json",
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
    }
    api_key = str(connection.get("api_key") or "")
    if api_key:
        headers["X-Api-Key"] = api_key
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    request = _plugin_request(
        base_url + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        ask_for_printer_address(base_url)
    except PermissionError:
        # The read itself is not tried: it would bring a second question,
        # about this one path.
        _note_host_permission(host_key, True)
        return 0, {}, HOST_PERMISSION_PENDING
    try:
        with _urlopen_authorized(
            request,
            min(HTTP_TIMEOUT, timeout if timeout is not None else 10),
        ) as response:
            status = response.getcode()
            body = _read_response_limited(response)
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read(MAX_RESPONSE_BYTES)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        # OrcaSlicer asking the person about this address is not a printer that is down.
        if _host_denied(exc):
            _note_host_permission(host_key, True)
            return 0, {}, HOST_PERMISSION_PENDING
        return 0, {}, str(exc)
    _note_host_permission(host_key, False)
    if raw_text:
        return status, body.decode("utf-8", errors="replace"), ""
    try:
        decoded = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, ValueError):
        return status, {}, "invalid JSON"
    return status, decoded if isinstance(decoded, dict) else {}, ""


def _own_site_urls():
    """The addresses FilamentHub answers on for the account in use."""
    own_sites = {SITE_URL}
    if account_origin() == PROD_SITE_URL:
        own_sites.update(PROD_SITE_URLS.values())
    return own_sites


def _happy_hare_inventory_digest(connection):
    status, body, _error = _moonraker_json(connection, "/server/config")
    result = body.get("result") if status == 200 and isinstance(body, dict) else None
    config = result.get("config") if isinstance(result, dict) else None
    spoolman = config.get("spoolman") if isinstance(config, dict) else None
    server = spoolman.get("server") if isinstance(spoolman, dict) else None
    if not isinstance(server, str):
        return None
    try:
        parsed = urllib.parse.urlsplit(server)
    except ValueError:
        return None
    own_sites = _own_site_urls()
    if not any(
        (parsed.scheme, parsed.netloc) == (site.scheme, site.netloc)
        for site in map(urllib.parse.urlsplit, own_sites)
    ):
        return None
    match = re.fullmatch(r"/api/v1/spool_compat/([A-Za-z0-9_-]+)/*", parsed.path)
    if not match or parsed.query or parsed.fragment:
        return None
    return hashlib.sha256(match.group(1).encode()).hexdigest()


def read_happy_hare_snapshot(connection):
    """Read one complete Happy Hare topology through Moonraker, without writes."""
    query_status, query, query_error = _moonraker_json(
        connection,
        "/printer/objects/query",
        {"objects": HAPPY_HARE_STATUS_OBJECTS},
    )
    if query_status != 200:
        raise RuntimeError(query_error or "Moonraker query HTTP %s" % query_status)
    result = query.get("result")
    status_map = result.get("status") if isinstance(result, dict) else None
    snapshot = parse_happy_hare_status(status_map)

    info_status, info, _info_error = _moonraker_json(
        connection, "/printer/info"
    )
    info_result = info.get("result") if info_status == 200 else None
    snapshot["printer_hostname"] = (
        str(info_result.get("hostname") or "")[:200]
        if isinstance(info_result, dict)
        else ""
    )
    snapshot["inventory_key_digest"] = _happy_hare_inventory_digest(connection)
    return snapshot


def read_qidi_box_snapshot(connection):
    """Read QIDI Box slots through Moonraker, without writes."""
    status, body, error = _moonraker_json(
        connection, "/printer/objects/query", {"objects": qidi_box_query()}
    )
    if status != 200:
        raise RuntimeError(error or "Moonraker query HTTP %s" % status)
    result = body.get("result")
    state = result.get("status") if isinstance(result, dict) else None
    variables = qidi_box_variables(state)
    dict_status, text, _dict_error = _moonraker_json(
        connection, _QIDI_DICT_PATH, raw_text=True
    )
    return {
        "qidi_slots": parse_qidi_box_slots(state, variables, text if dict_status == 200 else "")
    }


def read_snapmaker_snapshot(connection):
    """Read a Snapmaker U1's four heads through Moonraker, without writes."""
    status, body, error = _moonraker_json(
        connection, "/printer/objects/query", {"objects": snapmaker_query()}
    )
    if status != 200:
        raise RuntimeError(error or "Moonraker query HTTP %s" % status)
    result = body.get("result")
    state = result.get("status") if isinstance(result, dict) else None
    # The same upload as a QIDI Box: slots of a Klipper feeder that is not Happy Hare.
    return {"qidi_slots": parse_snapmaker_slots(state)}


def read_printer_material_snapshot(connection):
    """Happy Hare snapshot, or {"qidi_slots": [...]} for a QIDI Box or Snapmaker U1."""
    status, body, error = _moonraker_json(connection, "/printer/objects/list")
    result = body.get("result")
    objects = result.get("objects") if isinstance(result, dict) else None
    if status != 200 or not isinstance(objects, list):
        raise RuntimeError(error or "Moonraker objects HTTP %s" % status)
    if "mmu" in objects:
        return read_happy_hare_snapshot(connection)
    if _qidi_box_present(objects):
        return read_qidi_box_snapshot(connection)
    if _snapmaker_present(objects):
        return read_snapmaker_snapshot(connection)
    raise ValueError("no supported material system")


def upload_qidi_box_snapshot(token, physical_printer_id, snapshot):
    return http_post_json(
        "/orcaslicer/preset-slot-sync/moonraker/snapshot",
        token,
        {
            "physical_printer_id": physical_printer_id,
            "snapshot_ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "slots": snapshot["qidi_slots"],
        },
    )


def upload_printer_material_snapshot(token, physical_printer_id, snapshot):
    if "qidi_slots" in snapshot:
        return upload_qidi_box_snapshot(token, physical_printer_id, snapshot)
    return upload_happy_hare_snapshot(token, physical_printer_id, snapshot)


def upload_happy_hare_snapshot(token, physical_printer_id, snapshot):
    payload = {
        "physical_printer_id": physical_printer_id,
        "gate_count": snapshot["gate_count"],
        "snapshot_ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "gates": snapshot["gates"],
        "spool_ids": snapshot.get("actual_spool_ids") if snapshot.get("spool_ids_known") else None,
        "inventory_key_digest": snapshot.get("inventory_key_digest"),
        "selected_gate": snapshot.get("selected_gate"),
        "filament_loaded": snapshot.get("filament_loaded"),
        "tag_read_capable": bool(snapshot.get("tag_read_capable")),
    }
    if isinstance(snapshot.get("has_bypass"), bool):
        payload["has_bypass"] = snapshot["has_bypass"]
    if isinstance(snapshot.get("bypass"), dict):
        payload["bypass"] = snapshot["bypass"]
    status, body = http_post_json(
        "/orcaslicer/preset-slot-sync/hh/snapshot",
        token,
        payload,
    )
    if status != 200:
        return status, {}
    try:
        result = json.loads(body.decode("utf-8")) or {}
    except (AttributeError, UnicodeDecodeError, ValueError):
        result = {}
    return status, result if isinstance(result, dict) else {}


def _filamenthub_json_get(path, token):
    status, body = http_get(path, token=token)
    if status != 200:
        return status, None
    try:
        decoded = json.loads(body.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return status, None
    return status, decoded


def _plugin_material_server_inventory(token, source_instance_id=None):
    if source_instance_id is None:
        source_instance_id = plugin_source_instance_id()
    status, context = _filamenthub_json_get(
        "/orcaslicer/preset-slot-sync/plugin-context?source_instance_id="
        + urllib.parse.quote(source_instance_id, safe=""),
        token,
    )
    if status == 401:
        return None, "auth"
    if status == 403:
        return None, "access"
    if status != 200:
        return None, "server"
    if (
        not isinstance(context, dict)
        or context.get("source_instance_id") != source_instance_id
        or not isinstance(context.get("printers"), list)
    ):
        return None, "server"
    return {
        "source_instance_id": source_instance_id,
        "printers": [
            item for item in context["printers"] if isinstance(item, dict)
        ],
    }, None


def _material_commit_context(
    token,
    source_instance_id,
    provider,
    physical_printer_id,
    material_system_id,
    commit,
):
    """Re-read and match one committed slot before a local device operation."""
    inventory, error = _plugin_material_server_inventory(
        token, source_instance_id=source_instance_id
    )
    if error or inventory is None:
        return None, None, None, error or "server"
    device = next(
        (item for item in inventory["printers"]
         if item.get("id") == physical_printer_id),
        None,
    )
    if device is None:
        return None, None, None, "connection_not_found"
    system = next(
        (
            item for item in device.get("material_systems") or []
            if isinstance(item, dict)
            and item.get("id") == material_system_id
            and item.get("provider") == provider
        ),
        None,
    )
    if system is None:
        return device, None, None, "material_system_not_found"
    slot = next(
        (
            item for item in system.get("slots") or []
            if isinstance(item, dict)
            and item.get("material_slot_id") == commit.get("materialSlotId")
        ),
        None,
    )
    if slot is None:
        return device, system, None, "slot_not_found"
    current_desired = None
    if any(slot.get(key) is not None for key in ("preset_id", "spool_id", "source_ts")):
        current_desired = {
            "presetId": slot.get("preset_id"),
            "spoolId": slot.get("spool_id"),
            "sourceTs": str(slot.get("source_ts") or "") or None,
        }
    if (
        slot.get("provider_index") != commit.get("providerIndex")
        or slot.get("assignment_revision") != commit.get("assignmentRevision")
        or current_desired != commit.get("desired")
    ):
        return device, system, slot, "stale_assignment"
    return device, system, slot, None


def _decode_json_object(body):
    try:
        value = json.loads(body.decode("utf-8")) if body else {}
    except (AttributeError, UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _valid_immediate_material_commit(value):
    if not isinstance(value, dict) or set(value) != {
        "materialSlotId", "providerIndex", "assignmentRevision", "desired"
    }:
        return False
    if (
        type(value.get("materialSlotId")) is not int
        or value["materialSlotId"] <= 0
        or type(value.get("providerIndex")) is not int
        or not 0 <= value["providerIndex"] <= 1023
        or type(value.get("assignmentRevision")) is not int
        or value["assignmentRevision"] < 0
    ):
        return False
    desired = value.get("desired")
    if desired is None:
        return True
    if not isinstance(desired, dict) or set(desired) != {
        "presetId", "spoolId", "sourceTs"
    }:
        return False
    return (
        (desired["presetId"] is None
         or type(desired["presetId"]) is int and desired["presetId"] > 0)
        and (desired["spoolId"] is None
             or type(desired["spoolId"]) is int and desired["spoolId"] > 0)
        and (desired["sourceTs"] is None
             or isinstance(desired["sourceTs"], str)
             and 0 < len(desired["sourceTs"]) <= 64)
    )


# Compatibility name for the existing Happy Hare reconciliation path.
_happy_hare_server_inventory = _plugin_material_server_inventory


def resolve_happy_hare_connection(
    token,
    local_connections,
    physical_printer_id,
    inventory=None,
    reader=None,
):
    """Resolve one server-owned printer to one local Orca connection.

    Stable ``connection_ref`` wins.  The only fallback is an exact hostname
    reported by Moonraker itself; display names, model names and endpoints from
    the web page are never used to guess a LAN target.
    """
    if inventory is None:
        inventory, inventory_error = _happy_hare_server_inventory(token)
        if inventory_error or inventory is None:
            return None, None, None, inventory_error or "server"
    device = next(
        (
            item
            for item in inventory["printers"]
            if item.get("id") == physical_printer_id
        ),
        None,
    )
    if device is None:
        return None, None, None, "not_found"
    connection, error = _bound_local_connection(device, local_connections)
    if connection is None:
        return None, None, device, error
    try:
        snapshot = (reader or read_happy_hare_snapshot)(connection)
    except (RuntimeError, ValueError) as exc:
        fh_log("Happy Hare read failed for bound connection: %s" % exc)
        return None, None, device, "unreachable"
    return connection, snapshot, device, None


def _bound_local_connection(device, local_connections):
    """The one local connection bound to a printer card: ``(connection, error)``."""
    local_by_ref = {}
    duplicate_refs = set()
    for connection in local_connections or []:
        connection_ref = connection.get("connection_ref")
        if not connection_ref:
            continue
        if connection_ref in local_by_ref:
            duplicate_refs.add(connection_ref)
        else:
            local_by_ref[connection_ref] = connection
    exact = []
    connection_refs = device.get("connection_refs")
    if not isinstance(connection_refs, list):
        return None, "server"
    for connection_ref in connection_refs:
        if not isinstance(connection_ref, str):
            continue
        if connection_ref in duplicate_refs:
            continue
        connection = local_by_ref.get(connection_ref)
        if connection is not None:
            exact.append(connection)
    # Different configuration refs can explicitly bind to the same endpoint.
    # They are aliases of one local connection, not competing physical devices.
    unique_exact = {}
    for item in exact:
        try:
            endpoint = _moonraker_base_url(item.get("print_host"))
        except ValueError:
            continue
        unique_exact[(endpoint, item.get("api_key") or "")] = item
    if len(unique_exact) == 1:
        return next(iter(unique_exact.values())), None
    if len(unique_exact) > 1:
        return None, "ambiguous_connection"
    return None, "connection_not_found"


def _desired_happy_hare_spools(physical_printer, material_system_id):
    systems = physical_printer.get("material_systems")
    if not isinstance(systems, list):
        return None
    system = next(
        (
            item
            for item in systems
            if isinstance(item, dict) and item.get("id") == material_system_id
        ),
        None,
    )
    if system is None or system.get("provider") != "happy_hare":
        return None
    desired = {}
    for slot in system.get("slots") or []:
        if not isinstance(slot, dict) or not slot.get("active", True):
            continue
        index = slot.get("provider_index")
        if not isinstance(index, int) or index < 0:
            continue
        spool_id = slot.get("spool_id")
        desired[index] = spool_id if isinstance(spool_id, int) and spool_id > 0 else None
    return desired


def _happy_hare_assignment_changes(actual_spool_ids, desired_spool_ids):
    changes = []
    for gate, actual in enumerate(actual_spool_ids):
        desired = desired_spool_ids.get(gate)
        if actual != desired:
            changes.append({
                "gate": gate,
                "actualSpoolId": actual,
                "desiredSpoolId": desired,
            })
    return changes


def _happy_hare_reconciliation_payload(
    physical_printer_id,
    material_system_id,
    connection,
    snapshot,
    expected_desired=None,
):
    connection_ref = connection.get("connection_ref")
    if not isinstance(connection_ref, str) or not connection_ref:
        return None
    actual_spool_ids = snapshot.get("actual_spool_ids") or []
    gates = []
    for gate_item in snapshot.get("gates") or []:
        gate = gate_item.get("gate") if isinstance(gate_item, dict) else None
        if not isinstance(gate, int) or gate < 0 or gate >= len(actual_spool_ids):
            return None
        gates.append({
            "gate": gate,
            "status": gate_item.get("status", -1),
            "spool_id": actual_spool_ids[gate],
        })
    if {item["gate"] for item in gates} != set(range(snapshot["gate_count"])):
        return None
    payload = {
        "source_instance_id": plugin_source_instance_id(),
        "connection_ref": connection_ref,
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "gate_count": snapshot["gate_count"],
        "spool_ids_known": bool(snapshot.get("spool_ids_known")),
        "gates": gates,
    }
    if expected_desired is not None:
        payload["expected_desired"] = expected_desired
    return payload


def _decode_happy_hare_reconciliation(result):
    def differences(key):
        decoded = []
        for item in result.get(key) or []:
            if not isinstance(item, dict) or not isinstance(item.get("gate"), int):
                continue
            decoded.append({
                "gate": item["gate"],
                "actualSpoolId": item.get("actual_spool_id"),
                "desiredSpoolId": item.get("desired_spool_id"),
            })
        return decoded

    import_changes = []
    for item in result.get("import_changes") or []:
        if not isinstance(item, dict) or not isinstance(item.get("gate"), int):
            continue
        import_changes.append({
            "gate": item["gate"],
            "proposedSpoolId": item.get("proposed_spool_id"),
            "desiredSpoolId": item.get("desired_spool_id"),
            "source": item.get("source"),
        })
    unresolved = []
    for item in result.get("unresolved") or []:
        if not isinstance(item, dict) or not isinstance(item.get("gate"), int):
            continue
        unresolved.append({"gate": item["gate"], "reason": item.get("reason")})
    desired_assignments = []
    for item in result.get("desired_assignments") or []:
        if not isinstance(item, dict) or not isinstance(item.get("gate"), int):
            continue
        desired_assignments.append({
            "gate": item["gate"],
            "spool_id": item.get("spool_id"),
        })
    return {
        "changes": differences("printer_changes"),
        "importChanges": import_changes,
        "unresolved": unresolved,
        "desiredAssignments": desired_assignments,
        "adoptedGates": int(result.get("adopted_gates") or 0),
    }


def request_happy_hare_reconciliation(
    token,
    operation,
    physical_printer_id,
    material_system_id,
    connection,
    snapshot,
    expected_desired=None,
):
    payload = _happy_hare_reconciliation_payload(
        physical_printer_id,
        material_system_id,
        connection,
        snapshot,
        expected_desired,
    )
    if payload is None:
        return 400, {}
    status, body = http_post_json(
        "/orcaslicer/preset-slot-sync/hh/reconciliation/" + operation,
        token,
        payload,
    )
    if status != 200:
        return status, {}
    try:
        result = json.loads(body.decode("utf-8")) or {}
    except (AttributeError, UnicodeDecodeError, ValueError):
        return status, {}
    if not isinstance(result, dict):
        return status, {}
    return status, _decode_happy_hare_reconciliation(result)


def sync_happy_hare_topologies(token, local_connections):
    """Quietly upload complete read-only HH snapshots during normal sync."""
    if not token or not local_connections:
        return 0, 0
    inventory, inventory_error = _happy_hare_server_inventory(token)
    if inventory_error or inventory is None:
        return 0, len(local_connections)
    with unattended_printer_reads():
        return _sync_happy_hare_topologies(token, local_connections, inventory)


def _sync_happy_hare_topologies(token, local_connections, inventory):
    try:
        link_moonraker_usage(token, inventory, local_connections)
    except PluginLifecycleStopped:
        raise
    except Exception as exc:
        fh_log("Moonraker usage link failed: %s" % failure_text(exc))
    synced = failed = 0
    for device in inventory["printers"]:
        physical_printer_id = device.get("id")
        if not isinstance(physical_printer_id, int):
            continue
        _connection, snapshot, _device, error = resolve_happy_hare_connection(
            token,
            local_connections,
            physical_printer_id,
            inventory=inventory,
            reader=read_printer_material_snapshot,
        )
        if error or snapshot is None:
            if error not in {"connection_not_found"}:
                failed += 1
            continue
        status, _result = upload_printer_material_snapshot(
            token, physical_printer_id, snapshot
        )
        if status == 200:
            synced += 1
        else:
            failed += 1
    if synced or failed:
        fh_log("Happy Hare topology sync: synced=%d failed=%d" % (synced, failed))
    return synced, failed


def send_printer_observations(token, observations, source_instance_id="", *, snapshot_complete=None):
    """POST observed printer connection data. The backend records it raw; the
    plugin makes no physical-printer identity decisions."""
    if not token:
        return None, {}
    status, body = http_post_json(
        "/orcaslicer/printer-connections/observe",
        token,
        {
            "observations": observations,
            "source_instance_id": source_instance_id or None,
            "snapshot_complete": (getattr(observations, "complete", True)
                                  if snapshot_complete is None else snapshot_complete),
        },
    )
    if status != 200:
        fh_log("printer observations HTTP %s for %d profile(s)" % (status, len(observations)))
        return status, {}
    try:
        result = json.loads(body.decode("utf-8")) or {}
    except (AttributeError, UnicodeDecodeError, ValueError):
        result = {}
    fh_log(
        "printer observations: sent=%d accepted=%d matched=%d unmatched=%d created=%d"
        % (
            len(observations),
            int(result.get("accepted") or 0),
            int(result.get("matched") or 0),
            int(result.get("unmatched") or 0),
            int(result.get("created") or 0),
        )
    )
    return status, result


RECOVERY_PROFILE_FOLDERS = {
    "filament": "filament",
    "machine": "machine",
    "process": "process",
}


def _is_managed_recovery_profile(kind, path, profile):
    if "[fh]" in str(profile.get("name") or "") or "@fh" in str(
        profile.get("name") or ""
    ):
        return True
    if kind == "filament":
        return managed_preset_id(path, profile) is not None
    return managed_profile_id(path, profile, kind) is not None


def _collect_recovery_presets(root, into, only_new, source):
    """Collect recoverable user presets from one live/backup Orca user tree."""
    try:
        accounts = os.listdir(root)
    except OSError:
        return
    for account in accounts:
        for kind, folder in RECOVERY_PROFILE_FOLDERS.items():
            base = os.path.join(root, account, folder)
            if not os.path.isdir(base):
                continue
            for dirpath, _dirs, files in os.walk(base):
                for fn in files:
                    if not fn.endswith(".json"):
                        continue
                    path = os.path.join(dirpath, fn)
                    try:
                        with open(path, "r", encoding="utf-8") as fh:
                            profile = json.load(fh)
                    except (OSError, ValueError):
                        continue
                    if not isinstance(profile, dict) or not profile:
                        continue
                    name = str(profile.get("name") or fn[:-len(".json")]).strip()
                    if not name or _is_managed_recovery_profile(kind, path, profile):
                        continue
                    # Two Orca accounts can legitimately contain differently
                    # edited presets with the same display name. Account is
                    # part of recovery identity; a live file still shadows an
                    # older backup of that same account/kind/name.
                    identity = "%s:%s:%s" % (kind, account, name)
                    if only_new and identity in into:
                        continue
                    into.setdefault(identity, {
                        "key": identity,
                        "kind": kind,
                        "name": name,
                        "account": account,
                        "profile": profile,
                        "source": source,
                    })


def scan_recovery_presets():
    """Find unmanaged filament, machine and process presets in live/backups.

    Live files win over version snapshots with the same kind/name. Managed
    FilamentHub files are repairable from the server and are deliberately kept
    out of this import list.
    """
    by_identity = {}
    _collect_recovery_presets(
        os.path.join(DATA_DIR, "user"),
        by_identity,
        only_new=False,
        source="live",
    )
    try:
        backups = [
            d for d in os.listdir(DATA_DIR) if d.startswith("user_backup")
        ]
        backups.sort(
            key=lambda name: os.path.getmtime(os.path.join(DATA_DIR, name)),
            reverse=True,
        )
    except OSError:
        backups = []
    for backup in backups:
        _collect_recovery_presets(
            os.path.join(DATA_DIR, backup),
            by_identity,
            only_new=True,
            source="backup",
        )
    return list(by_identity.values())


def scan_recovery_filaments():
    """Backward-compatible filament-only view used by older callers/tests."""
    return [item for item in scan_recovery_presets() if item["kind"] == "filament"]


def disambiguate_recovery_candidates(candidates):
    """Preserve same-named profiles when several Orca accounts are selected.

    FilamentHub profile identity cannot safely distinguish two recovered rows
    that have the same kind and display name. Keep the familiar name when only
    one is selected; when both are selected, append the source account to each
    recovered copy instead of silently letting the second overwrite the first.
    """
    counts = {}
    for candidate in candidates:
        identity = (candidate["kind"], candidate["name"])
        counts[identity] = counts.get(identity, 0) + 1

    result = []
    for candidate in candidates:
        identity = (candidate["kind"], candidate["name"])
        if counts[identity] < 2:
            result.append(candidate)
            continue
        account = str(candidate.get("account") or "Orca")
        suffix = " [%s]" % account
        recovered_name = candidate["name"][: max(1, 200 - len(suffix))] + suffix
        recovered = dict(candidate)
        recovered["name"] = recovered_name
        recovered["profile"] = {
            **candidate["profile"],
            "name": recovered_name,
        }
        result.append(recovered)
    return result


def preset_config_dict(preset, include_metadata=False):
    """Return the host-resolved, JSON-safe configuration for one preset.

    This is the normal integration path: Orca owns preset loading and
    inheritance, while the plugin consumes the public Preset API. Metadata that
    is not a config option is copied only when the host exposes it directly.
    """
    settings = {}
    for key in preset.config_keys():
        try:
            value = preset.config_value(key)
        except Exception:
            continue
        if value is None or isinstance(value, (str, int, float, bool, list, dict)):
            settings[key] = value
    if include_metadata:
        name = str(getattr(preset, "name", "") or "")
        if name:
            settings["name"] = name
        bundle_id = str(getattr(preset, "bundle_id", "") or "")
        if bundle_id:
            settings["bundle_id"] = bundle_id
    return settings


def _loaded_preset_metadata(collection, preset, local_profile):
    """Read identity metadata along the inheritance chain Orca actually loaded.

    ``Preset.filament_id`` and ``Preset.setting_id`` exist in Orca's C++ model,
    but the current Python host binding exposes neither property.  The host does
    expose the loaded preset's backing file and ``find_preset``; use only those
    host-selected files for metadata while keeping all resolved print settings
    on the public ``config_value`` API.
    """
    metadata = {}
    current = preset
    first_profile = local_profile if isinstance(local_profile, dict) else None
    visited = set()
    for _depth in range(16):
        name = str(getattr(current, "name", "") or "").strip()
        if not name or name in visited:
            break
        visited.add(name)
        raw = first_profile
        first_profile = None
        if raw is None:
            path = str(getattr(current, "file", "") or "").strip()
            if not path or not path.lower().endswith(".json"):
                break
            try:
                if os.path.getsize(path) > 2 * 1024 * 1024:
                    break
                with open(path, "r", encoding="utf-8") as fh:
                    candidate = json.load(fh)
                raw = candidate if isinstance(candidate, dict) else None
            except (OSError, ValueError):
                break
        if not isinstance(raw, dict):
            break
        for key in ("setting_id", "filament_id"):
            value = raw.get(key)
            if key not in metadata and isinstance(value, str) and value.strip():
                metadata[key] = value.strip()
        if "filament_id" in metadata:
            break
        parent_name = _parent_name(raw)
        if not parent_name:
            break
        try:
            current = collection.find_preset(parent_name)
        except Exception:
            break
        if current is None:
            break
    return metadata


def scan_managed_host_filaments():
    """Resolved managed material presets currently loaded by Orca.

    Bambu needs the provider family ``filament_id`` as well as the exact
    ``setting_id``. Those values are inheritance results owned by Orca, so a
    server export or a raw JSON file is not an honest substitute for the host's
    loaded Preset object.
    """
    local_entries = scan_local_fh_presets(user_filament_dir())
    local_names = {}
    for preset_id, entry in local_entries.items():
        path = entry.get("path") or ""
        if path:
            local_names[os.path.basename(path)[:-len(".json")]] = preset_id
        profile_name = str((entry.get("profile") or {}).get("name") or "").strip()
        if profile_name:
            local_names[profile_name] = preset_id

    resolved = {}
    try:
        filaments = orca.host.preset_bundle().filaments
        for index in range(filaments.size()):
            preset = filaments.preset(index)
            name = str(getattr(preset, "name", "") or "").strip()
            preset_id = preset_id_from_bundle(
                str(getattr(preset, "bundle_id", "") or "")
            )
            if preset_id is None:
                preset_id = local_names.get(name)
            if preset_id is None:
                continue
            profile = preset_config_dict(preset, include_metadata=True)
            local_profile = (local_entries.get(preset_id) or {}).get("profile") or {}
            for key in (
                "filament_type",
                "filament_colour",
                "default_filament_colour",
                "nozzle_temperature_range_low",
                "nozzle_temperature_range_high",
            ):
                if key in profile:
                    continue
                try:
                    value = preset.config_value(key)
                except Exception:
                    continue
                if value is None or isinstance(value, (str, int, float, bool, list, dict)):
                    profile[key] = value
            metadata = _loaded_preset_metadata(filaments, preset, local_profile)
            profile.update(metadata)
            profile["name"] = name or str(profile.get("name") or "")
            resolved[preset_id] = profile
    except Exception as exc:
        fh_log("managed material host scan failed: %s" % failure_text(exc))
    return resolved


def _snapshot_loaded_managed_presets(*, log_errors=True):
    """Copy identities from the live collection on the UI thread."""
    legacy_ids = set()
    local_files = set()
    try:
        filaments = orca.host.preset_bundle().filaments
        for index in range(filaments.size()):
            preset = filaments.preset(index)
            bundle_id = getattr(preset, "bundle_id", "")
            if bundle_id == BUNDLE_ID:
                path = getattr(preset, "file", "")
                if path:
                    local_files.add(os.path.normcase(os.path.normpath(path)))
            else:
                preset_id = preset_id_from_bundle(bundle_id)
                if preset_id is not None:
                    legacy_ids.add(preset_id)
    except Exception as exc:
        if log_errors:
            fh_log("loaded managed preset scan unavailable: %s" % failure_text(exc))
        return None
    return legacy_ids, local_files


def _resolve_loaded_managed_preset_ids(snapshot, local_entries):
    """Match native bundle members to managed files by exact path."""
    if snapshot is None:
        return None
    legacy_ids, local_files = snapshot
    if not local_files:
        return legacy_ids
    # The host reports the bundle's ID, not the preset's FilamentHub ID.
    # Disk markers identify files already present in the host snapshot.
    return legacy_ids | {
        preset_id
        for preset_id, entry in local_entries.items()
        if os.path.normcase(os.path.normpath(entry["path"])) in local_files
    }


def scan_active_user_filaments():
    """Return only saved, unmanaged user filament presets from the active account.

    Orca's live Preset object can include editor changes that have not been
    written to disk yet. Importing that state would make a private draft appear
    in FilamentHub before the user saved it, so the persisted file is the source
    for this particular outbound path.
    """
    return _read_saved_filament_sources(_snapshot_user_filament_sources())


def _snapshot_user_filament_sources():
    sources = []
    try:
        filaments = orca.host.preset_bundle().filaments
        for i in range(filaments.size()):
            preset = filaments.preset(i)
            if not preset.is_user():
                continue
            name = str(getattr(preset, "name", "") or "").strip()
            if not name or "[fh]" in name or "@fh" in name:
                continue
            _, parent = _profile_parent(filaments, preset)
            sources.append((name, str(getattr(preset, "file", "") or ""),
                            complete_filament_draft({}, parent)))
    except Exception:
        pass
    return sources


def _read_saved_filament_sources(sources):
    candidates = []
    for name, path, inherited in sources:
        profile = _read_saved_user_filament(path, name)
        if profile is None:
            continue
        candidates.append({
            "name": name,
            "profile": profile,
            "upload_profile": {**inherited, **profile},
            "locator": _local_profile_locator_from_path(path, "filament", name),
        })
    return candidates


def saved_user_filament_profile(preset, expected_name):
    """Read one saved unmanaged filament profile without trusting live edits."""
    return _read_saved_user_filament(getattr(preset, "file", ""), expected_name)


def _read_saved_user_filament(path, expected_name):
    path = str(path or "").strip()
    if not path or not path.lower().endswith(".json"):
        return None
    account_root = os.path.abspath(
        os.path.join(DATA_DIR, "user", resolve_user_preset_folder())
    )
    candidate = os.path.abspath(path)
    managed_root = os.path.abspath(user_filament_dir())
    try:
        if os.path.normcase(os.path.commonpath((account_root, candidate))) != os.path.normcase(
            account_root
        ):
            return None
        if os.path.normcase(os.path.commonpath((managed_root, candidate))) == os.path.normcase(
            managed_root
        ):
            return None
        if os.path.getsize(candidate) > 2 * 1024 * 1024:
            return None
        with open(candidate, "r", encoding="utf-8") as fh:
            profile = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(profile, dict):
        return None
    saved_name = str(profile.get("name") or "").strip()
    if not saved_name or saved_name != expected_name:
        return None
    # A bundle preset saved through Orca's Save As can retain its old metadata,
    # but its new path makes it a user profile.  Directory ownership is the
    # authority here; never let copied FilamentHub markers turn it back into an
    # update of the managed source.
    if preset_id_from_bundle(profile.get("bundle_id")) is not None:
        profile = dict(profile)
        profile.pop("bundle_id", None)
        profile.pop("fhub_id", None)
        profile.pop("fhub_source", None)
    return profile


def _sync_preferences(token):
    """Read account sync preferences through the plugin-scoped endpoint."""
    defaults = {
        "available": False,
        "auto_import_local_presets": False,
        "sync_printer_endpoints": False,
        "printer_discovery_key": "",
        "manual_filament_recovery": False,
        "allow_filament_presets_import": False,
        "allow_filament_presets_export": False,
        "allow_printer_profiles_import": False,
        "allow_printer_profiles_export": False,
        "allow_print_profiles_import": False,
        "allow_print_profiles_export": False,
    }
    status, body = http_get("/orcaslicer/sync-prefs", token=token)
    defaults["status"] = status
    if status != 200:
        fh_log("sync-prefs HTTP %s -> privacy-safe defaults" % status)
        return defaults
    try:
        raw = json.loads(body.decode("utf-8")) or {}
        _remember_workshop_key(raw.get("shared_discovery_key"))
        return dict(defaults, **{
            "available": True,
            "auto_import_local_presets": bool(raw.get("auto_import_local_presets")),
            "sync_printer_endpoints": bool(raw.get("sync_printer_endpoints")),
            "printer_discovery_key": str(raw.get("printer_discovery_key") or ""),
            "manual_filament_recovery": raw.get("manual_filament_recovery") is True,
            "allow_filament_presets_import": bool(
                raw.get("allow_filament_presets_import")
            ),
            "allow_filament_presets_export": bool(
                raw.get("allow_filament_presets_export")
            ),
            "allow_printer_profiles_import": bool(
                raw.get("allow_printer_profiles_import")
            ),
            "allow_printer_profiles_export": bool(
                raw.get("allow_printer_profiles_export")
            ),
            "allow_print_profiles_import": bool(
                raw.get("allow_print_profiles_import")
            ),
            "allow_print_profiles_export": bool(
                raw.get("allow_print_profiles_export")
            ),
        })
    except ValueError:
        return defaults


def _printer_evidence_token(key, kind, value):
    if not re.fullmatch(r"[0-9a-f]{64}", str(key or "")) or not value:
        return None
    return hmac.new(bytes.fromhex(key), (kind + "\0" + value).encode("utf-8"), hashlib.sha256).hexdigest()


# The workshop's key from the site: members of one workshop sign a device with
# it and get the same token, so a printer one of them connected is recognised
# when another connects it. Empty outside a workshop and with a site that does
# not offer it; nothing signed with it is sent then, since an older site
# refuses fields it does not know.
_WORKSHOP_DISCOVERY = {"key": ""}


def _remember_workshop_key(value):
    key = str(value or "")
    _WORKSHOP_DISCOVERY["key"] = key if re.fullmatch(r"[0-9a-f]{64}", key) else ""


def _shared_identity(kind, raw, key=None):
    """The device as the workshop knows it; ``None`` without a workshop key."""
    if not kind or not raw:
        return None
    token = _printer_evidence_token(
        _WORKSHOP_DISCOVERY["key"] if key is None else key, "device", kind + "\0" + str(raw),
    )
    return {"kind": kind, "token": token} if token else None


def _with_shared_identity(payload, kind, raw, key=None):
    identity = _shared_identity(kind, raw, key)
    if identity is not None:
        payload["shared_identity"] = identity
    return payload


def _bridge_shared_identity(binding, raw_field):
    """Spread into a bridge snapshot: the linked device signed with the workshop's key."""
    identity = binding.get("device_identity") if isinstance(binding, dict) else None
    kind = identity.get("kind") if isinstance(identity, dict) else None
    shared = _shared_identity(kind, binding.get(raw_field)) if kind else None
    return {"shared_identity": shared} if shared else {}


def _connection_endpoint_token(key, host, provider):
    raw = str(host or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parts = urllib.parse.urlsplit(raw)
        provider = str(provider or "generic").strip().lower()
        scheme = (parts.scheme or "http").lower()
        hostname = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if not hostname:
        return None
    if port is None:
        port = {"http": 80, "https": 443, "mqtt": 1883, "mqtts": 8883}.get(scheme)
    canonical = "|".join([provider, scheme, hostname, str(port or ""), (parts.path or "").rstrip("/")])
    return _printer_evidence_token(key, "endpoint", canonical)


def _connection_host_token(key, host):
    """The address alone, whatever the connection type, port or path.

    One machine is often reachable several ways at one address (a Centauri
    Carbon as ElegooLink, Moonraker and OctoPrint profiles). The endpoint
    token differs for each; this one is the same, so FilamentHub can tell
    them to be one printer without ever receiving the address.
    """
    raw = str(host or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        hostname = (urllib.parse.urlsplit(raw).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return _printer_evidence_token(key, "host", hostname) if hostname else None


def _bridge_identities_by_host():
    """The device identity of every linked SDCP or Elegoo printer, by its address token.

    A printer linked by its own protocol is known to FilamentHub by its
    mainboard or serial. Its other OrcaSlicer profiles (Moonraker, OctoPrint)
    carry no identity of their own; with this they are reported as the same
    device instead of becoming more printer cards.
    """
    identities = {}
    for provider in PROFILE_LAN_PROVIDERS:
        for binding in _load_profile_lan_bindings(provider):
            if binding.get("host_token"):
                identities[binding["host_token"]] = {
                    "device_identity": binding["device_identity"],
                    **_bridge_shared_identity(binding, "device_id"),
                }
    return identities


def _remember_bridge_host_tokens(discovery_key):
    """Give links made before the address token theirs, once their printer has answered.

    The address itself is never stored: the token is computed from the address
    the printer answered at in this session.
    """
    for provider in PROFILE_LAN_PROVIDERS:
        with _PROFILE_LAN_KNOWN_HOSTS_LOCK:
            known = {
                device_id: host for (kind, host), device_id in _PROFILE_LAN_KNOWN_HOSTS.items()
                if kind == provider
            }
        if not known:
            continue
        try:
            with _PROFILE_LAN_CONFIG_LOCK:
                bindings = _load_profile_lan_bindings(provider)
                changed = False
                for binding in bindings:
                    token = _connection_host_token(discovery_key, known.get(binding["device_id"]))
                    if token and binding.get("host_token") != token:
                        binding["host_token"] = token
                        changed = True
                if changed:
                    _save_profile_lan_bindings(provider, bindings)
        except (OSError, ValueError) as exc:
            fh_log("%s address token not saved: %s" % (provider, failure_text(exc)))


def _observe_moonraker_identity(connection):
    # Read at every sync, for every printer OrcaSlicer knows: nobody waits for it.
    status, body, _ = _moonraker_json(
        connection, "/server/database/item?namespace=moonraker&key=instance_id", timeout=3,
        unattended=True,
    )
    result = body.get("result") if status == 200 else None
    value = result.get("value") if isinstance(result, dict) else None
    try:
        return uuid.UUID(str(value)).hex
    except (ValueError, AttributeError):
        return None


def _observations_for_sync(observations, share_endpoints=False, discovery_key="", local_connections=None):
    """Keep LAN addresses local unless the account explicitly opted in."""
    prepared = PrinterObservationSnapshot()
    prepared.complete = getattr(observations, "complete", True)
    identities = {}
    connections = {str(c.get("print_host")): c for c in local_connections or []}
    if discovery_key and connections:
        # No LAN I/O on Orca's UI thread; one bounded read per configured host.
        worker = globals().get("BACKGROUND_WORKER")
        current_generation = getattr(worker, "current_job_generation", None)
        run_in_generation = getattr(worker, "run_in_generation", None)
        generation = current_generation() if callable(current_generation) else None

        def observe_identity(connection):
            if callable(run_in_generation):
                return run_in_generation(
                    generation, _observe_moonraker_identity, connection
                )
            return _observe_moonraker_identity(connection)

        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                values = pool.map(observe_identity, connections.values())
                identities = dict(zip(connections, values))
        except (PermissionError, RuntimeError) as exc:
            # The host may refuse the pool's threads; the reads then run one by one.
            note_thread_denied("identity reads", exc)
            identities = {
                host: observe_identity(connection)
                for host, connection in connections.items()
            }
    bridge_identities = {}
    if discovery_key:
        try:
            _remember_bridge_host_tokens(discovery_key)
            bridge_identities = _bridge_identities_by_host()
        except Exception as exc:
            fh_log("linked printer identities unavailable: %s" % failure_text(exc))
    for observation in observations or []:
        item = dict(observation)
        host = str(item.get("print_host") or "")
        item["has_connection"] = bool(host)
        item["endpoint_token"] = _connection_endpoint_token(discovery_key, host, item.get("host_type"))
        host_token = _connection_host_token(discovery_key, host)
        if host_token:
            item["host_token"] = host_token
        identity = identities.get(host)
        if identity:
            item["device_identity"] = {
                "kind": "moonraker_instance",
                "token": _printer_evidence_token(discovery_key, "device", "moonraker_instance\0" + identity),
            }
            _with_shared_identity(item, "moonraker_instance", identity)
        elif host_token in bridge_identities:
            # The address of a printer already linked by its own protocol.
            item.update(
                {field: dict(value) for field, value in bridge_identities[host_token].items()}
            )
        if not share_endpoints:
            item["print_host"] = ""
        prepared.append(item)
    return prepared


def _draft_id(name):
    return "orca_local_" + hashlib.md5(name.encode("utf-8")).hexdigest()[:12]


IMPORTED_DRAFTS_FILE = os.path.join(PLUGIN_DIR, ".fh_imported.json")


def load_imported_draft_ids():
    """Draft-ids already pushed by auto-import, kept in plugin storage so each
    local preset is imported once: a draft the user later deletes on the site is
    not resurrected on the next sync."""
    try:
        with open(IMPORTED_DRAFTS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_imported_draft_ids(ids):
    try:
        write_json_atomic(IMPORTED_DRAFTS_FILE, ids)
    except OSError:
        pass


def push_filament_drafts(token, candidates, authoritative=True, recover_missing=False):
    """Push private drafts with durable per-profile identity.

    The display name is editable in Orca and therefore cannot be identity.  The
    same private registry used by machine/process profiles distinguishes a rename
    from Save As.  Only per-item acknowledgements count as success: an HTTP 200
    may still contain rejected rows.
    """
    imported = load_imported_draft_ids()
    identity_items = []
    for candidate in candidates:
        profile = candidate.get("profile") or {}
        identity_items.append({
            "name": candidate.get("name") or "",
            "locator": candidate.get("locator") or (
                "recovery:filament:%s" % (candidate.get("key") or candidate.get("name") or "")
            ),
            "settings": profile,
            "candidate": candidate,
        })
    account_id, identity_items, registry_saved = reconcile_local_profile_identities(
        "filament", identity_items, authoritative=authoritative
    )
    if not registry_saved:
        return []

    sent_ids = []
    batch = []
    batch_ids = []
    batch_candidates = []
    imported_changed = False
    server_supports_recovery = None

    def flush_batch():
        accepted = []
        if not batch:
            return accepted
        status, body = http_post_json(
            "/orcaslicer/filaments/import", token, {"profiles": list(batch)}
        )
        if status != 200:
            fh_log("filament draft push HTTP %s for %d profile(s)" % (status, len(batch)))
            return accepted
        try:
            response = json.loads(body.decode("utf-8")) or {}
        except (AttributeError, UnicodeDecodeError, ValueError):
            response = {}
        results = response.get("results")
        if not isinstance(results, list):
            fh_log("filament draft push returned no per-item results")
            return accepted
        for index, did in enumerate(batch_ids):
            item_result = results[index] if index < len(results) else None
            if (
                isinstance(item_result, dict)
                and item_result.get("status") in {"created", "updated", "skipped"}
            ):
                accepted.append(did)
                candidate = batch_candidates[index]
                review_state = item_result.get("review_state")
                decisions = item_result.get("important_decisions")
                if isinstance(review_state, str):
                    candidate["_draft_review_state"] = review_state
                if isinstance(decisions, int) and decisions >= 0:
                    candidate["_draft_decisions"] = decisions
            else:
                fh_log("filament draft %s was not accepted" % did)
        return accepted

    for item in identity_items:
        candidate = item["candidate"]
        did = local_profile_external_id(account_id, item["local_profile_id"])
        legacy_did = _draft_id(candidate["name"])
        candidate["_draft_sync_id"] = did
        if did in imported or legacy_did in imported:
            if recover_missing and not authoritative and server_supports_recovery is None:
                server_supports_recovery = (
                    _sync_preferences(token).get("manual_filament_recovery") is True
                )
            if not server_supports_recovery:
                if did not in imported:
                    imported[did] = imported[legacy_did]
                    imported_changed = True
                continue
        settings = dict(candidate.get("upload_profile") or candidate["profile"])
        if authoritative:
            capture_mode = "resolved_runtime"
        else:
            recovered_source = candidate.get("source")
            capture_mode = (
                "recovered_backup_json"
                if recovered_source == "backup"
                else "recovered_live_json"
            )
        batch.append({
            "name": candidate["name"][:200],
            "external_id": did,
            "orcaslicer_settings": settings,
            "source": "orcaslicer",
            "source_version": PLUGIN_VERSION,
            "capture_mode": capture_mode,
        })
        batch_ids.append(did)
        batch_candidates.append(candidate)
        if len(batch) >= 50:
            sent_ids.extend(flush_batch())
            batch, batch_ids, batch_candidates = [], [], []
    if batch:
        sent_ids.extend(flush_batch())
    if imported_changed:
        save_imported_draft_ids(imported)
    return sent_ids


# --------------------------------------------------------------------------- #
# Two-way sync (all plugin-side; the host is never touched). Mirrors the fork's
# model: identity is the "filamenthub:<id>" bundle_id while present, with the
# persistent .info sync_info as fallback after Orca saves the preset. The
# FilamentHub version is preset.updated_at; a local edit is detected by a content hash. A small state
# private state file records, per preset, the (updated_at, hash) at the last
# sync so we can tell "remote changed" from "edited in OrcaSlicer".
#   * remote newer than last sync  -> pull (download + overwrite local)
#   * local hash changed           -> push (POST to the import endpoint; the
#                                     backend updates the owned preset or forks a
#                                     non-owned one into a new user preset)
#   * neither                      -> skip (never re-apply an unchanged preset)
#   * both changed                 -> keep both copies and report a conflict;
#                                     neither side wins silently.
# --------------------------------------------------------------------------- #
BUNDLE_PREFIX = "filamenthub:"
# Raised when FilamentHub changes what a managed profile contains; a file
# written under an older format is downloaded again once. 2: universal parent
# and explicit printer compatibility.
MANAGED_EXPORT_FORMAT = 2
SYNC_STATE_FILE = os.path.join(PLUGIN_DIR, ".fh_sync.json")
# Fields that don't represent user intent (identity/bookkeeping) are excluded
# from the content hash so re-tagging or a metadata bump doesn't read as an edit.
_HASH_IGNORE = {"bundle_id", "updated_at", "setting_id", "filament_settings_id", "user_id", "from"}


def remote_export_revision(remote):
    """The server's export revision from a my-presets item, or None.

    FilamentHub raises it when its export of an unchanged preset changes, and
    a managed file written under another revision is downloaded again once. A
    server that does not report it leaves the decision to updated_at and
    MANAGED_EXPORT_FORMAT alone."""
    value = (remote or {}).get("export_revision") if isinstance(remote, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def preset_id_from_bundle(bundle_id):
    if isinstance(bundle_id, str) and bundle_id.startswith(BUNDLE_PREFIX):
        tail = bundle_id[len(BUNDLE_PREFIX):]
        return int(tail) if tail.isdigit() else None
    return None


def preset_content_hash(profile):
    reduced = {k: v for k, v in profile.items() if k not in _HASH_IGNORE}
    blob = json.dumps(reduced, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


ANNOUNCED_WARNINGS_KEY = "_announced_warnings"


def load_sync_state():
    try:
        with open(SYNC_STATE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_sync_state(state):
    try:
        write_json_atomic(SYNC_STATE_FILE, state)
    except OSError:
        pass


def _valid_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def load_profile_identity_registry():
    path = profile_identity_registry_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            registry = json.load(fh)
    except (OSError, ValueError):
        registry = {}
    if not isinstance(registry, dict):
        registry = {}
    account_id = _valid_uuid(registry.get("account_id")) or str(uuid.uuid4())
    profiles = registry.get("profiles")
    if not isinstance(profiles, dict):
        profiles = {}
    for kind in (*PROFILE_KINDS, "filament"):
        if not isinstance(profiles.get(kind), dict):
            profiles[kind] = {}
    return {
        "version": 1,
        "account_id": account_id,
        "profiles": profiles,
    }


def save_profile_identity_registry(registry):
    try:
        write_json_atomic(profile_identity_registry_path(), registry, mode=0o600)
        return True
    except OSError as exc:
        fh_log("profile identity registry write failed: %s" % exc)
        return False


# Presets imported while signed out. Sync removes from the FilamentHub group
# everything the account library does not hold, so these are added to the
# library on the first signed-in sync before that cleanup runs. The list lives
# next to the Orca user's preset folder, not next to the plugin: a plugin update
# recreates the plugin directory and must not forget them.
SIGNED_OUT_IMPORT_PENDING = "pending"
SIGNED_OUT_IMPORT_UNAVAILABLE = "unavailable"
MAX_SIGNED_OUT_IMPORTS = 2000


def signed_out_imports_path():
    return os.path.join(
        DATA_DIR, "user", resolve_user_preset_folder(), ".filamenthub",
        "signed_out_imports.json",
    )


def load_signed_out_imports():
    """``{preset_id: status}`` of presets imported while signed out."""
    try:
        with open(signed_out_imports_path(), "r", encoding="utf-8") as fh:
            stored = json.load(fh)
    except (OSError, ValueError):
        return {}
    items = stored.get("presets") if isinstance(stored, dict) else None
    if not isinstance(items, dict):
        return {}
    result = {}
    for key, status in items.items():
        if (
            isinstance(key, str) and key.isdigit() and int(key) > 0
            and status in (SIGNED_OUT_IMPORT_PENDING, SIGNED_OUT_IMPORT_UNAVAILABLE)
        ):
            result[int(key)] = status
    return result


def save_signed_out_imports(entries):
    path = signed_out_imports_path()
    if not entries:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    ensure_directory(os.path.dirname(path))
    write_json_atomic(
        path,
        {"version": 1, "presets": {str(pid): status for pid, status in sorted(entries.items())}},
        mode=0o600,
    )


def remember_signed_out_import(preset_id):
    entries = load_signed_out_imports()
    if preset_id in entries or len(entries) < MAX_SIGNED_OUT_IMPORTS:
        entries[preset_id] = SIGNED_OUT_IMPORT_PENDING
        save_signed_out_imports(entries)


def _saved_preset_sync_enabled(body):
    try:
        return bool((json.loads(body.decode("utf-8")) or {}).get("sync"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return False


def adopt_signed_out_imports(token):
    """Add presets imported while signed out to the account library.

    Returns the ids sync must still leave in place: the ones not adopted yet
    (retried on a later sync) and the ones FilamentHub no longer publishes,
    whose files are kept and never retried.
    """
    entries = load_signed_out_imports()
    pending = sorted(pid for pid, status in entries.items() if status == SIGNED_OUT_IMPORT_PENDING)
    changed = False
    for pid in pending:
        status, body = http_post_json("/saved-presets/", token, {"preset_id": pid, "sync": True})
        if status in (200, 201):
            if not _saved_preset_sync_enabled(body):
                # Already in the library with sync off: importing it into Orca
                # is the person asking for it there, so turn sync on.
                status, body = http_patch("/saved-presets/%d/sync?sync=true" % pid, token)
            if status in (200, 201):
                entries.pop(pid, None)
                changed = True
                fh_log("signed-out import %d joined the account library" % pid)
                continue
        if status in (400, 404):
            entries[pid] = SIGNED_OUT_IMPORT_UNAVAILABLE
            changed = True
            fh_log("signed-out import %d is no longer published; its file is kept" % pid)
            continue
        # 401/403 (session, pending legal acceptance), network or server
        # trouble: keep every remaining one for the next sync.
        fh_log("signed-out imports not adopted yet: HTTP %s" % status)
        break
    if changed:
        try:
            save_signed_out_imports(entries)
        except OSError as exc:
            fh_log("signed-out import list write failed: %s" % exc)
    return set(entries)


def plugin_source_instance_id():
    """Persistent identity of this Orca data directory, not a printer identity."""
    path = os.path.join(DATA_DIR, ".filamenthub", "source_identity.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            stored = json.load(fh)
        value = stored.get("source_instance_id") if isinstance(stored, dict) else None
    except (OSError, ValueError):
        value = None
    if isinstance(value, str) and 16 <= len(value) <= 100:
        return value

    # Preserve the identity generated by earlier plugin builds when upgrading.
    state = load_sync_state()
    value = state.get("_source_instance_id")
    if not isinstance(value, str) or not 16 <= len(value) <= 100:
        value = secrets.token_urlsafe(24)
    try:
        write_json_atomic(path, {"source_instance_id": value}, mode=0o600)
    except OSError:
        # The old state remains a safe compatibility fallback if a filesystem
        # policy temporarily prevents creating the durable data-dir record.
        state["_source_instance_id"] = value
        save_sync_state(state)
    return value


def recover_sync_record(pid, token, known_presets, local_entry, remote_updated):
    """The sync state file is a cache next to the plugin and dies with it (a
    dialog-driven plugin update recreates the whole directory). A local preset
    with no state record must NOT be treated as outdated — re-pulling would
    silently overwrite the user's local edits. Rebuild the record by content:
    download the remote export, normalize it exactly like a pull would, and
    compare hashes. Returns the record to adopt when contents match, False when
    the local copy differs (a real local edit — caller pushes it), or None when
    the remote couldn't be fetched (caller skips this round)."""
    version_id = (remote_updated or {}).get("selected_version_id") if isinstance(remote_updated, dict) else None
    remote_timestamp = (remote_updated or {}).get("updated_at") if isinstance(remote_updated, dict) else remote_updated
    export_path = "/presets/%d/export/orcaslicer.json" % pid
    if isinstance(version_id, int):
        export_path += "?version_id=%d" % version_id
    status, body = http_get(export_path, token=token)
    if status != 200:
        return None
    try:
        remote = validate_filament_profile(json.loads(body.decode("utf-8")))
    except (TypeError, ValueError):
        return None
    ensure_parent_exists(remote, known_presets)
    ensure_filament_colour(remote)
    remote["bundle_id"] = "%s%d" % (BUNDLE_PREFIX, pid)
    local_path = local_entry.get("path")
    if local_path:
        apply_managed_filename_identity(remote, local_path)
    if preset_content_hash(remote) != local_entry["hash"]:
        return False
    if isinstance(version_id, int) and local_path:
        try:
            write_managed_info(
                local_path[:-len(".json")],
                pid,
                token,
                version_id,
            )
        except OSError as exc:
            fh_log("sync state recovery %d FAILED to persist version: %r" % (pid, exc))
            return None
    record = {"updated_at": remote_timestamp or "",
              "hash": local_entry["hash"],
              "name": local_entry["profile"].get("name") or ""}
    if isinstance(version_id, int):
        record["version_id"] = version_id
    # The local copy matches the server's current export, so it already holds
    # what this revision writes.
    export_revision = remote_export_revision(remote_updated)
    if export_revision is not None:
        record["export_revision"] = export_revision
    return record


def scan_local_fh_presets(folder):
    # Map preset_id -> {path, profile, hash} for every managed local file. Orca
    # drops unknown JSON headers when the user saves a preset, so the persistent
    # .info sync_info marker is the fallback identity after bundle_id disappears.
    out = {}
    for artifact in scan_managed_preset_artifacts(folder):
        if not artifact.get("healthy"):
            continue
        pid = artifact["preset_id"]
        path = artifact["json_path"]
        profile = artifact["profile"]
        if pid not in out:
            out[pid] = {
                "path": path,
                "profile": profile,
                "hash": preset_content_hash(profile),
                "version_id": preset_version_id_from_info_file(
                    artifact.get("info_path") or ""
                ),
            }
    return out


# --------------------------------------------------------------------------- #
# Automatic printer (machine) and print (process) profile sync remains one-way:
# profiles are read from OrcaSlicer and handed to FilamentHub, so the site knows
# which machine a spool, a gate or a recommendation belongs to. A user may also
# explicitly restore selected profiles from the Recovery Center. That
# separate action creates only FilamentHub-managed copies and never overwrites an
# unmanaged Orca profile. Automatic sync does not pull machine/process profiles.
# Outbound profiles are sent once and again only after they change; the content
# hash lives in the shared sync state.
# --------------------------------------------------------------------------- #
PROFILE_KINDS = {
    "machine": {
        "label": "printer",
        "collection": "printers",
        "state_prefix": "machine",
        "import_path": "/orcaslicer/printer-profiles/import",
        "id_key": "printer_settings_id",
    },
    "process": {
        "label": "print",
        "collection": "prints",
        "state_prefix": "process",
        "import_path": "/orcaslicer/print-profiles/import",
        "id_key": "print_settings_id",
    },
}

SYNC_SCOPES = frozenset({"all", "filament", "machine", "process"})


def sync_scope_includes(scope, kind):
    return scope == "all" or scope == kind

# Connection fields describe one mutable physical-printer binding, not slicing
# behaviour.  Keep all of them out of PrinterProfile payloads.  Credentials and
# local certificate paths never leave the machine; safe endpoint facts travel
# only through the dedicated observation endpoint.
PRINTHOST_CONNECTION_KEYS = frozenset({
    "preset_name",
    "preset_names",
    "host_type",
    "printer_agent",
    "print_host",
    "print_host_webui",
    "printhost_port",
    "printhost_apikey",
    "printhost_user",
    "printhost_password",
    "printhost_cafile",
    "printhost_ssl_ignore_revoke",
    "printhost_authorization_type",
    "flashforge_serial_number",
    "bbl_use_printhost",
    "bbl_use_print_host_webui",
})

PROFILE_BOOKKEEPING_KEYS = frozenset({
    "type",
    "name",
    "from",
    "setting_id",
    "printer_settings_id",
    "print_settings_id",
    "filament_settings_id",
    "instantiation",
    "bundle_id",
    "fhub_id",
    "fhub_source",
    "updated_at",
    "user_id",
    "base_id",
    "version",
})


def strip_printhost_secrets(settings):
    return {k: v for k, v in settings.items() if k not in PRINTHOST_CONNECTION_KEYS}


DRAFT_PARENT_OWN_KEYS = PROFILE_BOOKKEEPING_KEYS | PRINTHOST_CONNECTION_KEYS | frozenset({
    "inherits",
    "compatible_printers",
    "compatible_printers_condition",
    "compatible_prints",
    "compatible_prints_condition",
})


def complete_filament_draft(saved, parent):
    """The saved profile with every value it inherits from its loaded parent.

    Orca writes only the differences from the parent into a user preset. The
    parent is often a vendor profile (Bambu X1, Creality K2) that other users do
    not have, so FilamentHub receives the values the author actually prints
    with. The parent's identity and printer restriction are not the author's.
    """
    if parent is None:
        return saved
    complete = {
        key: value
        for key, value in preset_config_dict(parent).items()
        if key not in DRAFT_PARENT_OWN_KEYS
    }
    complete.update(saved)
    return complete


def _profile_parent(collection, preset):
    parent_name = _preset_scalar(_preset_config_value(preset, "inherits"))
    if not parent_name:
        return "", None
    try:
        parent = collection.find_preset(parent_name)
        if parent is not None:
            return parent_name, parent
    except Exception:
        pass
    # Defensive fallback for compatible host builds/mocks that expose indexed
    # collections but not find_preset yet. Names are unique inside one Orca
    # collection, and using the exact parent is safer than flattening the child.
    try:
        for index in range(collection.size()):
            candidate = collection.preset(index)
            if str(getattr(candidate, "name", "") or "") == parent_name:
                return parent_name, candidate
    except Exception:
        pass
    return parent_name, None


def analyze_user_profile(collection, preset, kind):
    """Split a saved Orca preset into lineage, technical delta and connection.

    The host exposes resolved configs. Comparing the child with its exact loaded
    parent recreates Orca's semantic intent without reading OrcaSlicer.conf or
    freezing every current factory default into FilamentHub.
    """
    resolved = preset_config_dict(preset)
    parent_name, parent = _profile_parent(collection, preset)
    parent_resolved = not parent_name or parent is not None
    parent_settings = preset_config_dict(parent) if parent is not None else {}
    technical = {}
    if parent_resolved:
        for key, value in resolved.items():
            if key in PRINTHOST_CONNECTION_KEYS or key in PROFILE_BOOKKEEPING_KEYS:
                continue
            if parent is not None and key in parent_settings and parent_settings[key] == value:
                continue
            technical[key] = value
    if parent_name:
        technical["inherits"] = parent_name

    meaningful_keys = set(technical) - {"inherits"}
    id_key = PROFILE_KINDS[kind]["id_key"]
    setting_id = _preset_scalar(resolved.get(id_key) or getattr(preset, "name", ""))
    analysis = {
        "settings": technical,
        "inherits": parent_name,
        "parent_vendor_id": (
            str(getattr(parent, "bundle_id", "") or "") if parent is not None else ""
        ),
        "parent_resolved": parent_resolved,
        "setting_id": setting_id,
        "has_technical_changes": bool(meaningful_keys),
    }
    if kind == "process":
        analysis.update({
            "compatible_printers": _compatibility_strings(
                resolved.get("compatible_printers")
            ),
            "compatible_filaments": _compatibility_strings(
                resolved.get("compatible_filaments")
            ),
            "compatible_printers_condition": _compatibility_condition(
                resolved.get("compatible_printers_condition")
            ),
        })
    return analysis


def _local_profile_locator_from_path(preset_file, kind, name):
    preset_file = str(preset_file or "").strip()
    if preset_file:
        account_root = os.path.abspath(
            os.path.join(DATA_DIR, "user", resolve_user_preset_folder())
        )
        candidate = os.path.abspath(preset_file)
        try:
            if os.path.normcase(os.path.commonpath((account_root, candidate))) == os.path.normcase(
                account_root
            ):
                relative = os.path.relpath(candidate, account_root)
                normalized = relative.replace("\\", "/").lower()
                return "file:" + normalized
        except (OSError, ValueError):
            pass
    return "host:%s:%s" % (kind, str(name or "").strip())


def _local_profile_locator(preset, kind, name):
    """A private disk locator used only to reconcile rename versus Save As."""
    return _local_profile_locator_from_path(
        getattr(preset, "file", ""), kind, name
    )


def _local_profile_signature(kind, item):
    settings = item.get("settings") or item.get("profile") or {}
    if kind == "filament":
        settings = {
            key: value
            for key, value in settings.items()
            if key not in PROFILE_BOOKKEEPING_KEYS
        }
    payload = {"settings": settings}
    if kind == "process":
        for key in (
            "compatible_printers",
            "compatible_filaments",
            "compatible_printers_condition",
        ):
            value = item.get(key)
            if value not in (None, "", []):
                payload[key] = value
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def reconcile_local_profile_identities(kind, items, authoritative=True):
    """Assign durable UUIDs and conservatively recognize a one-to-one rename."""
    registry = load_profile_identity_registry()
    entries = registry["profiles"][kind]
    current_locators = {item.get("locator") for item in items}
    if authoritative:
        for entry in entries.values():
            if isinstance(entry, dict):
                entry["present"] = False

    used_ids = set()
    unresolved = []
    for item in items:
        locator = str(item.get("locator") or "host:%s:%s" % (kind, item.get("name", "")))
        signature = _local_profile_signature(kind, item)
        previous = entries.get(locator)
        local_id = _valid_uuid(previous.get("local_id")) if isinstance(previous, dict) else None
        if local_id and local_id not in used_ids:
            item["local_profile_id"] = local_id
            used_ids.add(local_id)
        else:
            unresolved.append((item, locator, signature))
        item["locator"] = locator
        item["identity_signature"] = signature

    if authoritative:
        missing_by_signature = {}
        for locator, entry in entries.items():
            if locator in current_locators or not isinstance(entry, dict):
                continue
            local_id = _valid_uuid(entry.get("local_id"))
            signature = entry.get("signature")
            if local_id and local_id not in used_ids and isinstance(signature, str):
                missing_by_signature.setdefault(signature, []).append((locator, local_id))

        new_by_signature = {}
        for unresolved_item in unresolved:
            new_by_signature.setdefault(unresolved_item[2], []).append(unresolved_item)
        for signature, new_items in new_by_signature.items():
            missing = missing_by_signature.get(signature) or []
            if len(new_items) == 1 and len(missing) == 1:
                item, _locator, _signature = new_items[0]
                item["local_profile_id"] = missing[0][1]
                used_ids.add(missing[0][1])

    for item, _locator, _signature in unresolved:
        if not item.get("local_profile_id"):
            item["local_profile_id"] = str(uuid.uuid4())

    for item in items:
        entries[item["locator"]] = {
            "local_id": item["local_profile_id"],
            "signature": item["identity_signature"],
            "name": item.get("name") or "",
            "present": True,
        }
    saved = save_profile_identity_registry(registry)
    return registry["account_id"], items, saved


def local_profile_external_id(account_id, local_profile_id):
    return "orca-local-v1:%s:%s" % (account_id, local_profile_id)


def scan_user_profiles_checked(kind, *, log_errors=True):
    """Saved user profiles only; system presets travel as observations.

    Importing a selected stock profile would turn the global read-only
    definition into a user-owned FilamentHub copy and later export it back.
    Selection is evidence/reference, not ownership.
    """
    out = []
    complete = True
    try:
        spec = PROFILE_KINDS[kind]
        bundle = orca.host.preset_bundle()
        collection = getattr(bundle, spec["collection"])
        seen_names = set()
        for i in range(collection.size()):
            preset = collection.preset(i)
            name = str(getattr(preset, "name", "") or "")
            if name in seen_names:
                complete = False
                continue
            try:
                is_user = bool(preset.is_user())
            except Exception:
                is_user = False
            if not is_user:
                continue
            if "[fh]" in name or "@fh" in name:
                continue
            if str(getattr(preset, "bundle_id", "") or "").startswith(BUNDLE_ID):
                continue
            analysis = analyze_user_profile(collection, preset, kind)
            if not analysis["parent_resolved"]:
                # The host gives us a flattened child config. Without its exact
                # declared parent there is no honest way to recover the user's
                # delta, so keep it as observation evidence and retry after the
                # parent bundle becomes available instead of uploading a clone.
                seen_names.add(name)
                complete = False
                continue
            # A child created only to hold an IP/credentials is not a new
            # technical configuration. It is still sent as an observation by
            # observe_printer_presets(), where it can bind a physical printer to
            # the canonical parent without polluting the profile list.
            if not analysis["has_technical_changes"]:
                seen_names.add(name)
                continue
            out.append({
                "name": name,
                "locator": _local_profile_locator(preset, kind, name),
                "settings": analysis["settings"],
                "setting_id": analysis["setting_id"],
                "inherits": analysis["inherits"],
                "compatible_printers": analysis.get("compatible_printers"),
                "compatible_filaments": analysis.get("compatible_filaments"),
                "compatible_printers_condition": analysis.get(
                    "compatible_printers_condition"
                ),
            })
            seen_names.add(name)
    except Exception as exc:
        if log_errors:
            fh_log("%s profile scan failed: %s" % (kind, exc))
        return out, False
    return out, complete


def scan_user_profiles(kind):
    """Compatibility wrapper for callers that do not need completeness."""
    return scan_user_profiles_checked(kind)[0]


def push_user_profiles(kind, token, items, state, authoritative=True):
    """Send the profiles whose content changed since the last sync. Returns
    (sent, failed); unchanged profiles are silently left alone."""
    spec = PROFILE_KINDS[kind]
    account_id, items, registry_saved = reconcile_local_profile_identities(
        kind, items, authoritative=authoritative
    )
    if not registry_saved:
        return 0, max(1, len(items))

    source_instance_id = plugin_source_instance_id()
    snapshot_id = None
    server_bound_ids = None
    protocol_key = "_profile_snapshot_v1:%s:%s" % (account_id, kind)
    if authoritative:
        start_status, start_body = http_post_json(
            "/orcaslicer/profile-snapshots/start",
            token,
            {
                "kind": kind,
                "source_instance_id": source_instance_id,
                "account_id": account_id,
            },
        )
        if start_status == 200:
            try:
                start_result = json.loads(start_body.decode("utf-8")) or {}
                snapshot_id = _valid_uuid(start_result.get("snapshot_id"))
                raw_bound_ids = start_result.get("bound_local_profile_ids")
                if raw_bound_ids is not None:
                    if not isinstance(raw_bound_ids, list):
                        raise ValueError("bound_local_profile_ids must be a list")
                    server_bound_ids = {
                        _valid_uuid(value) for value in raw_bound_ids
                    }
                    if None in server_bound_ids:
                        raise ValueError("bound_local_profile_ids contains an invalid id")
            except (AttributeError, UnicodeDecodeError, ValueError):
                snapshot_id = None
                server_bound_ids = None
            if snapshot_id is None:
                fh_log("%s snapshot start returned an invalid id" % kind)
                return 0, max(1, len(items))
        elif start_status not in (404, 405):
            fh_log("%s snapshot start HTTP %s" % (kind, start_status))
            return 0, max(1, len(items))

    force_full_snapshot = snapshot_id is not None and not state.get(protocol_key)
    changed = []
    for item in items:
        settings = item["settings"]
        if kind == "machine":
            settings = strip_printhost_secrets(settings)
        local_profile_id = item["local_profile_id"]
        key = "%s:%s" % (spec["state_prefix"], local_profile_id)
        digest_payload = dict(settings)
        digest_payload["__name"] = item["name"]
        if kind == "process":
            for compatibility_key in (
                "compatible_printers",
                "compatible_filaments",
                "compatible_printers_condition",
            ):
                if item.get(compatibility_key) not in (None, "", []):
                    digest_payload["__effective_%s" % compatibility_key] = item[
                        compatibility_key
                    ]
        digest = preset_content_hash(digest_payload)
        binding_missing = (
            server_bound_ids is not None
            and local_profile_id not in server_bound_ids
        )
        if not force_full_snapshot and not binding_missing and state.get(key) == digest:
            continue
        # setting_id is how FilamentHub ties a network observation of this printer
        # back to its profile, so it must travel with the profile, not only as the
        # external id.
        setting_id = _preset_scalar(
            item.get("setting_id") or settings.get(spec["id_key"]) or item["name"]
        )[:100]
        payload = {
            "name": item["name"][:200],
            "external_id": local_profile_external_id(account_id, local_profile_id),
            "local_profile_id": local_profile_id,
            "setting_id": setting_id,
            "orcaslicer_settings": settings,
            "source": "orcaslicer",
        }
        if kind == "process":
            for compatibility_key in (
                "compatible_printers",
                "compatible_filaments",
                "compatible_printers_condition",
            ):
                value = item.get(compatibility_key)
                if compatibility_key == "compatible_printers_condition":
                    value = _compatibility_condition(value)
                else:
                    value = _compatibility_strings(value)
                if value not in (None, "", []):
                    payload[compatibility_key] = value
        changed.append((key, digest, payload))
    sent = failed = 0

    def send_batch(batch):
        nonlocal sent, failed
        request_payload = {"profiles": [entry[2] for entry in batch]}
        if snapshot_id is not None:
            request_payload.update({
                "source_instance_id": source_instance_id,
                "account_id": account_id,
                "snapshot_id": snapshot_id,
            })
        status, body = http_post_json(spec["import_path"], token, request_payload)
        if status == 200:
            try:
                response = json.loads(body.decode("utf-8")) or {}
            except (AttributeError, UnicodeDecodeError, ValueError):
                response = {}
            results = response.get("results")
            if isinstance(results, list):
                for index, (key, digest, _payload) in enumerate(batch):
                    item_result = results[index] if index < len(results) else None
                    if (
                        isinstance(item_result, dict)
                        and item_result.get("status") in {"created", "updated", "skipped"}
                    ):
                        state[key] = digest
                        sent += 1
                    else:
                        failed += 1
            else:
                if snapshot_id is not None:
                    # The snapshot API and per-item results ship together. An
                    # incomplete 200 must not finalize absence based on a batch
                    # whose individual writes were never acknowledged.
                    failed += len(batch)
                else:
                    # Compatibility with older API builds that acknowledged a
                    # whole successful batch without returning item results.
                    for key, digest, _payload in batch:
                        state[key] = digest
                    sent += len(batch)
            return
        if status == 422 and len(batch) > 1:
            midpoint = len(batch) // 2
            send_batch(batch[:midpoint])
            send_batch(batch[midpoint:])
            return
        error_shape = _http_error_shape(body)
        suffix = " (%s)" % error_shape if error_shape else ""
        fh_log(
            "%s push HTTP %s for %d profile(s)%s"
            % (kind, status, len(batch), suffix)
        )
        failed += len(batch)

    for batch_start in range(0, len(changed), 25):
        send_batch(changed[batch_start:batch_start + 25])

    if snapshot_id is not None and failed == 0:
        finalize_status, finalize_body = http_post_json(
            "/orcaslicer/profile-snapshots/finalize",
            token,
            {
                "kind": kind,
                "source_instance_id": source_instance_id,
                "account_id": account_id,
                "snapshot_id": snapshot_id,
                "present_local_profile_ids": [
                    item["local_profile_id"] for item in items
                ],
            },
        )
        finalize_result = {}
        if finalize_status == 200:
            try:
                finalize_result = json.loads(finalize_body.decode("utf-8")) or {}
            except (AttributeError, UnicodeDecodeError, ValueError):
                finalize_result = {}
        if finalize_result.get("status") in {"finalized", "already_finalized"}:
            state[protocol_key] = 1
        else:
            fh_log("%s snapshot finalize failed: HTTP %s" % (kind, finalize_status))
            failed += 1
    return sent, failed


RECOVERY_MACHINE_STRUCTURAL_KEYS = frozenset({
    # Orca writes these to a user machine file to keep the file structurally
    # valid even when they equal the system parent. They are not evidence of a
    # customized slicing configuration on their own.
    "printer_extruder_id",
    "printer_extruder_variant",
})


def recovery_profile_sync_item(candidate):
    """Convert one raw recovery file into the normal delta import contract."""
    kind = candidate["kind"]
    profile = dict(candidate["profile"])
    settings = {}
    for key, value in profile.items():
        if key in PRINTHOST_CONNECTION_KEYS or key in PROFILE_BOOKKEEPING_KEYS:
            continue
        settings[key] = value
    inherits = _parent_name(profile)
    if inherits:
        settings["inherits"] = inherits

    meaningful = set(settings) - {"inherits"}
    if kind == "machine":
        meaningful -= RECOVERY_MACHINE_STRUCTURAL_KEYS
        if not meaningful:
            return None

    item = {
        "name": candidate["name"],
        "locator": _local_profile_locator_from_path(
            candidate.get("path"), kind, candidate["name"]
        ),
        "settings": settings,
        "setting_id": _preset_scalar(
            profile.get(PROFILE_KINDS[kind]["id_key"]) or candidate["name"]
        ),
        "inherits": inherits,
    }
    if kind == "process":
        for key in (
            "compatible_printers",
            "compatible_filaments",
            "compatible_printers_condition",
        ):
            if profile.get(key) not in (None, "", []):
                item[key] = profile[key]
    return item


def recovery_connection_observation(candidate):
    """Return safe physical-printer evidence from a connection-only backup."""
    profile = candidate["profile"]
    host = _preset_scalar(profile.get("print_host"))
    if not host:
        return None
    return {
        "preset_name": candidate["name"][:200],
        "printer_settings_id": _preset_scalar(
            profile.get("printer_settings_id") or candidate["name"]
        )[:200],
        "inherits": _parent_name(profile)[:200],
        "printer_model": _preset_scalar(profile.get("printer_model"))[:200],
        "nozzle_diameter": _preset_scalar(
            profile.get("nozzle_diameter") or profile.get("printer_variant")
        )[:20],
        "vendor_id": "",
        "profile_fingerprint": None,
        "print_host": host[:500],
        "host_type": _preset_scalar(profile.get("host_type"))[:50],
        "is_system": False,
        "has_technical_changes": False,
        "is_current": False,
    }


# --------------------------------------------------------------------------- #
# Direct plugin page bootstrap
# --------------------------------------------------------------------------- #
DIRECT_PAGE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
html,body{height:100%;margin:0}body{display:grid;place-items:center;background:#171724;
color:#e8e8ef;font:14px system-ui,-apple-system,"Segoe UI",sans-serif}
.card{width:min(520px,calc(100% - 32px));box-sizing:border-box;padding:24px;
border:1px solid #3c3c4c;border-radius:16px;background:#20202e;text-align:center}
.spinner{width:28px;height:28px;margin:0 auto 16px;border:3px solid #3c3c4c;
border-top-color:#8b7cf8;border-radius:50%;animation:spin .9s linear infinite}
h1{margin:0 0 10px;font-size:19px}p{margin:0;color:#b8b8c5;line-height:1.5}
button{display:none;margin:18px auto 0;padding:8px 15px;border:1px solid #8b7cf8;
border-radius:8px;background:#8b7cf8;color:white;font:inherit;cursor:pointer}
button:disabled{opacity:.6;cursor:default}@keyframes spin{to{transform:rotate(360deg)}}
@media(prefers-reduced-motion:reduce){.spinner{animation:none}}
</style></head><body><main class="card" role="status" aria-live="polite">
<div class="spinner" id="spinner"></div><h1 id="title"></h1><p id="message"></p>
<button id="retry" type="button"></button></main><script>
'use strict';
var target=__TARGET__,copy=__COPY__,title=document.getElementById('title'),
message=document.getElementById('message'),spinner=document.getElementById('spinner'),
retry=document.getElementById('retry'),attempt=0;
function showConnecting(){title.textContent=copy.connectTitle;message.textContent=copy.connectMessage;
spinner.style.display='block';retry.style.display='none';retry.disabled=true}
function showUnavailable(){title.textContent=copy.unavailableTitle;message.textContent=copy.unavailableMessage;
spinner.style.display='none';retry.style.display='block';retry.disabled=false}
function connect(){var current=++attempt,controller=new AbortController();showConnecting();
var timeout=setTimeout(function(){controller.abort()},10000);
fetch(target,{method:'GET',mode:'no-cors',cache:'no-store',credentials:'omit',signal:controller.signal})
.then(function(){if(current===attempt)location.replace(target)})
.catch(function(){if(current===attempt)showUnavailable()})
.finally(function(){clearTimeout(timeout)})}
retry.textContent=copy.retry;retry.addEventListener('click',connect);connect();
</script></body></html>"""


def direct_embed_url(bridge_session, language=None):
    """Bind the official injected bridge to this one plugin-page navigation."""
    url = localized_embed_url(language)
    fragment_params = {
        "fh_bridge": bridge_session,
        "fh_appearance": plugin_setting("appearance"),
    }
    fragment = urllib.parse.urlencode(fragment_params)
    return urllib.parse.urlunsplit((*urllib.parse.urlsplit(url)[:4], fragment))


def render_direct_page(bridge_session):
    """Probe the service before navigating the host page to the HTTPS embed UI."""
    language = refresh_ui_language()
    copy = {
        key: resolved_ui_catalog(language).get(key, key)
        for key in (
            "connectTitle",
            "connectMessage",
            "unavailableTitle",
            "unavailableMessage",
            "retry",
        )
    }
    return DIRECT_PAGE.replace(
        "__TARGET__",
        json.dumps(direct_embed_url(bridge_session, language)).replace("</", "<\\/"),
    ).replace(
        "__COPY__", json.dumps(copy, ensure_ascii=False).replace("</", "<\\/")
    )


SETTINGS_PAGE = r"""<style>
*{box-sizing:border-box}
body{margin:0;padding:14px 16px;background:var(--orca-bg);color:var(--orca-fg);font:13px var(--orca-font,system-ui,sans-serif)}
fieldset{margin:0 0 14px;padding:0;border:0}
legend{margin-bottom:6px;font-weight:600}
.row{display:flex;gap:8px;align-items:flex-start;margin:0 0 12px;cursor:pointer}
.row input{margin:2px 0 0;accent-color:var(--orca-accent)}
.servers{display:flex;gap:16px}
.servers .row{margin:0}
.hint{display:block;margin-top:2px;color:var(--orca-muted);font-size:12px;line-height:1.4}
.note{margin:6px 0 0;color:var(--orca-muted);font-size:12px;line-height:1.4}
.restart{color:var(--orca-accent)}
</style>
<fieldset><legend id="server-label"></legend>
<div class="servers">
<label class="row"><input type="radio" name="server" value="ru"><span>filamenthub.ru</span></label>
<label class="row"><input type="radio" name="server" value="club"><span>filamenthub.club</span></label>
</div>
<p class="note" id="server-note"></p>
<p class="note restart" id="server-restart" hidden></p>
</fieldset>
<fieldset><legend data-copy="settingsAppearance"></legend>
<div class="servers">
<label class="row"><input type="radio" name="appearance" value="filamenthub"><span data-copy="settingsAppearanceFilamentHub"></span></label>
<label class="row"><input type="radio" name="appearance" value="orca"><span data-copy="settingsAppearanceOrca"></span></label>
</div><p class="note" data-copy="settingsAppearanceHint"></p></fieldset>
<label class="row"><input type="checkbox" data-key="auto_sync"><span><span data-copy="settingsAutoSync"></span><span class="hint" data-copy="settingsAutoSyncHint"></span></span></label>
<label class="row"><input type="checkbox" data-key="sync_success_notice"><span><span data-copy="settingsSuccessNotice"></span><span class="hint" data-copy="settingsSuccessNoticeHint"></span></span></label>
<label class="row"><input type="checkbox" data-key="developer_mode"><span><span data-copy="settingsDeveloperMode"></span><span class="hint" data-copy="settingsDeveloperModeHint"></span></span></label>
<p class="note" data-copy="settingsAccountHint"></p>
<p class="note" data-copy="settingsPermissionsHint"></p>
<script>
(function () {
  var copy = __COPY__;
  var defaults = __DEFAULTS__;
  var activeServer = __ACTIVE_SERVER__;
  var settings = Object.assign({}, defaults);
  document.getElementById("server-label").textContent = copy.settingsServer;
  document.getElementById("server-note").textContent = copy.settingsServerNote;
  document.getElementById("server-restart").textContent = copy.settingsServerRestart;
  document.querySelectorAll("[data-copy]").forEach(function (node) {
    node.textContent = copy[node.getAttribute("data-copy")];
  });
  function render(config) {
    settings = Object.assign({}, defaults);
    Object.keys(defaults).forEach(function (key) {
      if (config && typeof config[key] === typeof defaults[key]) settings[key] = config[key];
    });
    if (settings.server !== "ru" && settings.server !== "club") settings.server = defaults.server;
    if (settings.appearance !== "filamenthub" && settings.appearance !== "orca") settings.appearance = defaults.appearance;
    var readOnly = !!(window.orca.getContext() || {}).readOnly;
    document.querySelectorAll("input[name=server]").forEach(function (input) {
      input.checked = input.value === settings.server;
      input.disabled = readOnly;
    });
    document.querySelectorAll("input[name=appearance]").forEach(function (input) {
      input.checked = input.value === settings.appearance;
      input.disabled = readOnly;
    });
    document.querySelectorAll("input[data-key]").forEach(function (input) {
      input.checked = settings[input.getAttribute("data-key")] === true;
      input.disabled = readOnly;
    });
    document.getElementById("server-restart").hidden = !activeServer || settings.server === activeServer;
  }
  function save() {
    window.orca.saveConfig(settings);
    render(settings);
  }
  document.querySelectorAll("input[name=server]").forEach(function (input) {
    input.addEventListener("change", function () { settings.server = input.value; save(); });
  });
  document.querySelectorAll("input[name=appearance]").forEach(function (input) {
    input.addEventListener("change", function () { settings.appearance = input.value; save(); });
  });
  document.querySelectorAll("input[data-key]").forEach(function (input) {
    input.addEventListener("change", function () { settings[input.getAttribute("data-key")] = input.checked; save(); });
  });
  window.orca.onConfig(render);
})();
</script>"""

SETTINGS_COPY_KEYS = (
    "settingsServer",
    "settingsServerNote",
    "settingsServerRestart",
    "settingsAppearance",
    "settingsAppearanceFilamentHub",
    "settingsAppearanceOrca",
    "settingsAppearanceHint",
    "settingsAutoSync",
    "settingsAutoSyncHint",
    "settingsSuccessNotice",
    "settingsSuccessNoticeHint",
    "settingsDeveloperMode",
    "settingsDeveloperModeHint",
    "settingsAccountHint",
    "settingsPermissionsHint",
)


def render_settings_page():
    language = refresh_ui_language()
    catalog = resolved_ui_catalog(language)
    active_server = next(
        (key for key, url in PROD_SITE_URLS.items() if url == SITE_URL), None
    )

    def inline(value):
        return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")

    return (
        SETTINGS_PAGE.replace("__COPY__", inline({key: catalog.get(key, key) for key in SETTINGS_COPY_KEYS}))
        .replace("__DEFAULTS__", inline(PLUGIN_SETTINGS_DEFAULTS))
        .replace("__ACTIVE_SERVER__", inline(active_server))
    )


LOCAL_DIALOG_PAGE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
:root{color-scheme:dark}*{box-sizing:border-box}html,body{margin:0;min-height:100%}
body{background:#171724;color:#e8e8ef;font:14px system-ui,-apple-system,"Segoe UI",sans-serif;padding:22px}
main{max-width:620px;margin:0 auto}h1{font-size:19px;margin:0 0 8px}p{color:#b8b8c5;line-height:1.5;margin:0 0 16px}
label{display:block;margin-top:13px;color:#c9c9d4}input,select{display:block;width:100%;margin-top:6px;padding:9px 10px;
border:1px solid #49495c;border-radius:7px;background:#232334;color:#f5f5f8;font:inherit}
details{margin-top:13px}summary{cursor:pointer;color:#c9c9d4}.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:20px;justify-content:flex-end}
.permission{display:flex;align-items:flex-start;gap:8px}.permission input{width:auto;margin:3px 0 0;padding:0}.permission span{flex:1}
#material-options{display:none}#material-write-hint{font-size:12px;margin:7px 0 0}#monitor-hint:empty{display:none}
button{padding:8px 14px;border:1px solid #55556a;border-radius:7px;background:transparent;color:#ededf4;font:inherit;cursor:pointer}
button.primary{border-color:#8b5cf6;background:#7c3aed;color:#fff}button.danger{margin-right:auto;color:#fca5a5}
button:disabled{opacity:.5;cursor:wait}#status{min-height:21px;margin-top:14px;color:#c4b5fd}#candidate-wrap{display:none}
:focus-visible{outline:2px solid #c084fc;outline-offset:2px}
</style></head><body><main><h1 id="title"></h1><p id="hint"></p><p id="monitor-hint"></p>
<form id="form"><div id="candidate-wrap"><label id="candidate-label"><span id="candidate-title"></span><select id="candidate"></select></label></div>
<label id="host-label"><input id="host" required autocomplete="off" maxlength="500"></label>
<label id="secret-label"><input id="secret" type="password" autocomplete="off" maxlength="1024"></label>
<details id="serial-wrap"><summary id="serial-summary"></summary><label><input id="serial" autocomplete="off" maxlength="200"></label></details>
<div id="material-options"><label class="permission"><input id="material-write" type="checkbox" aria-describedby="material-write-hint"><span id="material-write-label"></span></label>
<p id="material-write-hint"></p></div>
<div id="status" role="status" aria-live="polite"></div><div class="actions">
<button id="remove" class="danger" type="button"></button><button id="search" type="button"></button>
<button id="cancel" type="button"></button><button id="save" class="primary" type="submit"></button>
</div></form></main><script>
'use strict';
var action=__ACTION__,copy=__COPY__,session=__SESSION__,kind=action.type==='configure-bambu'?'bambu':'moonraker',
activeSearchRequest='',searchTimer=0,activeConnectRequest='',connectTimer=0,needsRepair=false,autoSearched=false,searchAsked=false,
requestSequence=0,formEdited=false,materialWriteEdited=false,materialWritePolicy=null,materialWriteTarget='';
var form=document.getElementById('form'),host=document.getElementById('host'),secret=document.getElementById('secret'),
serial=document.getElementById('serial'),candidate=document.getElementById('candidate'),statusLine=document.getElementById('status'),
save=document.getElementById('save'),search=document.getElementById('search'),remove=document.getElementById('remove'),
materialWrite=document.getElementById('material-write');
function send(message){try{orca.postMessage(Object.assign({source:'filamenthub-plugin',localDialogSession:session},message));return true}
 catch(error){setBusy(false);statusLine.textContent=copy.bambuMessageFailed||'Could not send the request to OrcaSlicer. Try again.';return false}}
function finish(outcome){send({type:'local-dialog-close',outcome:outcome,provider:kind});}
function setBusy(value){save.disabled=value;search.disabled=value;remove.disabled=value;materialWrite.disabled=value&&!!activeConnectRequest;}
document.getElementById('cancel').textContent=copy.cancel||'Cancel';
document.getElementById('cancel').onclick=function(){finish('cancelled')};
if(kind==='bambu'){
 document.getElementById('title').textContent=(copy.bambuTitle||'Bambu LAN')+(action.printerName?' · '+action.printerName:'');
 document.getElementById('hint').textContent=copy.bambuHint||'';
 document.getElementById('monitor-hint').textContent=copy.bambuMonitorHint||'Monitoring only reads printer data. Keep the existing cloud connection; available data depends on the printer and firmware.';
 document.getElementById('material-options').style.display='block';
 document.getElementById('material-write-label').textContent=copy.bambuMaterialWrite||'Allow changing AMS slot materials';
 document.getElementById('material-write-hint').textContent=copy.bambuMaterialWriteHint||'Allows changes to AMS slot materials only. Enabling LAN Only with Developer Mode disconnects Bambu Handy. Leave this option off for monitoring.';
 materialWrite.checked=false;materialWrite.onchange=function(){materialWriteEdited=true;materialWriteTarget=writeTarget()};
 document.getElementById('host-label').prepend(document.createTextNode(copy.bambuAddress||'Printer address'));
 document.getElementById('secret-label').prepend(document.createTextNode(copy.bambuCode||'LAN access code'));
 document.getElementById('serial-summary').textContent=copy.bambuSerial||'Serial number';
 host.placeholder=copy.bambuAddressPlaceholder||'';serial.placeholder=copy.bambuSerialHint||'';secret.required=true;
 form.noValidate=true;
 host.oninput=secret.oninput=serial.oninput=function(){formEdited=true;this.removeAttribute('aria-invalid');updateMaterialDisplay()};
 save.textContent=copy.bambuSave||'Connect';search.textContent=copy.bambuSearch||'Search local network';
 remove.textContent=copy.bambuRemove||'Remove local connection';remove.style.display='none';
 function requestIdFor(operation){requestSequence+=1;return 'bambu-'+operation+'-'+session+'-'+requestSequence}
 function sameBinding(data){return data.physicalPrinterId===action.physicalPrinterId&&data.materialSystemId===action.materialSystemId}
 function serialKey(value){return String(value||'').trim().toUpperCase()}
 function writeTarget(){return serialKey(serial.value)||host.value.trim().toLowerCase()}
 function updateMaterialDisplay(){if(materialWriteEdited){
  var target=writeTarget();
  if(!materialWriteTarget||materialWriteTarget===target){materialWriteTarget=target;return}
  materialWriteEdited=false;materialWriteTarget=''}
  materialWrite.checked=!!(materialWritePolicy&&serialKey(serial.value)===materialWritePolicy.serial&&materialWritePolicy.enabled)}
 function prepare(refresh){var requestId=requestIdFor('search');activeSearchRequest=requestId;clearTimeout(searchTimer);setBusy(true);
  statusLine.textContent=copy.bambuSearching||'Searching…';
  searchTimer=setTimeout(function(){if(activeSearchRequest!==requestId)return;activeSearchRequest='';setBusy(!!activeConnectRequest);
   statusLine.textContent=copy.bambuSearchIncomplete||'The network search could not finish.'},30000);
  if(!send({type:'prepare-bambu-local',requestId:requestId,refresh:refresh===true,
   physicalPrinterId:action.physicalPrinterId,materialSystemId:action.materialSystemId,
   connectionRef:action.connectionRef||'',pairingCode:action.pairingCode||''})){clearTimeout(searchTimer);activeSearchRequest=''}}
 search.onclick=function(){searchAsked=true;prepare(true)};
 remove.onclick=function(){if(send({type:'remove-bambu-local',physicalPrinterId:action.physicalPrinterId}))finish('removed')};
 function invalid(field,text){field.setAttribute('aria-invalid','true');statusLine.textContent=text;field.focus()}
 form.onsubmit=function(event){event.preventDefault();if(activeConnectRequest)return;
  if(!host.value.trim()){invalid(host,copy.bambuAddressRequired||'Enter the printer address.');return}
  if(!secret.value.trim()&&!needsRepair){invalid(secret,copy.bambuCodeRequired||'Enter the LAN access code.');return}
  var requestId=requestIdFor('setup');activeConnectRequest=requestId;activeSearchRequest='';clearTimeout(searchTimer);
  clearTimeout(connectTimer);setBusy(true);statusLine.textContent=copy.bambuConnecting||'Connecting…';
  connectTimer=setTimeout(function(){if(activeConnectRequest!==requestId)return;activeConnectRequest='';setBusy(false);
   statusLine.textContent=copy.bambuSetupTimeout||'No response was received. Your settings were not changed.';secret.focus()},120000);
  if(send({type:'configure-bambu-local',requestId:requestId,physicalPrinterId:action.physicalPrinterId,
   materialSystemId:action.materialSystemId,host:host.value.trim(),accessCode:secret.value.trim(),
   serial:serial.value.trim(),pairingCode:action.pairingCode||'',materialWriteEnabled:materialWriteEdited?materialWrite.checked===true:null})){secret.value=''}
  else{clearTimeout(connectTimer);activeConnectRequest=''}};
 function candidates(data){if(!activeSearchRequest||data.requestId!==activeSearchRequest||!sameBinding(data))return;
  clearTimeout(searchTimer);activeSearchRequest='';setBusy(!!activeConnectRequest);
  if(typeof data.materialWriteEnabled==='boolean'){
   var savedSerial=serialKey(data.materialWriteSerial);
   materialWritePolicy=savedSerial?{serial:savedSerial,enabled:data.materialWriteEnabled}:null}
  var items=Array.isArray(data.candidates)?data.candidates:[];candidate.textContent='';
  document.getElementById('candidate-wrap').style.display=items.length?'block':'none';
  if(items.length){document.getElementById('candidate-wrap').style.display='block';
   document.getElementById('candidate-title').textContent=copy.bambuChoosePrinter||'Printer';
   var placeholder=document.createElement('option');placeholder.value='';placeholder.textContent=copy.bambuChoosePrinter||'Choose a printer';candidate.appendChild(placeholder);
   var selectedIndex=-1;
   items.forEach(function(item,index){var option=document.createElement('option');option.value=String(index);
    option.textContent=String(item.label||item.host||'')+' · '+String(item.host||'');candidate.appendChild(option);
    if(item.host===host.value)selectedIndex=index});
   candidate.value=formEdited?(selectedIndex<0?'':String(selectedIndex)):'0';
   function choose(){if(candidate.value==='')return;var item=items[Number(candidate.value)]||{};host.value=item.host||'';serial.value=item.serial||'';secret.value='';
    updateMaterialDisplay();
    needsRepair=item.repair===true;secret.required=!needsRepair;host.readOnly=needsRepair;serial.readOnly=needsRepair;
    save.textContent=needsRepair?copy.bambuRepair:copy.bambuSave;
    statusLine.textContent=needsRepair?copy.bambuRepairRequired:copy.bambuFound;}
   candidate.onchange=function(){if(candidate.value==='')return;formEdited=true;choose()};
   if(!formEdited||(action.host&&selectedIndex>=0&&!serial.value&&!secret.value))choose();statusLine.textContent=copy.bambuFound||'';
  }else{
   // A search nobody asked for has nothing to say once the address is there.
   var told=data.discoveryAttempted&&(searchAsked||!host.value.trim());
   statusLine.textContent=told?(data.discoveryComplete===false?(copy.bambuSearchIncomplete||''):(copy.bambuNotFound||'')):'';
   if(told)document.getElementById('serial-wrap').open=true}
  if(!items.length&&!formEdited){needsRepair=false;secret.required=true;host.readOnly=false;serial.readOnly=false;}
  updateMaterialDisplay();
  if(needsRepair&&!secret.value)statusLine.textContent=copy.bambuRepairRequired||'Repairing the saved local connection…';
  var unusable=data.localConfigStatus==='corrupt'||data.localConfigStatus==='unreadable';
  if(unusable){setBusy(true);statusLine.textContent=copy.bambuLocalConfigCorrupt;}
  remove.style.display=data.hasSavedConnection?'':'none';search.textContent=data.discoveryAttempted?(copy.bambuSearchAgain||copy.bambuSearch):copy.bambuSearch;
  if(!unusable&&!items.length&&!data.discoveryAttempted&&!data.hasSavedConnection&&!autoSearched){autoSearched=true;prepare(true)}}
 orca.onMessage(function(data){if(!data||data.source!=='filamenthub-host')return;
  if(data.type==='bambu-setup-candidates')candidates(data);
  if(data.type==='bambu-setup-result'){
   if(!activeConnectRequest||data.requestId!==activeConnectRequest||!sameBinding(data))return;
   clearTimeout(connectTimer);activeConnectRequest='';
   if(data.ok){finish('saved')}else{setBusy(false);statusLine.textContent=copy[data.code]||copy.bambuInvalid||'Connection failed';
    if(data.code==='bambuNoReportSerial'||data.code==='bambuSerialRequired'){document.getElementById('serial-wrap').open=true;serial.focus()}else{secret.focus()}}}});
 if(action.host){host.value=action.host;formEdited=true}
 prepare(false);(action.host?secret:host).focus();
}else{
 var labels=action.copy||{};document.getElementById('title').textContent=labels.title||'Moonraker';
 document.getElementById('hint').textContent=labels.hint||'';
 document.getElementById('host-label').prepend(document.createTextNode(labels.address||copy.moonrakerAddress));
 document.getElementById('secret-label').prepend(document.createTextNode(labels.apiKey||copy.moonrakerApiKey));
 host.value=action.host||'';host.readOnly=!!action.connectionRef;secret.required=false;
 document.getElementById('serial-wrap').style.display='none';search.style.display='none';remove.style.display='none';
 save.textContent=labels.submit||copy.bambuSave;
 form.onsubmit=function(event){event.preventDefault();if(!host.value.trim())return;setBusy(true);
  send({type:'printer-setup-local',operation:'probe',requestId:action.requestId,host:host.value.trim(),
   apiKey:secret.value,connectionRef:action.connectionRef||'',copy:labels});secret.value='';finish('saved')};
 (action.host?secret:host).focus();
}
</script></body></html>"""


def render_local_dialog(action, local_dialog_session):
    """Render a credential form owned by the plugin process, never by the site."""
    language = refresh_ui_language()
    copy = resolved_ui_catalog(language)
    return (
        LOCAL_DIALOG_PAGE.replace(
            "__ACTION__", json.dumps(action, ensure_ascii=False).replace("</", "<\\/")
        )
        .replace(
            "__COPY__", json.dumps(copy, ensure_ascii=False).replace("</", "<\\/")
        )
        .replace(
            "__SESSION__", json.dumps(local_dialog_session).replace("</", "<\\/")
        )
    )


# --------------------------------------------------------------------------- #
# Bambu Lab in LAN mode: reading the material feed
# --------------------------------------------------------------------------- #
# A Bambu printer answers a "pushall" with its whole state; the feed sits in
# print.ams. Field names and the flat tray numbering below are what BambuStudio's
# own parser reads, so whatever firmware feeds Bambu Studio feeds us too.
#
# Slot numbers stay the printer's own, never renumbered: 0..15 for AMS trays,
# 255 and 254 for the external spool holders of the main and deputy extruder.
# Only what the printer actually stated is reported — an unmeasurable spool
# yields None, never a zero that would read as "empty".

# What a Bambu report means - AMS units, trays, presence bits and slot
# numbering - is a pure protocol matter and lives in its own adapter module.
# fh-bundle: filamenthub_bambu
from filamenthub_bambu import (
    BAMBU_AMS_TYPE_MIXED,
    BAMBU_AMS_TYPE_N3S,
    BAMBU_EXTERNAL_TRAY_DEPUTY,
    BAMBU_EXTERNAL_TRAY_MAIN,
    BAMBU_WIDE_UNIT_BASE,
    _bambu_bits,
    _bambu_capabilities,
    _bambu_color,
    _bambu_int,
    _bambu_slot_locator,
    bambu_slot_index,
    parse_bambu_feed,
)
# fh-bundle-end

# Which certificates Bambu Lab issues to its printers, and what the plugin
# reads from one a printer presents.
# fh-bundle: filamenthub_bambu_trust
from filamenthub_bambu_trust import (
    BAMBU_CA_CERTIFICATES,
    bambu_certificate_fingerprint,
    bambu_certificate_serial,
)
# fh-bundle-end


_BAMBU_STATES = {
    "RUNNING": "printing",
    "PAUSE": "paused",
    "PAUSED": "paused",
    "IDLE": "idle",
    "FINISH": "finished",
    "FAILED": "failed",
    "PREPARE": "preparing",
    "SLICING": "preparing",
}
BAMBU_MQTT_PORT = 8883
BAMBU_FTPS_PORT = 990
BAMBU_POLL_SECONDS = 30.0
BAMBU_MQTT_TIMEOUT = 12.0
BAMBU_REPORT_STALE_SECONDS = 60.0
BAMBU_SNAPSHOT_MIN_SECONDS = 60.0
BAMBU_HEARTBEAT_SECONDS = 120.0
BAMBU_STARTUP_JITTER_SECONDS = 120.0
BAMBU_RETRY_INITIAL_SECONDS = 5.0
BAMBU_RETRY_MAX_SECONDS = 300.0
BAMBU_INTERVAL_JITTER_RATIO = 0.2


def _mqtt_len(length):
    encoded = bytearray()
    while True:
        digit = length & 0x7F
        length >>= 7
        if length:
            digit |= 0x80
        encoded.append(digit)
        if not length:
            return bytes(encoded)


def _mqtt_field(payload):
    return struct.pack("!H", len(payload)) + payload


def _recv_exact(sock, length, deadline):
    chunks = bytearray()
    while len(chunks) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Bambu MQTT timed out")
        sock.settimeout(max(0.1, remaining))
        with external_operation():
            chunk = sock.recv(length - len(chunks))
        if not chunk:
            raise ConnectionError("Bambu MQTT connection closed")
        chunks.extend(chunk)
    return bytes(chunks)


def _mqtt_read_packet(sock, deadline):
    header = _recv_exact(sock, 1, deadline)[0]
    length = 0
    multiplier = 1
    for _ in range(4):
        digit = _recv_exact(sock, 1, deadline)[0]
        length += (digit & 0x7F) * multiplier
        if length > 2 * 1024 * 1024:
            raise ValueError("Bambu MQTT packet exceeds limit")
        if not digit & 0x80:
            body = _recv_exact(sock, length, deadline) if length else b""
            return header, body
        multiplier *= 128
    raise ValueError("invalid MQTT remaining length")


@contextmanager
def _bambu_lan_stage(stage):
    """Mark the step of a Bambu LAN read that failed, keeping the exception type.

    Readers and the background runtime keep catching the same exceptions; only
    printer setup reads the mark, to tell the person what to fix.
    """
    try:
        yield
    except (OSError, ValueError) as exc:
        if getattr(exc, "fh_bambu_stage", None) is None:
            try:
                exc.fh_bambu_stage = stage
            except AttributeError:
                pass
        raise


def _resolved_bambu_address(host):
    with _bambu_lan_stage("address"):
        return _resolved_lan_address(
            host, BAMBU_MQTT_PORT, "Bambu address must resolve inside the local network"
        )


def _resolved_lan_address(
    host, port, error="Printer address must resolve inside the local network"
):
    """Resolve once and return only a private/link-local LAN destination."""
    if not isinstance(host, str):
        raise ValueError("invalid LAN address")
    host = host.strip().strip("[]")
    if not host or len(host) > 253 or any(ch in host for ch in "/\\?#@"):
        raise ValueError("invalid LAN address")
    # One question for the printer instead of one per port and request.
    ask_for_printer_address(host)
    with external_operation():
        addresses = socket.getaddrinfo(
            host,
            port,
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
    for family, socktype, proto, _, sockaddr in addresses:
        try:
            address = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        allowed = (
            DEV_CONTOUR if address.is_loopback else address.is_private or address.is_link_local
        )
        if allowed and not (address.is_multicast or address.is_unspecified):
            if sockaddr[0] != host:
                # A printer given by name is reached at the address the name
                # stands for, and OrcaSlicer counts that as another address.
                ask_for_printer_address(sockaddr[0])
            return family, socktype, proto, sockaddr
    raise ValueError(error)


class BambuCertificateRejected(ConnectionError):
    """The device at a printer's address is not the printer that was linked."""


class BambuAuthRejected(PermissionError):
    """The printer refused the access code.

    OrcaSlicer refusing the plugin the printer's address is a PermissionError
    too; only this one is about the code.
    """


class BambuLoginRefused(ConnectionError):
    """The printer's MQTT server refused the login for a reason other than the code.

    CONNACK 1-3 (protocol, client id, server unavailable): retrying later can
    succeed, and telling the person to re-enter the code would send them the
    wrong way.
    """


def _check_bambu_connack(header, connack):
    """Raise unless the printer accepted the MQTT login; the answer code goes to the log.

    Only CONNACK 4 and 5 are about the access code.
    """
    if (header & 0xF0) != 0x20 or len(connack) < 2:
        raise ConnectionError("Bambu MQTT login answer malformed")
    code = connack[1]
    if code == 0:
        return
    fh_log("bambu_lan_connack=%d" % code)
    if code in (4, 5):
        fh_log("bambu_lan_auth_rejected")
        raise BambuAuthRejected("Bambu MQTT authentication rejected (CONNACK %d)" % code)
    raise BambuLoginRefused("Bambu MQTT login refused (CONNACK %d)" % code)


def bambu_host_denied(exc):
    """Whether OrcaSlicer, not the printer, refused this Bambu LAN operation."""
    return isinstance(exc, PermissionError) and not isinstance(exc, BambuAuthRejected)


# After OrcaSlicer refuses the printer's address the stream asks again this
# much later, each time longer: every attempt can put one more question in
# front of the person, and an unanswered one is still on screen.
BAMBU_HOST_DENIED_WAITS = (90.0, 300.0, 1800.0)
# A printer that does not answer is tried again after this long, doubling.
BAMBU_STREAM_RETRY_SECONDS = 5.0
BAMBU_STREAM_RETRY_MAX_SECONDS = 60.0


def bambu_stream_retry_wait(denied, failures):
    """Seconds before the stream connects again after its ``failures``-th failure in a row.

    ``denied`` counts how many of them in a row were OrcaSlicer's refusals.
    """
    if denied:
        return BAMBU_HOST_DENIED_WAITS[min(denied, len(BAMBU_HOST_DENIED_WAITS)) - 1]
    return min(
        BAMBU_STREAM_RETRY_SECONDS * (2 ** (max(failures, 1) - 1)),
        BAMBU_STREAM_RETRY_MAX_SECONDS,
    )


def bambu_setup_failure(exc, serial_given):
    """Return (stage, message key) for a failed Bambu LAN check.

    The stage comes from _bambu_lan_stage. The keys follow what OrcaSlicer
    itself tells the user at the same step. A refused MQTT login is an access
    failure; an accepted login without status cannot identify the printer mode.
    """
    stage = getattr(exc, "fh_bambu_stage", None) or "unknown"
    if isinstance(exc, BambuCertificateRejected):
        return "tls", "bambuCertificateRejected"
    if isinstance(exc, BambuAuthRejected):
        return "auth", "bambuLanAuthRejected"
    if isinstance(exc, BambuLoginRefused):
        return "auth", "bambuLanLoginRefused"
    if isinstance(exc, PermissionError):
        # OrcaSlicer has not allowed the address yet; the code was never tried.
        # The site knows the steps by name, and this one stops the connection.
        return "connect", "bambuHostPermission"
    if stage == "address":
        # getaddrinfo failures are OSError; a public or malformed address is
        # ValueError from _resolved_lan_address.
        return stage, "bambuUnreachable" if isinstance(exc, OSError) else "bambuNotLocal"
    if stage == "connect":
        return stage, "bambuUnreachable"
    if stage in {"tls", "auth"}:
        return stage, "bambuTlsFailed"
    if stage == "subscribe":
        return stage, "bambuSubscriptionRejected"
    if stage == "report":
        return stage, "bambuNoReport" if serial_given else "bambuNoReportSerial"
    return stage, "bambuInvalid"


_SETUP_REPORT_STAGES = {
    "bambuLocalConfigCorrupt": "local",
    "bambuCodeRequired": "repair",
    "bambuRepairUnavailable": "repair",
    "bambuSerialRequired": "report",
    "bambuPairingFailed": "pair",
    "bambuPairingExpired": "pair",
    "bambuPairingRenewFailed": "pair",
    "bambuRepairRequired": "snapshot",
}

# How long a pairing that got 401 waits for the open site page to issue a new
# code. The page answers with one API call; past this the person sees the
# ordinary "code expired" message.
PAIRING_RENEW_TIMEOUT_SECONDS = 20
_PAIRING_RENEWAL_LOCK = threading.Lock()


def _setup_report_platform():
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "other"


def report_printer_bridge_setup_attempt(pairing_code, provider, transport, stage, code):
    """Tell the site why a local printer check ended without pairing.

    Best effort and content-free: only the step and the message key travel,
    never an address, serial or access code. The pairing code identifies the
    connector the site already created, so no account token is needed.
    """
    if not isinstance(pairing_code, str) or not 8 <= len(pairing_code) <= 32:
        return None
    status, _ = http_post_json(
        "/printer-bridge/setup-attempt",
        "",
        {
            "pairing_code": pairing_code,
            "provider": provider,
            "transport": transport,
            "source_instance_id": plugin_source_instance_id(),
            "stage": stage,
            "code": code,
            "plugin_version": PLUGIN_VERSION,
            "platform": _setup_report_platform(),
        },
    )
    fh_log("printer setup attempt reported: stage=%s code=%s HTTP %s" % (stage, code, status))
    return status


# Where a local setup stopped, by the code the page shows for it.
_LAN_SETUP_REPORT_STAGES = {
    "notFound": "address",
    "serial": "address",
    "unreachable": "connect",
    "permission": "connect",
    "lan_mode": "connect",
    "busy": "connect",
    "auth": "auth",
    "refused": "auth",
    "credentials": "auth",
    "access_code": "auth",
    "check_code": "auth",
    "unsupported": "report",
    "firmware": "report",
    "octoprint": "report",
    "identity": "report",
    "invalid": "report",
    "linked": "pair",
    "pairing": "pair",
    "server": "snapshot",
    # Several printers fit and the person has not picked one yet.
    "choose": "dialog",
}


def _report_lan_setup_failure(pairing_code, provider, code):
    """Tell the site why a local printer was not linked; never worth failing over."""
    if not isinstance(code, str) or _normalize_bridge_recovery_code(pairing_code) is not None:
        return
    try:
        report_printer_bridge_setup_attempt(
            pairing_code, provider, "orca_plugin_lan",
            _LAN_SETUP_REPORT_STAGES.get(code, "unknown"), code,
        )
    except (OSError, TypeError, ValueError):
        fh_log("printer setup attempt report failed")


# --------------------------------------------------------------------------- #
# Printers linked by an address the person typed
# --------------------------------------------------------------------------- #
# The local routes take a printer's address from its OrcaSlicer profile, and
# many profiles have none: people who send prints from another program never
# fill it in. The page then asks for the address and hands it to the plugin.
# It is kept in the plugin's private storage while the printer stays linked and
# is never sent to FilamentHub.
MAX_TYPED_ADDRESSES = 64
MAX_TYPED_ADDRESS_LENGTH = 500
_TYPED_ADDRESS_LOCK = threading.Lock()


def _typed_connection(provider, address):
    """The connection an OrcaSlicer profile with this address would give, or None."""
    connection = {"label": "", "typed": True}
    if provider == PRUSALINK_PROVIDER:
        endpoint = prusalink_endpoint(address)
        if endpoint is None:
            return None
        # A login is typed in OrcaSlicer only; the reading says it is missing.
        return dict(connection, host=endpoint[0], port=endpoint[1], credentials=None)
    host = creality_host(address)
    if not host:
        return None
    connection["host"] = host
    if provider == FLASHFORGE_PROVIDER:
        connection.update(route=FLASHFORGE_ROUTE_KNOWN, serial="", check_code="")
    elif provider == CREALITY_PROVIDER:
        connection["route"] = CREALITY_ROUTE_KNOWN
    elif provider == SDCP_PROVIDER:
        connection["route"] = SDCP_ROUTE_KNOWN
    elif provider == ELEGOO_MQTT_PROVIDER:
        connection["access_code"] = elegoo_mqtt_access_code("")
    return connection


def _load_typed_addresses():
    try:
        with open(TYPED_ADDRESS_FILE, "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    items = payload.get("printers") if isinstance(payload, dict) else None
    if not isinstance(items, list) or payload.get("version") != 1:
        return []
    return [
        {key: item[key] for key in ("provider", "physical_printer_id", "address")}
        for item in items[:MAX_TYPED_ADDRESSES]
        if isinstance(item, dict)
        and isinstance(item.get("provider"), str)
        and type(item.get("physical_printer_id")) is int
        and isinstance(item.get("address"), str)
        and 0 < len(item["address"]) <= MAX_TYPED_ADDRESS_LENGTH
    ]


def _typed_address_of(provider, physical_printer_id):
    return next((
        item["address"] for item in _load_typed_addresses()
        if item["provider"] == provider and item["physical_printer_id"] == physical_printer_id
    ), "")


def _lan_bindings(provider):
    if provider == FLASHFORGE_PROVIDER:
        return _load_flashforge_bindings()
    if provider == CREALITY_PROVIDER:
        return _load_creality_bindings()
    if provider == ANYCUBIC_PROVIDER:
        return _load_anycubic_bindings()
    if provider == PRUSALINK_PROVIDER:
        return _load_prusalink_bindings()
    return _load_profile_lan_bindings(provider)


def _with_typed_connections(provider, connections):
    """Profiles first, then linked printers whose address only the person gave."""
    typed = [item for item in _load_typed_addresses() if item["provider"] == provider]
    if not typed:
        return connections
    linked = {item["physical_printer_id"] for item in _lan_bindings(provider)}
    known = {item["host"].lower() for item in connections}
    result = list(connections)
    for item in typed:
        connection = _typed_connection(provider, item["address"])
        if (connection and item["physical_printer_id"] in linked
                and connection["host"].lower() not in known):
            known.add(connection["host"].lower())
            result.append(connection)
    return result


def _profile_connections(connections):
    """Only what OrcaSlicer's own profiles say: a typed address belongs to one card."""
    return [item for item in connections or [] if not item.get("typed")]


def _lan_setup_target(provider, physical_printer_id, msg, connections):
    """Which connections one setup may use: ``(connections, typed address)``.

    An address the person typed names the printer by itself. When a profile has
    the same one, the profile is used: it may hold a login as well. ``None``
    instead of connections means the address cannot be a printer's.
    """
    profiles = _profile_connections(connections)
    address = msg.get("host") or ""
    if not address and not msg.get("connectionRef"):
        address = _typed_address_of(provider, physical_printer_id)
    if not address:
        return profiles, ""
    typed = _typed_connection(provider, address)
    if typed is None:
        return None, ""
    same = [item for item in profiles if item["host"].lower() == typed["host"].lower()]
    return (same, "") if same else ([typed], address)


def _remember_typed_address(provider, physical_printer_id, address):
    """Keep the typed address of a printer just linked; without one, forget the old."""
    with _TYPED_ADDRESS_LOCK:
        items = _load_typed_addresses()
        linked = {
            name: {item["physical_printer_id"] for item in _lan_bindings(name)}
            for name in {item["provider"] for item in items}
        }
        kept = [
            item for item in items
            if item["physical_printer_id"] in linked[item["provider"]]
            and (item["provider"], item["physical_printer_id"]) != (provider, physical_printer_id)
        ]
        if address:
            kept.append({
                "provider": provider, "physical_printer_id": physical_printer_id,
                "address": address,
            })
        if kept == items:
            return
        write_json_atomic(
            TYPED_ADDRESS_FILE, {"version": 1, "printers": kept[-MAX_TYPED_ADDRESSES:]}, mode=0o600
        )
    _publish_typed_connections(provider)


def _publish_typed_connections(provider):
    """Give the watcher the address at once; its own list is rebuilt only from time to time."""
    if provider in PROFILE_LAN_PROVIDERS:
        lock, store, key = _PROFILE_LAN_CONNECTIONS_LOCK, _PROFILE_LAN_CONNECTIONS["items"], provider
    else:
        lock, store = {
            FLASHFORGE_PROVIDER: (_FLASHFORGE_CONNECTIONS_LOCK, _FLASHFORGE_CONNECTIONS),
            CREALITY_PROVIDER: (_CREALITY_CONNECTIONS_LOCK, _CREALITY_CONNECTIONS),
            ANYCUBIC_PROVIDER: (_ANYCUBIC_CONNECTIONS_LOCK, _ANYCUBIC_CONNECTIONS),
            PRUSALINK_PROVIDER: (_PRUSALINK_CONNECTIONS_LOCK, _PRUSALINK_CONNECTIONS),
        }[provider]
        key = "items"
    if store is None or store.get(key) is None:
        return
    items = _with_typed_connections(provider, _profile_connections(store[key]))
    with lock:
        store[key] = [dict(item) for item in items]


def _run_lan_setup(catalog, provider, request, result_type, runtime, typed_address, configure):
    """Link one printer, answer the page, then tell the site why if it failed (worker).

    ``request`` is ``(request id, physical printer id, material system id,
    pairing code)``; ``configure`` does the linking, or is None when the typed
    address cannot be a printer's.
    """
    request_id, physical_printer_id, material_system_id, pairing_code = request
    try:
        result = configure() if configure else {"ok": False, "code": "unreachable"}
    except PluginLifecycleStopped:
        raise
    except Exception as exc:
        fh_log("%s setup failed: %s" % (provider, failure_text(exc)))
        result = {"ok": False, "code": "invalid"}
    if result.get("ok"):
        try:
            _remember_typed_address(provider, physical_printer_id, typed_address)
        except (OSError, ValueError) as exc:
            fh_log("%s typed address not kept: %s" % (provider, failure_text(exc)))
    else:
        fh_log("%s setup: %s" % (provider, result.get("code")))
    catalog._deliver(result_type, requestId=request_id, result=result)
    if result.get("ok"):
        _wake_usage_watch(runtime, (physical_printer_id, material_system_id))
    else:
        # After the answer: the person must not wait for this.
        _report_lan_setup_failure(pairing_code, provider, result.get("code"))


def _valid_lan_setup_request(msg):
    """The fields every local setup request shares, checked before anything runs."""
    connection_ref = msg.get("connectionRef") or ""
    address = msg.get("host") or ""
    return (
        _valid_bridge_setup_code(msg.get("pairingCode"))
        and isinstance(connection_ref, str) and len(connection_ref) <= 120
        and isinstance(address, str) and len(address) <= MAX_TYPED_ADDRESS_LENGTH
    )


def _bambu_tls_context(verify, maximum_version=None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # A printer certificate names a serial number, not a host; the caller
    # compares it.
    context.check_hostname = False
    if verify:
        context.verify_mode = ssl.CERT_REQUIRED
        # Bambu Lab's root certificates do not satisfy the strict X.509 checks
        # that newer Python turns on by default.
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
        context.load_verify_locations(cadata=BAMBU_CA_CERTIFICATES)
    else:
        context.verify_mode = ssl.CERT_NONE
    if maximum_version is not None:
        context.maximum_version = maximum_version
    return context


def _bambu_tls_handshake(address, timeout, verify, maximum_version=None):
    family, socktype, proto, sockaddr = address
    ensure_worker_generation_active()
    raw = socket.socket(family, socktype, proto)
    raw.settimeout(timeout)
    try:
        with external_operation(), _bambu_lan_stage("connect"):
            raw.connect(sockaddr)
        with external_operation(), _bambu_lan_stage("tls"):
            return _bambu_tls_context(verify, maximum_version).wrap_socket(
                raw, server_hostname=None
            )
    except Exception:
        raw.close()
        raise


def _bambu_pinned_certificate(config):
    """The certificate saved for the printer behind ``config``, if any.

    Read from the saved connection rather than from ``config``: a reader that
    has been running since before the certificate was saved holds a copy
    without it.
    """
    physical_printer_id = config.get("physical_printer_id")
    if type(physical_printer_id) is not int:
        return ""
    serial = _normalized_bambu_serial(config.get("serial"))
    with _BAMBU_CONFIG_LOCK:
        payload, status = load_bambu_config_diagnostic()
    if status != "valid":
        return ""
    saved = next(
        (
            item for item in payload["printers"]
            if item.get("physical_printer_id") == physical_printer_id
        ),
        None,
    )
    if saved is None or (
        serial and _normalized_bambu_serial(saved.get("serial")) != serial
    ):
        return ""
    pinned = saved.get("certificate")
    if isinstance(pinned, str) and re.fullmatch(r"[0-9a-f]{64}", pinned):
        return pinned
    return ""


def _remember_bambu_certificate(config, sock):
    """Save the certificate of a printer that has just accepted the access code.

    Only a linked connection is saved: one that is still being set up has no
    bridge credential yet, and its binding is written by the setup itself.
    Waiting for the access code to be accepted keeps another device that
    happened to answer at the address from being remembered as the printer.
    """
    read = getattr(sock, "getpeercert", None)
    physical_printer_id = config.get("physical_printer_id")
    serial = _normalized_bambu_serial(config.get("serial"))
    bridge_token = config.get("bridge_token")
    if (
        read is None
        or type(physical_printer_id) is not int
        or not serial
        or not bridge_token
    ):
        return
    seen = bambu_certificate_fingerprint(read(True))
    if not seen:
        return
    try:
        with _BAMBU_CONFIG_LOCK:
            payload, status = load_bambu_config_diagnostic()
            if status != "valid":
                return
            saved = next(
                (
                    item for item in payload["printers"]
                    if item.get("physical_printer_id") == physical_printer_id
                ),
                None,
            )
            if (
                saved is None
                or saved.get("bridge_token") != bridge_token
                or _normalized_bambu_serial(saved.get("serial")) != serial
                or saved.get("certificate") == seen
            ):
                return
            saved["certificate"] = seen
            save_bambu_config(payload)
    except (OSError, ValueError):
        # Not saved this time; the next connection tries again.
        fh_log("bambu_lan_certificate_not_saved")
        return
    fh_log("bambu_lan_certificate_saved")


def _open_bambu_tls(address, timeout, config, maximum_version=None, *, mqtt_version_fallback=False):
    """Connect to the printer saved as ``config`` and to nobody else.

    A linked printer is recognised by the certificate it presented when it last
    accepted the access code. A different certificate is accepted only when
    Bambu Lab issued it to the same serial number; otherwise nothing, the
    access code included, is sent. A printer without a saved certificate is
    trusted as it is: newer models are issued by certificates this build may
    not carry yet, so the chain alone cannot be required of everyone.
    """
    deadline = time.monotonic() + timeout

    def handshake(verify, attempt_limit=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Bambu TLS connection timed out")
        if attempt_limit is not None:
            remaining = min(remaining, attempt_limit)
        return _bambu_tls_handshake(address, remaining, verify, maximum_version)

    pinned = _bambu_pinned_certificate(config)
    may_retry = mqtt_version_fallback and maximum_version is None
    try:
        sock = handshake(False, timeout / 2 if may_retry else None)
    except (TimeoutError, ssl.SSLError) as exc:
        protocol_mismatch = getattr(exc, "reason", None) in {
            "TLSV1_ALERT_PROTOCOL_VERSION", "UNSUPPORTED_PROTOCOL", "WRONG_VERSION_NUMBER",
        }
        if (not may_retry or getattr(exc, "fh_bambu_stage", None) != "tls"
                or not (isinstance(exc, TimeoutError) or protocol_mismatch)):
            raise
        # Some MQTT firmware hangs on a TLS 1.3 offer. Retry once with the
        # remaining time and run the same certificate checks before login.
        maximum_version = ssl.TLSVersion.TLSv1_2
        sock = handshake(False)
    if pinned and bambu_certificate_fingerprint(sock.getpeercert(True)) != pinned:
        sock.close()
        try:
            sock = handshake(True)
        except ssl.SSLCertVerificationError:
            fh_log("bambu_lan_certificate_rejected")
            raise BambuCertificateRejected(
                "Bambu printer certificate changed"
            ) from None
        serial = _normalized_bambu_serial(config.get("serial"))
        if serial and bambu_certificate_serial(sock.getpeercert()) != serial:
            sock.close()
            fh_log("bambu_lan_certificate_rejected")
            raise BambuCertificateRejected("Bambu certificate names another printer")
    sock.settimeout(timeout)
    return sock


def _open_bambu_mqtt(host, access_code, timeout, config=None):
    return _open_bambu_tls(
        _resolved_bambu_address(host), timeout, config or {}, mqtt_version_fallback=True,
    )


def read_bambu_lan_snapshot(config, timeout=BAMBU_MQTT_TIMEOUT, on_report=None):
    """Read a Bambu snapshot, or keep receiving reports for a lifecycle-bound callback.

    The access code is used only for this local TLS connection. The returned
    payload deliberately contains no address or credential.
    """
    ensure_worker_generation_active()
    host = config.get("host") or ""
    access_code = config.get("access_code") or ""
    serial = (config.get("serial") or "").strip()
    if not access_code:
        raise ValueError("missing Bambu access code")
    deadline = time.monotonic() + timeout
    sock = _open_bambu_mqtt(
        host, access_code, min(timeout, BAMBU_MQTT_TIMEOUT), config
    )
    try:
        variable = _mqtt_field(b"MQTT") + bytes([4, 0xC2]) + struct.pack("!H", 30)
        client_id = ("fhub-" + secrets.token_hex(6)).encode("ascii")
        connection = (
            variable
            + _mqtt_field(client_id)
            + _mqtt_field(b"bblp")
            + _mqtt_field(access_code.encode("utf-8"))
        )
        with _bambu_lan_stage("auth"):
            with external_operation():
                sock.sendall(b"\x10" + _mqtt_len(len(connection)) + connection)
            header, connack = _mqtt_read_packet(sock, deadline)
            _check_bambu_connack(header, connack)
        _remember_bambu_certificate(config, sock)

        report_topic = (
            "device/%s/report" % serial if serial else "device/+/report"
        ).encode("utf-8")
        subscribe = struct.pack("!H", 1) + _mqtt_field(report_topic) + b"\x00"
        with _bambu_lan_stage("subscribe"):
            with external_operation():
                sock.sendall(b"\x82" + _mqtt_len(len(subscribe)) + subscribe)
            sub_header, suback = _mqtt_read_packet(sock, deadline)
            if (
                (sub_header & 0xF0) != 0x90
                or len(suback) < 3
                or suback[2] == 0x80
            ):
                raise ConnectionError("Bambu MQTT subscription rejected")

        def request_full_snapshot(target_serial):
            topic = ("device/%s/request" % target_serial).encode("utf-8")
            body = json.dumps(
                {"pushing": {"sequence_id": "0", "command": "pushall"}},
                separators=(",", ":"),
            ).encode("utf-8")
            publish = _mqtt_field(topic) + body
            with external_operation():
                sock.sendall(b"\x30" + _mqtt_len(len(publish)) + publish)

        if serial:
            request_full_snapshot(serial)

        received = {}
        last_ping = last_status = time.monotonic()
        while on_report is not None or time.monotonic() < deadline:
            if on_report is not None:
                ensure_worker_generation_active()
                now = time.monotonic()
                if now - last_status >= BAMBU_REPORT_STALE_SECONDS:
                    raise TimeoutError("Bambu MQTT status timed out")
                if now - last_ping >= 15:
                    with external_operation():
                        sock.sendall(b"\xC0\x00")
                    last_ping = time.monotonic()
                with external_operation():
                    ready = sock.pending() or select.select([sock], [], [], 2)[0]
                if not ready:
                    continue
            try:
                header, packet = _mqtt_read_packet(
                    sock,
                    min(time.monotonic() + BAMBU_MQTT_TIMEOUT, last_status + BAMBU_REPORT_STALE_SECONDS)
                    if on_report is not None else deadline,
                )
            except TimeoutError:
                if received:
                    return serial, received
                raise
            packet_type = header & 0xF0
            if packet_type == 0xC0:
                with external_operation():
                    sock.sendall(b"\xD0\x00")
                continue
            if packet_type != 0x30 or len(packet) < 2:
                continue
            topic_length = struct.unpack("!H", packet[:2])[0]
            if len(packet) < 2 + topic_length:
                continue
            topic = packet[2 : 2 + topic_length].decode("utf-8", "replace")
            parts = topic.split("/")
            if len(parts) != 3 or parts[0] != "device" or parts[2] != "report":
                continue
            topic_serial = parts[1]
            if not re.fullmatch(r"[A-Za-z0-9._-]{4,80}", topic_serial):
                continue
            if serial and topic_serial != serial:
                continue
            if not serial:
                serial = topic_serial
                request_full_snapshot(serial)
            payload_offset = 2 + topic_length
            qos = (header >> 1) & 0x03
            if qos == 0x03:
                continue
            if qos:
                if len(packet) < payload_offset + 2:
                    continue
                payload_offset += 2
            try:
                message = json.loads(packet[payload_offset:].decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            report = message.get("print") if isinstance(message, dict) else None
            if not _bambu_status_update(report):
                continue
            report.pop("_fh_feed_ready", None)
            last_status = time.monotonic()
            if on_report is not None:
                on_report(serial, report)
                continue
            received = _merge_bambu_report(received, report)
            if received.get("gcode_state") and _bambu_feed_ready(received):
                return serial, received
        if received:
            return serial, received
        raise TimeoutError("Bambu MQTT report timed out")
    except (OSError, ValueError) as exc:
        # Anything after an accepted subscription: the printer took the access
        # code but sent no usable report in time.
        if getattr(exc, "fh_bambu_stage", None) is None:
            exc.fh_bambu_stage = "report"
        raise
    finally:
        try:
            sock.sendall(b"\xE0\x00")
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass


class _BambuCommandDeadlineExpired(TimeoutError):
    """The host deadline elapsed before the device command was sent."""


class _BambuMaterialWriteDisabled(PermissionError):
    """This local connection is configured to observe the printer only."""


def _publish_bambu_json(
    config,
    serial,
    payload,
    timeout=BAMBU_MQTT_TIMEOUT,
    absolute_deadline=None,
):
    """Publish one allowlisted local Bambu command over a short TLS session."""
    ensure_worker_generation_active()
    if not _bambu_material_write_enabled(config):
        raise _BambuMaterialWriteDisabled("material_write_disabled")
    access_code = config.get("access_code") or ""
    if not access_code or not re.fullmatch(r"[A-Za-z0-9._-]{4,80}", serial or ""):
        raise ValueError("invalid Bambu command context")
    started_at = time.monotonic()
    deadline = started_at + timeout
    if absolute_deadline is not None:
        deadline = min(deadline, absolute_deadline)

    def ensure_before_command_deadline():
        if time.monotonic() < deadline:
            return
        if absolute_deadline is not None and deadline == absolute_deadline:
            raise _BambuCommandDeadlineExpired("Bambu command deadline expired")
        raise TimeoutError("Bambu MQTT timed out")

    ensure_before_command_deadline()
    connection_timeout = deadline - started_at
    try:
        sock = _open_bambu_mqtt(
            config.get("host") or "", access_code, connection_timeout, config
        )
    except TimeoutError as exc:
        if absolute_deadline is not None and time.monotonic() >= absolute_deadline:
            raise _BambuCommandDeadlineExpired(
                "Bambu command deadline expired"
            ) from exc
        raise
    try:
        ensure_before_command_deadline()
        variable = _mqtt_field(b"MQTT") + bytes([4, 0xC2]) + struct.pack("!H", 30)
        client_id = ("fhub-" + secrets.token_hex(6)).encode("ascii")
        connection = (
            variable
            + _mqtt_field(client_id)
            + _mqtt_field(b"bblp")
            + _mqtt_field(access_code.encode("utf-8"))
        )
        with external_operation():
            sock.sendall(b"\x10" + _mqtt_len(len(connection)) + connection)
        try:
            header, connack = _mqtt_read_packet(sock, deadline)
        except TimeoutError as exc:
            if absolute_deadline is not None and time.monotonic() >= absolute_deadline:
                raise _BambuCommandDeadlineExpired(
                    "Bambu command deadline expired"
                ) from exc
            raise
        _check_bambu_connack(header, connack)
        _remember_bambu_certificate(config, sock)
        topic = ("device/%s/request" % serial).encode("utf-8")
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        publish = _mqtt_field(topic) + body
        # TCP/TLS and MQTT authentication consume the same host-side budget.
        # A slow CONNACK must not let an expired assignment reach the printer.
        ensure_before_command_deadline()
        with external_operation():
            sock.sendall(b"\x30" + _mqtt_len(len(publish)) + publish)
    finally:
        try:
            sock.sendall(b"\xE0\x00")
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass


def _bambu_scalar(value):
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    return text or None


def _bambu_material_target(preset_id, profile):
    if not isinstance(profile, dict):
        return None
    filament_id = _bambu_scalar(profile.get("filament_id"))
    setting_id = _bambu_scalar(profile.get("setting_id"))
    material = _bambu_scalar(profile.get("filament_type"))
    color = _bambu_color(
        _bambu_scalar(profile.get("filament_colour"))
        or _bambu_scalar(profile.get("default_filament_colour"))
    )
    nozzle_min = _bambu_int(_bambu_scalar(profile.get("nozzle_temperature_range_low")))
    nozzle_max = _bambu_int(_bambu_scalar(profile.get("nozzle_temperature_range_high")))
    if not all((filament_id, setting_id, material, color)):
        return None
    if nozzle_min is None or nozzle_max is None or nozzle_min > nozzle_max:
        return None
    return {
        "preset_id": preset_id,
        "name": str(profile.get("name") or "")[:200] or "#%d" % preset_id,
        "filament_id": filament_id[:100],
        "setting_id": setting_id[:100],
        "material": material[:100],
        "color_hex": color,
        "nozzle_temp_min": nozzle_min,
        "nozzle_temp_max": nozzle_max,
    }


def _bambu_committed_spool_target(binding, commit, host_profiles):
    """Build a target from canonical spool facts and one loaded host preset."""
    if not binding.get("bridge_token"):
        return None, "auth"
    status, body = http_get_bridge_json("/printer-bridge/snapshot", binding["bridge_token"])
    if status == 401:
        invalidate_bambu_bridge_token(
            binding.get("physical_printer_id"), binding.get("bridge_token")
        )
        return None, "auth"
    if status == 403:
        return None, "access"
    if status != 200:
        return None, "server"
    snapshot = _decode_json_object(body)
    if (
        snapshot is None
        or snapshot.get("physical_printer_id") != binding.get("physical_printer_id")
        or snapshot.get("material_system_id") != binding.get("material_system_id")
    ):
        return None, "material_system_not_found"
    slot = next(
        (
            item for item in snapshot.get("slots") or []
            if isinstance(item, dict)
            and item.get("material_slot_id") == commit.get("materialSlotId")
        ),
        None,
    )
    desired = commit.get("desired")
    if slot is None:
        return None, "slot_not_found"
    if (
        slot.get("index") != commit.get("providerIndex")
        or slot.get("assignment_revision") != commit.get("assignmentRevision")
        or not isinstance(desired, dict)
    ):
        return None, "stale_assignment"
    preset = slot.get("preset")
    spool = slot.get("spool")
    if (
        not isinstance(preset, dict)
        or preset.get("id") != desired.get("presetId")
        or not isinstance(spool, dict)
        or spool.get("id") != desired.get("spoolId")
    ):
        return None, "stale_assignment"
    preset_id = desired.get("presetId")
    profile = host_profiles.get(preset_id) if isinstance(host_profiles, dict) else None
    target = _bambu_material_target(preset_id, profile)
    if target is None:
        return None, "preset_not_loaded"
    material = _bambu_scalar(spool.get("material_type"))
    color = _bambu_color(spool.get("color_hex"))
    if material is None or color is None:
        return None, "spool_facts_unavailable"
    if material.upper() != str(target["material"]).upper():
        return None, "material_mismatch"
    target = dict(target)
    target["material"] = material[:100]
    target["color_hex"] = color
    return target, None


def _bambu_material_matches(slot, target):
    if not isinstance(slot, dict) or not isinstance(target, dict):
        return False
    return (
        slot.get("filament_id") == target.get("filament_id")
        and (
            not slot.get("setting_id")
            or slot.get("setting_id") == target.get("setting_id")
        )
        and str(slot.get("material") or "").upper()
        == str(target.get("material") or "").upper()
        and str(slot.get("color_hex") or "").upper()
        == str(target.get("color_hex") or "").upper()
        and slot.get("nozzle_temp_min") == target.get("nozzle_temp_min")
        and slot.get("nozzle_temp_max") == target.get("nozzle_temp_max")
    )


def _bambu_material_command(locator, target):
    ams_id = locator["ams_id"]
    slot_id = locator["slot_id"]
    tray_id = (
        BAMBU_EXTERNAL_TRAY_DEPUTY
        if ams_id in {BAMBU_EXTERNAL_TRAY_MAIN, BAMBU_EXTERNAL_TRAY_DEPUTY}
        else slot_id
    )
    return {
        "print": {
            "command": "ams_filament_setting",
            "sequence_id": str(secrets.randbelow(900000000) + 100000000),
            "ams_id": ams_id,
            "slot_id": slot_id,
            "tray_id": tray_id,
            "tray_info_idx": target["filament_id"],
            "setting_id": target["setting_id"],
            "tray_color": target["color_hex"] + "FF",
            "nozzle_temp_min": target["nozzle_temp_min"],
            "nozzle_temp_max": target["nozzle_temp_max"],
            "tray_type": target["material"],
        }
    }


def _bambu_material_feed_ready(report, provider_indices):
    if _bambu_feed_ready(report):
        return True
    # An explicit external holder is usable without asserting that the printer
    # has no AMS. A sparse AMS delta cannot authorize a write to an AMS tray.
    return bool(provider_indices) and set(provider_indices) <= {
        BAMBU_EXTERNAL_TRAY_MAIN, BAMBU_EXTERNAL_TRAY_DEPUTY,
    } and all(_bambu_slot_locator(report, index) is not None for index in provider_indices)


def apply_bambu_material_targets(
    config,
    targets,
    timeout=BAMBU_MQTT_TIMEOUT,
    settle_delay=0.75,
    absolute_deadline=None,
):
    """Apply non-RFID material metadata and prove the resulting printer state."""
    if not _bambu_material_write_enabled(config):
        return {"ok": False, "code": "material_write_disabled", "report": None}
    serial, report = read_bambu_lan_snapshot(config, timeout=timeout)
    expected_serial = str(config.get("serial") or "").strip()
    if expected_serial and serial != expected_serial:
        return {"ok": False, "code": "printer_changed", "report": report}
    if not _bambu_material_feed_ready(report, targets):
        return {"ok": False, "code": "printer_state_incomplete", "report": report}
    state = str(report.get("gcode_state") or "").strip().upper()
    if state not in {"IDLE", "FINISH", "FAILED"}:
        return {"ok": False, "code": "printer_busy", "report": report}
    if absolute_deadline is not None and time.monotonic() >= absolute_deadline:
        return {"ok": False, "code": "expired", "report": report}

    prepared = []
    feed = parse_bambu_feed(report) or {"slots": []}
    slots = {item["index"]: item for item in feed.get("slots") or []}
    for provider_index, target in targets.items():
        slot = slots.get(provider_index)
        locator = _bambu_slot_locator(report, provider_index)
        if slot is None or locator is None:
            return {"ok": False, "code": "slot_not_found", "report": report}
        if (
            not slot.get("present")
            and provider_index
            not in {BAMBU_EXTERNAL_TRAY_MAIN, BAMBU_EXTERNAL_TRAY_DEPUTY}
        ):
            return {"ok": False, "code": "slot_empty", "report": report}
        if slot.get("provider_uid"):
            return {"ok": False, "code": "rfid_managed", "report": report}
        if not _bambu_material_matches(slot, target):
            prepared.append((provider_index, locator, target))

    try:
        for _provider_index, locator, target in prepared:
            if absolute_deadline is not None and time.monotonic() >= absolute_deadline:
                return {"ok": False, "code": "expired", "report": report}
            _publish_bambu_json(
                config,
                serial,
                _bambu_material_command(locator, target),
                timeout=timeout,
                absolute_deadline=absolute_deadline,
            )
    except _BambuMaterialWriteDisabled:
        return {"ok": False, "code": "material_write_disabled", "report": report}
    except _BambuCommandDeadlineExpired:
        return {"ok": False, "code": "expired", "report": report}
    except (OSError, PermissionError, TimeoutError, ValueError):
        # MQTT has no multi-slot transaction. If the connection breaks after a
        # preceding slot was accepted, preserve a fresh observation so the UI
        # can ask for another check instead of pretending nothing happened.
        try:
            final_serial, final_report = read_bambu_lan_snapshot(
                config, timeout=timeout
            )
            if final_serial != serial:
                return {
                    "ok": False,
                    "code": "printer_changed",
                    "report": final_report,
                }
        except (OSError, PermissionError, TimeoutError, ValueError):
            final_report = report
        return {"ok": False, "code": "write_failed", "report": final_report}

    final_report = report
    remaining = [item[0] for item in prepared]
    for _attempt in range(3):
        if not remaining:
            break
        if settle_delay > 0:
            time.sleep(settle_delay)
        final_serial, final_report = read_bambu_lan_snapshot(config, timeout=timeout)
        if final_serial != serial:
            return {"ok": False, "code": "printer_changed", "report": final_report}
        if not _bambu_material_feed_ready(final_report, remaining):
            continue
        final_feed = parse_bambu_feed(final_report) or {"slots": []}
        final_slots = {item["index"]: item for item in final_feed.get("slots") or []}
        remaining = [
            provider_index
            for provider_index in remaining
            if not _bambu_material_matches(
                final_slots.get(provider_index), targets[provider_index]
            )
        ]
    return {
        "ok": not remaining,
        "code": None if not remaining else "verification_failed",
        "report": final_report,
        "remaining": remaining,
    }


def _bambu_number(report, name):
    value = report.get(name)
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _bambu_slot_label(index):
    if index == BAMBU_EXTERNAL_TRAY_MAIN:
        return "External spool"
    if index == BAMBU_EXTERNAL_TRAY_DEPUTY:
        return "External spool 2"
    if index >= BAMBU_WIDE_UNIT_BASE:
        return "AMS HT %d" % (index - BAMBU_WIDE_UNIT_BASE + 1)
    return "AMS %d · %d" % (index // 4 + 1, index % 4 + 1)


def build_bambu_bridge_snapshot(config, source_instance_id, report):
    """Normalize a Bambu report into the server's provider-neutral contract."""
    state = str(report.get("gcode_state") or "").strip().upper()
    progress = _bambu_int(report.get("mc_percent"))
    remaining_minutes = _bambu_int(report.get("mc_remaining_time"))
    print_error = report.get("print_error")
    printer = {
        "state": _BAMBU_STATES.get(state, "unknown"),
        "progress_percent": progress if progress is None else max(0, min(progress, 100)),
        "remaining_seconds": (
            max(0, remaining_minutes * 60) if remaining_minutes is not None else None
        ),
        "current_layer": _bambu_int(report.get("layer_num")),
        "total_layers": _bambu_int(report.get("total_layer_num")),
        "job_name": (report.get("subtask_name") or report.get("gcode_file") or "")[:300]
        or None,
        "nozzle_temperature": _bambu_number(report, "nozzle_temper"),
        "nozzle_target_temperature": _bambu_number(report, "nozzle_target_temper"),
        "bed_temperature": _bambu_number(report, "bed_temper"),
        "bed_target_temperature": _bambu_number(report, "bed_target_temper"),
        "chamber_temperature": _bambu_number(report, "chamber_temper"),
        "wifi_signal": str(report.get("wifi_signal") or "")[:32] or None,
        "error_code": str(print_error)[:80] if print_error not in (None, 0, "0", "") else None,
    }
    feed = parse_bambu_feed(report)
    topology_complete = _bambu_feed_ready(report)
    active_index = feed.get("active_index") if feed else None
    slots = []
    for slot in (feed or {}).get("slots") or []:
        index = slot["index"]
        if not topology_complete and index not in {BAMBU_EXTERNAL_TRAY_MAIN, BAMBU_EXTERNAL_TRAY_DEPUTY}:
            continue
        item = {
            "provider_index": index,
            "label": _bambu_slot_label(index),
            "kind": "external" if index in {254, 255} else "slot",
            "present": slot.get("present"),
            "active_feed": index == active_index if active_index is not None else None,
            "material": slot.get("material"),
            "material_name": slot.get("material_name"),
            "color_hex": slot.get("color_hex"),
            "remaining_percent": slot.get("remaining_pct"),
            "remaining_grams": slot.get("remaining_g"),
        }
        tag_uid = _physical_tag_uid(slot.get("provider_uid"))
        if tag_uid is not None:
            item["tag_uid"] = tag_uid
            # The LAN report proves an identifier, not the RF technology.
            item["tag_technology"] = "unknown"
        slots.append(item)
    snapshot = {
        "material_system_id": config["material_system_id"],
        "provider": "bambu",
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(config, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": _bambu_connection_capabilities(config, report),
        "printer": printer,
        "slots": slots,
        "slot_topology_complete": topology_complete,
    }
    device_identity = _valid_bambu_device_identity(config.get("device_identity"))
    if device_identity is not None:
        snapshot["device_identity"] = device_identity
        _with_shared_identity(snapshot, "bambu_serial", _normalized_bambu_serial(config.get("serial")))
    return snapshot


def _fetch_bambu_device_identity(bridge_token, serial, physical_printer_id=None):
    if not bridge_token:
        return None
    status, body = http_get_bridge_json("/printer-bridge/identity-context", bridge_token)
    if status == 401 and isinstance(physical_printer_id, int):
        invalidate_bambu_bridge_token(physical_printer_id, bridge_token)
    if status != 200:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return _bambu_device_identity(payload.get("printer_discovery_key"), serial)


def _prepare_bambu_observation(config, observed_serial):
    """Pin an observation to its local printer before any cloud request."""
    if not config.get("bridge_token"):
        raise ValueError("bambu_bridge_repair_required")
    canonical_observed = _normalized_bambu_serial(observed_serial)
    if not canonical_observed:
        raise ValueError("invalid observed Bambu serial")
    canonical_expected = _normalized_bambu_serial(config.get("serial"))
    if canonical_expected and canonical_expected != canonical_observed:
        raise ValueError("Bambu serial mismatch")

    identity = _valid_bambu_device_identity(config.get("device_identity"))
    if identity is None:
        identity = _fetch_bambu_device_identity(
            config.get("bridge_token") or "",
            observed_serial,
            config.get("physical_printer_id"),
        )

    with _BAMBU_CONFIG_LOCK:
        payload = _load_bambu_config_for_mutation()
        current = next(
            (
                item
                for item in payload["printers"]
                if item.get("physical_printer_id") == config.get("physical_printer_id")
                and item.get("material_system_id") == config.get("material_system_id")
                and item.get("bridge_token") == config.get("bridge_token")
            ),
            None,
        )
        if current is None:
            raise ValueError("Bambu binding changed during observation")
        current_expected = _normalized_bambu_serial(current.get("serial"))
        if current_expected and current_expected != canonical_observed:
            raise ValueError("Bambu serial mismatch")
        current_identity = _valid_bambu_device_identity(current.get("device_identity"))
        if current_identity is not None:
            identity = current_identity
        _assert_bambu_binding_available(
            payload,
            current["physical_printer_id"],
            observed_serial,
            identity,
        )

        changed = False
        if not current_expected:
            current["serial"] = str(observed_serial).strip()[:80]
            changed = True
        if identity is not None and current_identity is None:
            current["device_identity"] = identity
            changed = True
        if changed:
            save_bambu_config(payload)
        return dict(current), payload["source_instance_id"]


def _bambu_local_binding(physical_printer_id, material_system_id):
    local = load_bambu_config()
    binding = next(
        (
            item
            for item in local["printers"]
            if item.get("physical_printer_id") == physical_printer_id
            and item.get("material_system_id") == material_system_id
            and item.get("bridge_token")
        ),
        None,
    )
    return local, binding


def _saved_bambu_is_ours(item, context):
    """Whether a saved Bambu connection belongs to this account or its workshop.

    Its identity is signed with the key of the card's owner. A workshop member
    connecting the owner's printer saves it under the owner's key, so for them
    the proof is the workshop's own record of that serial on that card.
    """
    if not context or _valid_bambu_device_identity(item.get("device_identity")) is None:
        return False
    if item["device_identity"] == _bambu_device_identity(context.get("discovery_key"), item.get("serial")):
        return True
    shared = _shared_identity(
        "bambu_serial", _normalized_bambu_serial(item.get("serial")), context.get("shared_discovery_key") or "",
    )
    return shared is not None and any(
        isinstance(known, dict) and known.get("kind") == "bambu_serial"
        and known.get("token") == shared["token"]
        and known.get("physical_printer_id") == item.get("physical_printer_id")
        for known in context.get("workshop_identities") or ()
    )


def _owned_bambu_connection(local, context, physical_printer_id, material_system_id):
    """Prove account ownership before reusing a saved local credential."""
    return next((item for item in local["printers"]
                 if item.get("physical_printer_id") == physical_printer_id
                 and item.get("material_system_id") == material_system_id
                 and _saved_bambu_is_ours(item, context)), None)


def _bambu_server_assignments(device, material_system_id):
    systems = device.get("material_systems") if isinstance(device, dict) else None
    system = next(
        (
            item
            for item in systems or []
            if isinstance(item, dict)
            and item.get("id") == material_system_id
            and item.get("provider") == "bambu"
        ),
        None,
    )
    if system is None:
        return None
    assignments = []
    for slot in system.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        provider_index = slot.get("provider_index")
        if type(provider_index) is not int or provider_index < 0:
            continue
        preset_id = slot.get("preset_id")
        spool_id = slot.get("spool_id")
        assignments.append({
            "slot": provider_index,
            "preset_id": preset_id if type(preset_id) is int and preset_id > 0 else None,
            "spool_id": spool_id if type(spool_id) is int and spool_id > 0 else None,
            "source_ts": str(slot.get("source_ts") or "") or None,
        })
    assignments.sort(key=lambda item: item["slot"])
    return assignments


def _bambu_assignment_snapshot(assignments):
    return [
        {
            "slot": item["slot"],
            "preset_id": item.get("preset_id"),
            "spool_id": item.get("spool_id"),
            "source_ts": item.get("source_ts"),
        }
        for item in assignments
    ]


def _bambu_material_preview(report, assignments, host_profiles):
    feed = parse_bambu_feed(report) or {"slots": []}
    slots = {item["index"]: item for item in feed.get("slots") or []}
    changes = []
    unresolved = []
    targets = {}
    for assignment in assignments:
        provider_index = assignment["slot"]
        preset_id = assignment.get("preset_id")
        spool_id = assignment.get("spool_id")
        slot = slots.get(provider_index)
        if preset_id is None:
            if spool_id is not None:
                unresolved.append({"slot": provider_index, "reason": "preset_required"})
            continue
        if slot is None:
            unresolved.append({"slot": provider_index, "reason": "slot_not_found"})
            continue
        if (
            not slot.get("present")
            and provider_index
            not in {BAMBU_EXTERNAL_TRAY_MAIN, BAMBU_EXTERNAL_TRAY_DEPUTY}
        ):
            unresolved.append({"slot": provider_index, "reason": "slot_empty"})
            continue
        if slot.get("provider_uid"):
            unresolved.append({"slot": provider_index, "reason": "rfid_managed"})
            continue
        target = _bambu_material_target(preset_id, host_profiles.get(preset_id))
        if target is None:
            unresolved.append({"slot": provider_index, "reason": "preset_not_loaded"})
            continue
        targets[provider_index] = target
        if _bambu_material_matches(slot, target):
            continue
        changes.append({
            "slot": provider_index,
            "presetId": preset_id,
            "presetName": target["name"],
            "currentMaterial": slot.get("material"),
            "currentColor": slot.get("color_hex"),
            "targetMaterial": target["material"],
            "targetColor": target["color_hex"],
        })
    return changes, unresolved, targets


# What a job's G-code says about its filament: shared with FH Edge.
# fh-bundle: filamenthub_job_gcode
from filamenthub_job_gcode import (
    SLICER_ESTIMATE_END_MARGIN_S,
    SLICER_ESTIMATE_MAX_LAYERS,
    SLICER_ESTIMATE_MAX_TOOLS,
    _MAX_GCODE,
    _SLICER_ESTIMATE_STATES,
    _finite_positive,
    _layer_weights_from_gcode,
    _layer_weights_from_gcode_stream,
    _weights_from_gcode,
    _weights_from_gcode_stream,
    gcode_length_profile,
    slicer_estimate_ended_unseen,
    slicer_estimate_followed,
    slicer_estimate_usage,
)
# fh-bundle-end

_MAX_INPUT = 64 * 1024 * 1024
_MAX_METADATA = 1024 * 1024
_MAX_RATIO = 1_000


def _weights_from_gcode_path(path: str) -> dict[int, float] | None:
    """The grams per tool the slicer wrote into one text G-code."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as stream:
            stream.seek(max(0, size - _MAX_METADATA))
            tail = stream.read(_MAX_METADATA)
            weights = _weights_from_gcode(tail)
            if weights is not None:
                return weights
            stream.seek(0)
            return _weights_from_gcode_stream(stream)
    except OSError:
        return None


def _same_weight_vector(left: dict, right: dict) -> bool:
    normalized_left = {int(key): float(value) for key, value in left.items()}
    normalized_right = {int(key): float(value) for key, value in right.items()}
    if set(normalized_left) != set(normalized_right):
        return False
    for key, value in normalized_left.items():
        other = normalized_right[key]
        if abs(value - other) > max(0.01, value * 0.0001):
            return False
    return True


def enrich_bambu_estimate_from_slice_cache(report, estimate):
    """Recover a layer curve from plugin-owned G-code when printer FTP no longer has it."""
    if not isinstance(estimate, dict) or estimate.get("layer_weights"):
        return estimate
    weights = {
        int(key): float(value)
        for key, value in (estimate.get("weights") or {}).items()
    }
    total_layers = _bambu_int(report.get("total_layer_num"))
    if not weights or total_layers is None or total_layers <= 0:
        return estimate
    try:
        with open(_SLICE_INDEX_FILE, encoding="utf-8") as handle:
            index = json.load(handle)
    except (OSError, ValueError):
        return estimate
    if not isinstance(index, dict):
        return estimate
    cache_root = os.path.realpath(_SLICE_CACHE_DIR)
    candidates = []
    for source_key, item in reversed(list(index.items())):
        path = item.get("path") if isinstance(item, dict) else None
        if not isinstance(path, str):
            continue
        resolved = os.path.realpath(path)
        try:
            inside_cache = os.path.commonpath([cache_root, resolved]) == cache_root
        except ValueError:
            inside_cache = False
        if not inside_cache or not os.path.isfile(resolved):
            continue
        try:
            size = os.path.getsize(resolved)
        except OSError:
            continue
        if size <= 0 or size > _MAX_GCODE:
            continue
        if _same_weight_vector(weights, _weights_from_gcode_path(resolved) or {}):
            candidates.append((source_key, resolved))
        if len(candidates) >= 4:
            break
    matches = []
    for source_key, path in candidates:
        try:
            with open(path, "rb") as stream:
                curves = _layer_weights_from_gcode_stream(stream, weights)
        except OSError:
            continue
        if curves and max(len(curve) for curve in curves.values()) == total_layers:
            matches.append((source_key, curves))
    if len(matches) != 1:
        return estimate
    source_key, curves = matches[0]
    return {**estimate, "layer_weights": curves, "layer_source_key": source_key}


def _safe_zip_info(info: zipfile.ZipInfo, limit: int) -> bool:
    uncompressed = int(info.file_size)
    compressed = int(info.compress_size)
    if uncompressed < 0 or uncompressed > limit:
        return False
    if uncompressed and (compressed <= 0 or uncompressed > compressed * _MAX_RATIO):
        return False
    return True


def _normal_name(name: str) -> str:
    candidate = name.replace("\\", "/")
    if candidate.startswith("/") or any(part == ".." for part in candidate.split("/")):
        return ""
    normalized = posixpath.normpath(candidate)
    return "" if normalized in {"", "."} or normalized.startswith("../") else normalized


def _plate_number(path: str) -> int | None:
    match = re.fullmatch(r"metadata/plate_(\d+)\.gcode", _normal_name(path), re.IGNORECASE)
    return int(match.group(1)) if match else None


def _weights_from_slice_info(payload: bytes, plate_index: int) -> dict[int, float] | None:
    upper = payload.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return None
    for plate in root.findall(".//plate"):
        metadata = {
            item.get("key"): item.get("value")
            for item in plate.findall("metadata")
            if item.get("key")
        }
        try:
            current = int(metadata.get("index", ""))
        except (TypeError, ValueError):
            continue
        if current != plate_index:
            continue
        weights: dict[int, float] = {}
        for item in plate.findall("filament"):
            try:
                logical = int(item.get("id", "")) - 1
            except (TypeError, ValueError):
                continue
            if logical < 0:
                continue
            value = _finite_positive(item.get("used_g", ""))
            if value is not None:
                weights[logical] = value
        return weights or None
    return None


def parse_bambu_consumption_file(data: bytes, plate_path: str | None = None) -> dict | None:
    """Extract positive per-logical-filament slicer weights from G-code/3MF.

    A multi-plate 3MF requires ``plate_path``; no implicit plate 1 selection is
    made.  The function never treats printer telemetry as consumption evidence.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    payload = bytes(data)
    if not payload.startswith(b"PK\x03\x04"):
        if len(payload) > _MAX_GCODE:
            return None
        weights = _weights_from_gcode(payload)
        if not weights:
            return None
        result = {"source": "slicer_gcode", "weights": weights}
        layer_weights = _layer_weights_from_gcode(payload, weights)
        if layer_weights:
            result["layer_weights"] = layer_weights
        return result
    if len(payload) > _MAX_INPUT:
        return None

    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > 4096:
                return None
            names = [_normal_name(item.filename) for item in infos]
            if len(names) != len(set(names)) or "" in names:
                return None
            plates = [item for item in infos if _plate_number(item.filename) is not None]
            if not plates:
                return None
            requested = _normal_name(plate_path) if plate_path else None
            if requested is None and len(plates) != 1:
                return None
            selected = next(
                (item for item in plates if _normal_name(item.filename) == requested),
                plates[0] if requested is None else None,
            )
            if selected is None:
                return None
            metadata = next(
                (item for item in infos if _normal_name(item.filename).lower() == "metadata/slice_info.config"),
                None,
            )
            if metadata is not None and not _safe_zip_info(metadata, _MAX_METADATA):
                return None
            plate_index = _plate_number(selected.filename)
            if plate_index is None:
                return None
            metadata_bytes = archive.read(metadata) if metadata is not None else b""
            if b"<!DOCTYPE" in metadata_bytes.upper() or b"<!ENTITY" in metadata_bytes.upper():
                return None
            safe_gcode = _safe_zip_info(selected, _MAX_GCODE)
            weights = _weights_from_slice_info(metadata_bytes, plate_index)
            if weights is None:
                if not safe_gcode:
                    return None
                with archive.open(selected) as gcode_stream:
                    weights = _weights_from_gcode_stream(gcode_stream)
            if not weights:
                return None
            result = {
                "source": "slicer_3mf",
                "weights": weights,
                "plate_index": plate_index,
                "plate_path": _normal_name(selected.filename),
            }
            if safe_gcode:
                with archive.open(selected) as gcode_stream:
                    layer_weights = _layer_weights_from_gcode_stream(gcode_stream, weights)
                if layer_weights:
                    result["layer_weights"] = layer_weights
            return result
    except (OSError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile):
        return None


_BAMBU_STATUS_FIELDS = frozenset({
    "gcode_state", "print_error", "mc_percent", "mc_remaining_time", "layer_num",
    "total_layer_num", "subtask_name", "gcode_file", "task_id", "subtask_id",
    "nozzle_temper", "nozzle_target_temper", "bed_temper", "bed_target_temper",
    "chamber_temper", "wifi_signal", "ams", "vt_tray", "vir_slot", "ams_mapping",
})


def _bambu_status_update(report):
    """Device command acknowledgements must not renew the telemetry deadline."""
    return isinstance(report, dict) and not _BAMBU_STATUS_FIELDS.isdisjoint(report)


def _bambu_full_status(report):
    return report.get("command") == "push_status" and report.get("msg", 0) == 0


def _bambu_legacy_full_status(report):
    return report.get("command") is None and "msg" not in report and bool(report.get("gcode_state"))


def _bambu_slot_records(records):
    return isinstance(records, list) and all(
        isinstance(item, dict) and _bambu_int(item.get("id"), -1) >= 0
        for item in records
    )


def _bambu_ams_inventory(report):
    ams = report.get("ams")
    units = ams.get("ams") if isinstance(ams, dict) else None
    return _bambu_slot_records(units) and all(_bambu_slot_records(unit.get("tray")) for unit in units)


def _bambu_feed_ready(report):
    if "_fh_feed_ready" in report:
        return report["_fh_feed_ready"] is True
    return (_bambu_full_status(report) or _bambu_legacy_full_status(report)) and _bambu_ams_inventory(report)


def _merge_bambu_report_fields(previous, update):
    result = dict(previous)
    for key, value in update.items():
        old = result.get(key)
        if isinstance(old, dict) and isinstance(value, dict):
            result[key] = _merge_bambu_report_fields(old, value)
        elif (isinstance(old, list) and isinstance(value, list)
              and all(isinstance(item, dict) and "id" in item for item in old + value)):
            indexed = {str(item["id"]): item for item in old}
            for item in value:
                item_key = str(item["id"])
                indexed[item_key] = _merge_bambu_report_fields(indexed.get(item_key, {}), item)
            result[key] = list(indexed.values())
        else:
            result[key] = value
    return result


def _merge_bambu_report(previous, update):
    """Accumulate one session's printer status and retain explicit topology evidence."""
    ready = _bambu_feed_ready(previous)
    if (update.get("gcode_state") in ("PREPARE", "RUNNING")
            and previous.get("gcode_state") in ("FINISH", "FAILED", "IDLE")):
        previous = {key: value for key, value in previous.items() if key in ("ams", "vt_tray", "vir_slot")}
    if any(update.get(field) and previous.get(field) and update[field] != previous[field]
           for field in ("task_id", "subtask_id", "gcode_file", "subtask_name")):
        previous = {key: value for key, value in previous.items() if key != "ams_mapping"}

    packet = {key: value for key, value in update.items() if key != "_fh_feed_ready"}
    for key, expected in (("ams", dict), ("vt_tray", dict), ("vir_slot", list)):
        if key in packet and not isinstance(packet[key], expected):
            packet.pop(key)
    if "ams" in packet and "ams" in packet["ams"]:
        ams = dict(packet["ams"])
        if not _bambu_slot_records(ams["ams"]):
            ams.pop("ams")
        else:
            ams["ams"] = [
                {key: value for key, value in unit.items() if key != "tray" or _bambu_slot_records(value)}
                for unit in ams["ams"]
            ]
        packet["ams"] = ams

    result = _merge_bambu_report_fields(previous, packet)
    explicit_full = _bambu_full_status(packet)
    full_inventory = (explicit_full or not ready and _bambu_legacy_full_status(packet)) and _bambu_ams_inventory(packet)
    if full_inventory:
        result["ams"] = packet["ams"]
        ready = True
    if full_inventory or explicit_full:
        for key, alternate in (("vt_tray", "vir_slot"), ("vir_slot", "vt_tray")):
            if key in packet:
                result[key] = packet[key]
                if alternate not in packet:
                    result.pop(alternate, None)
    result["_fh_feed_ready"] = ready
    return result


class _BambuStreamLifecycle:
    def __init__(self, runtime, stop):
        self.runtime = runtime
        self.stop = stop

    def authorize_external_operation(self, generation):
        self.runtime.authorize_external_operation(generation)
        if self.stop.is_set():
            raise PluginLifecycleStopped("Bambu stream binding has stopped")


def _bambu_job_key(report):
    identifiers = [str(report.get(key) or "") for key in ("task_id", "subtask_id", "project_id")]
    keys = ("gcode_file",) if any(value not in {"", "0"} for value in identifiers) else (
        "gcode_file", "subtask_name"
    )
    fields = identifiers + [str(report.get(key) or "") for key in keys]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _bambu_file_candidates(report):
    candidates = set()
    for field in ("gcode_file", "subtask_name"):
        value = report.get(field)
        if not isinstance(value, str) or len(value) > 500:
            continue
        value = value.replace("\\", "/")
        if any(ord(char) < 32 for char in value) or ":" in value:
            continue
        if any(part == ".." for part in value.split("/")):
            continue
        if value.lower().startswith("metadata/"):
            continue
        name = posixpath.basename(value)
        if not name:
            continue
        if name.lower().endswith((".3mf", ".gcode")):
            candidates.add(name)
        else:
            candidates.update((name + ".3mf", name + ".gcode.3mf", name + ".gcode"))
    return candidates


_BAMBU_FTP_CLASS = None


def _bambu_ftp_class():
    """ftplib loads only when a Bambu LAN file read needs it."""
    global _BAMBU_FTP_CLASS
    if _BAMBU_FTP_CLASS is None:
        import ftplib

        class _BambuReadOnlyFTP(ftplib.FTP_TLS):
            """Implicit LAN TLS; data connections remain pinned to the control peer."""

            def putcmd(self, line):
                ensure_worker_generation_active()
                return super().putcmd(line)

            def ntransfercmd(self, cmd, rest=None):
                ensure_worker_generation_active()
                connection, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
                try:
                    if self._prot_p:
                        ensure_worker_generation_active()
                        connection = self.context.wrap_socket(
                            connection, server_hostname=self.host, session=self.sock.session
                        )
                        # A resumed session continues the control connection
                        # that was already checked; a new one has to show the
                        # same certificate.
                        if not connection.session_reused and (
                            connection.getpeercert(True) != self.sock.getpeercert(True)
                        ):
                            raise BambuCertificateRejected(
                                "Bambu data connection changed certificate"
                            )
                    return connection, size
                except Exception:
                    connection.close()
                    raise

        _BAMBU_FTP_CLASS = _BambuReadOnlyFTP
    return _BAMBU_FTP_CLASS


def read_bambu_consumption_file(config, report):
    """Read a uniquely named current artifact, never the newest file on storage."""
    import ftplib

    candidates = _bambu_file_candidates(report)
    if not candidates:
        return None
    family, socktype, proto, address = _resolved_bambu_address(config.get("host") or "")
    ftp = _bambu_ftp_class()(
        context=_bambu_tls_context(False, ssl.TLSVersion.TLSv1_2), timeout=5
    )
    ftp.host = address[0]
    deadline = time.monotonic() + 30
    try:
        with external_operation():
            ftp.sock = _open_bambu_tls(
                (family, socktype, proto, (ftp.host, BAMBU_FTPS_PORT) + tuple(address[2:])),
                5,
                config,
                ssl.TLSVersion.TLSv1_2,
            )
            # Data connections continue the session of this control connection.
            ftp.context = ftp.sock.context
            ftp.af = ftp.sock.family
            ftp.file = ftp.sock.makefile("r", encoding=ftp.encoding)
            ftp.welcome = ftp.getresp()
            ftp.login("bblp", config.get("access_code") or "")
            _remember_bambu_certificate(config, ftp.sock)
            ftp.prot_p()
            matches = set()
            for directory in ("/", "/cache", "/model"):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Bambu file lookup timed out")
                lines = []

                def append_name(line):
                    if len(lines) >= 4096 or time.monotonic() >= deadline:
                        raise ValueError("Bambu file listing exceeds limit")
                    lines.append(line)

                try:
                    ftp.retrlines("NLST " + directory, append_name)
                except ftplib.error_perm:
                    continue
                for name in lines:
                    basename = posixpath.basename(name)
                    if basename in candidates and not any(ord(c) < 32 for c in name):
                        matches.add(posixpath.join(directory, basename))
            if len(matches) != 1:
                return None
            path = next(iter(matches))
            ftp.voidcmd("TYPE I")
            size = ftp.size(path)
            if size is None or size <= 0 or size > _MAX_INPUT:
                return None
            data = bytearray()

            def receive(chunk):
                ensure_worker_generation_active()
                if len(data) + len(chunk) > _MAX_INPUT or time.monotonic() >= deadline:
                    raise ValueError("Bambu artifact exceeds transfer limit")
                data.extend(chunk)

            ftp.retrbinary("RETR " + path, receive, blocksize=65536)
            if len(data) != size or ftp.size(path) != size:
                return None
        plate_path = str(report.get("gcode_file") or "")
        if _plate_number(plate_path) is None:
            index = _bambu_int(report.get("plate_idx"))
            plate_path = "Metadata/plate_%d.gcode" % index if index and index > 0 else None
        result = parse_bambu_consumption_file(data, plate_path)
        if result is not None:
            result["sha256"] = hashlib.sha256(data).hexdigest()
        return result
    finally:
        ftp.close()


def _bambu_usage_routes(desired):
    result = {}
    for slot in desired.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        spool = slot.get("spool")
        proof = slot_route_proof(slot)
        index = slot.get("index")
        if (isinstance(spool, dict) and isinstance(spool.get("id"), int)
                and isinstance(index, int) and isinstance(proof, str) and proof):
            result[index] = {
                "slot_index": index, "spool_id": spool["id"],
                "usage_route_proof": proof, "evidence": "route_proof",
                "initial_weight_g": spool.get("initial_weight_g"),
            }
    return result


def _bambu_progress(report):
    if report.get("gcode_state") == "FINISH":
        return 1.0
    percent = _bambu_number(report, "mc_percent")
    return min(max(percent / 100, 0), 1) if percent is not None else None


def _bambu_usage_counters(report, routes, estimate, issues=None):
    """Return comparable per-slot estimates with a source and physical identity.

    ``issues`` collects why a part of the job cannot be counted, so a print
    that charged nothing can say so instead of looking like a silent success.
    Where the slicer's figure is known, the issue carries what the job has used
    so far under ``counter``.
    """
    if issues is None:
        issues = []
    feed = parse_bambu_feed(report) or {}
    slots = {item["index"]: item for item in feed.get("slots") or []}
    progress = _bambu_progress(report)
    weights = (estimate or {}).get("weights") or {}
    layer_weights = (estimate or {}).get("layer_weights") or {}
    current_layer = _bambu_int(report.get("layer_num"))
    state = str(report.get("gcode_state") or "").upper()
    finished = state == "FINISH"
    # Heating and levelling move the percentage, but no filament yet. A printer
    # that never names its layers says 0 of 0 and is counted by percentage.
    before_first_layer = current_layer == 0 and (
        state == "PREPARE" or (_bambu_int(report.get("total_layer_num")) or 0) > 0
    )
    mapping = report.get("ams_mapping")
    totals = {}
    unclaimed = {}
    if routes and not weights:
        issues.append({"reason": "print_file_unavailable"})
    if weights and (progress is not None or current_layer is not None):
        for logical, weight in weights.items():
            logical = int(logical)
            index = None
            if isinstance(mapping, list) and logical < len(mapping):
                flat = _bambu_int(mapping[logical])
                # Bambu's task mapping uses flat 16..23 for HT units 128..135.
                if flat is not None:
                    index = BAMBU_WIDE_UNIT_BASE + flat - 16 if 16 <= flat < 24 else flat
                    if flat == -1 and len(weights) == 1 and feed.get("active_index") in {254, 255}:
                        index = feed["active_index"]
            elif len(weights) == 1:
                index = feed.get("active_index")
            if _finite_positive(weight) is None:
                continue
            curve = layer_weights.get(str(logical), layer_weights.get(logical))
            layer_point = None
            if isinstance(curve, list) and curve and (current_layer or finished):
                # Zero is an answer: this colour has not been printed yet.
                layer_point = float(
                    weight if finished
                    else curve[min(max(current_layer, 1), len(curve)) - 1]
                )
            elif isinstance(curve, list) and curve and before_first_layer:
                layer_point = 0.0
            if index not in routes:
                known = isinstance(index, int) and index >= 0
                reason = "slot_mapping_missing" if routes else "no_spool_assigned"
                issue = unclaimed.setdefault(index if known else None, {
                    "reason": "slot_without_spool" if known else reason,
                    **({"slot_index": index} if known else {}),
                    "counter": 0.0,
                })
                if layer_point is not None:
                    issue["counter"] += layer_point
                elif progress is not None:
                    issue["counter"] += float(weight) * progress
            else:
                entry = totals.setdefault(index, {
                    "counter": 0.0,
                    "total": 0.0,
                    "all_layer_based": True,
                })
                if layer_point is not None:
                    entry["counter"] += layer_point
                elif progress is not None:
                    entry["counter"] += float(weight) * progress
                    entry["all_layer_based"] = False
                else:
                    totals.pop(index, None)
                    continue
                entry["total"] += float(weight)
    issues.extend(unclaimed.values())
    if not routes and not unclaimed:
        issues.append({"reason": "no_spool_assigned"})
    result = {}
    for index, route in routes.items():
        slot = slots.get(index) or {}
        if slot.get("present") is False:
            continue
        identity = slot.get("provider_uid")
        if index in totals:
            total = totals[index]
            result[index] = {
                "counter": total["counter"],
                "source": "slicer_gcode" if total["all_layer_based"] else "slicer_progress",
                "identity": identity,
                "scale": [estimate.get("sha256"), total["total"]],
            }
        else:
            remaining = slot.get("remaining_g")
            if remaining is None:
                percent = slot.get("remaining_pct")
                capacity = _finite_positive(slot.get("reported_capacity_g"))
                if percent is not None and 0 <= percent <= 100 and capacity is not None:
                    remaining = capacity * percent / 100
            reading = _bambu_bits((report.get("ams") or {}).get("tray_reading_bits"))
            if (not reading and identity and remaining is not None
                    and math.isfinite(remaining) and remaining >= 0):
                result[index] = {
                    "counter": -remaining, "source": "ams_remaining",
                    "identity": identity, "scale": slot.get("reported_capacity_g"),
                }
    return result


def _bambu_usage_place(before, point):
    """Where in the job a slot's stretch lies: ``(axis, from, to)``.

    A slicer figure is a share of what the job takes from the slot, by the layer
    or by the printer's percentage; a sensor reading is what is left on the
    spool. Each grows as the job goes on. The place is what the printer showed,
    not where these books stand: another helper of the printer compares it with
    its own, and one that began later has books of another history.
    """
    if point["source"] == "ams_remaining":
        return "slot_left_g", float(before["counter"]), float(point["counter"])
    total = float(point["scale"][1])
    axis = "slot_share" if point["source"] == "slicer_gcode" else "slot_progress"
    begin, end = (item.get("shown", item["counter"]) for item in (before, point))
    return axis, begin / total, end / total


def _bambu_keep_gap_safe_baselines(tracker):
    """After an interval nobody watched, keep the baselines that cannot count twice.

    A slicer figure is a position in the job's own file: the same file, spool
    route and tag later in the job are further along one curve, so the missed
    interval is charged once when observation returns. A remaining-weight
    reading is a sensor value anything may have changed meanwhile, so it
    starts from a new baseline.
    """
    tracker["previous"] = {
        index: point for index, point in (tracker.get("previous") or {}).items()
        if isinstance(point, dict)
        and point.get("source") in {"slicer_progress", "slicer_gcode"}
    }


def _bambu_unclaimed(tracker, issues, counters):
    """Add up what each slot fed while no spool could be charged for it.

    A slot's figure is what the whole job has used of it. The part a spool was
    charged for before is left out: the count goes on from its last reading.
    """
    unclaimed = tracker.setdefault("unclaimed", {})
    points = {
        index: float(point["counter"]) for index, point in counters.items()
        if point["source"] != "ams_remaining"
    }
    named = set()
    for issue in issues:
        counter = issue.pop("counter", None)
        if counter is None:
            continue
        index = issue.get("slot_index")
        key = str(index)
        named.add(key)
        if index is None:
            # Not a slot: the same filament is told under its slot once known.
            unclaimed[key] = {"issue": dict(issue), "used_weight_g": counter}
            continue
        entry = unclaimed.setdefault(key, {"issue": dict(issue), "used_weight_g": 0.0})
        base = entry.get("counter")
        if base is None:
            before = tracker["previous"].get(key)
            if before is not None and before.get("source") != "ams_remaining":
                base = float(before.get("shown", before["counter"]))
            else:
                base = counter if index in (tracker.get("charged") or []) else 0.0
        entry["used_weight_g"] += max(counter - base, 0.0)
        entry["counter"] = max(counter, base)
    for key in [key for key in unclaimed if key not in named]:
        if key == "None":
            del unclaimed[key]
            continue
        # A spool was chosen: it is charged from this reading on, so what the
        # slot fed since the last one still belongs here.
        entry = unclaimed[key]
        base, entry["counter"] = entry.get("counter"), None
        if base is not None and int(key) in points:
            entry["used_weight_g"] += max(points[int(key)] - base, 0.0)


def _bambu_skipped_usage(tracker):
    """Why this job, or some of its slots, went uncounted; empty when all was counted."""
    charged = set(tracker.get("charged") or [])
    result = [
        {**entry["issue"], "used_weight_g": round(entry["used_weight_g"], 3)}
        for entry in (tracker.get("unclaimed") or {}).values()
        if entry["used_weight_g"] >= 0.001
    ]
    named = {(entry["reason"], entry.get("slot_index")) for entry in result}
    for issue in tracker.get("issues") or []:
        slot = issue.get("slot_index")
        if slot in charged or (slot is None and charged):
            continue
        if (issue["reason"], slot) not in named:
            named.add((issue["reason"], slot))
            result.append(issue)
    return result[:16]


def capture_bambu_usage(state, report, desired, estimate, observed_at):
    """Persistable deltas start at the observed spool binding, including late binds."""
    status = str(report.get("gcode_state") or "").upper()
    active = status in {"RUNNING", "PAUSE", "PREPARE"}
    terminal = status in {"FINISH", "FAILED"}
    key = _bambu_job_key(report)
    progress = _bambu_progress(report)
    tracker = state.get("tracker")
    new_run = (tracker is None or tracker.get("key") != key
               or (active and (tracker.get("terminal") or tracker.get("inactive")))
               or (active and progress is not None and tracker.get("progress") is not None
                   and progress + 0.02 < tracker["progress"]))
    events = []

    def emit(current, *, outcome=None, reason="periodic"):
        pending = current.get("pending") or {}
        if not pending and outcome is None:
            return
        sequence = current["segment_sequence"]
        events.append({
            "contract_version": 2,
            "event_id": current["job_id"] + ":%d" % sequence,
            "job_id": current["job_id"], "segment_sequence": sequence,
            "event_type": "terminal" if outcome is not None else "checkpoint",
            "reasons": ["terminal" if outcome is not None else reason],
            "started_at": current["started_at"], "observed_at": observed_at,
            "file_name": current.get("file_name"),
            "items": list(pending.values()),
            **({"outcome": outcome} if outcome is not None else {}),
        })
        skipped = _bambu_skipped_usage(current) if outcome is not None else []
        if skipped:
            events[-1]["skipped"] = skipped
        current["pending"] = {}
        current["segment_sequence"] += 1
        current["last_emit"] = observed_at

    if not active and not terminal:
        if tracker is not None:
            emit(tracker, reason="disconnect")
            tracker["previous"] = {}
            tracker["inactive"] = True
        return events
    if new_run:
        if tracker is not None and not tracker.get("terminal"):
            emit(tracker, reason="disconnect")
        tracker = {
            "key": key, "job_id": "bambu:" + uuid.uuid4().hex,
            "file_name": str(report.get("subtask_name") or report.get("gcode_file") or "")[:500],
            "started_at": observed_at, "last_emit": observed_at,
            "segment_sequence": 1, "previous": {}, "pending": {},
            "terminal": terminal,
        }
        state["tracker"] = tracker
    if tracker.get("terminal"):
        return events
    if isinstance(report.get("ams_mapping"), list):
        tracker["ams_mapping"] = report["ams_mapping"]
    elif tracker.get("ams_mapping") is not None:
        report = {**report, "ams_mapping": tracker["ams_mapping"]}
    routes = _bambu_usage_routes(desired)
    issues = []
    counters = _bambu_usage_counters(report, routes, estimate, issues)
    if state.get("file_permission_denied"):
        for issue in issues:
            if issue["reason"] == "print_file_unavailable":
                issue["reason"] = "print_file_access_denied"
    previous = tracker["previous"]
    proofs = {route["usage_route_proof"] for route in routes.values()}
    tag_bindings = {
        proof: identity for proof, identity in state.get("tag_bindings", {}).items()
        if proof in proofs
    }
    state["tag_bindings"] = tag_bindings
    current = {}
    for index, counter in counters.items():
        route = dict(routes[index])
        route.pop("initial_weight_g", None)
        proof = route["usage_route_proof"]
        identity = counter.get("identity")
        if identity is not None:
            bound = tag_bindings.setdefault(proof, identity)
            if bound != identity:
                # A replacement physical tag cannot inherit the old desired
                # spool merely because it occupies the same printer slot.
                issues.append({
                    "reason": "tag_mismatch", "slot_index": index,
                    **({"counter": counter["counter"]}
                       if counter["source"] != "ams_remaining" else {}),
                })
                continue
        point = {
            **counter, "shown": counter["counter"], "route": route, "observed_at": observed_at,
        }
        before = previous.get(str(index))
        remaps = tracker.setdefault("counter_remaps", {})
        remap = remaps.get(str(index))
        if (remap is not None and remap.get("source") == point["source"]
                and remap.get("scale") == point.get("scale")):
            raw_start = float(remap["raw_start"])
            adjusted_start = float(remap["adjusted_start"])
            total = float(remap["total"])
            raw = max(raw_start, float(point["counter"]))
            if total > raw_start:
                point["counter"] = min(total, adjusted_start + (
                    (raw - raw_start) * (total - adjusted_start) / (total - raw_start)
                ))
            else:
                point["counter"] = max(adjusted_start, raw)
        same_slicer_job = (
            before is not None
            and before.get("source") in {"slicer_progress", "slicer_gcode"}
            and point.get("source") in {"slicer_progress", "slicer_gcode"}
            and before.get("scale") == point.get("scale")
        )
        if same_slicer_job and before["counter"] == 0:
            # Nothing used is nothing by either way of counting.
            before = {**before, "source": point["source"], "shown": 0.0}
        if same_slicer_job and before["source"] != point["source"]:
            raw = float(counter["counter"])
            total = float(point["scale"][1])
            if raw >= total:
                # Both ways of counting end at the job's total. Nothing is left
                # to spread over later readings, so what remains is charged now
                # instead of being lost with the last observation of the job.
                point["source"] = before["source"]
            else:
                remaps[str(index)] = {
                    "source": point["source"],
                    "scale": point["scale"],
                    "raw_start": raw,
                    "adjusted_start": float(before["counter"]),
                    "total": total,
                }
                point["counter"] = float(before["counter"])
        elif before is not None and (
            before.get("route") != route
            or before.get("identity") != point.get("identity")
            or before.get("scale") != point.get("scale")
        ):
            remaps.pop(str(index), None)
        current[str(index)] = point
        if (before is None or before["route"] != route
                or before["source"] != point["source"]
                or before.get("identity") != point.get("identity")
                or before.get("scale") != point.get("scale")):
            continue
        delta = point["counter"] - before["counter"]
        if delta <= 0 or not math.isfinite(delta):
            if point["source"] == "ams_remaining" and delta < 0:
                # A sensor rebound must not charge the same decrease again.
                # A new tag, route or calibrated capacity has its own baseline.
                point["counter"] = before["counter"]
            continue
        pending_key = str(route["spool_id"])
        pending = tracker["pending"].get(pending_key)
        axis, begin, end = _bambu_usage_place(before, point)
        if end <= begin:
            # Less than a number of this size can tell: rounding, not filament.
            continue
        if pending is not None and (
            pending["estimate_source"] != point["source"] or pending["slot_index"] != index
            or pending["usage_route_proof"] != proof
            # A stretch says where it begins and ends, so it has no holes.
            or pending.get("position_axis") != axis or pending.get("position_to") != begin
        ):
            emit(tracker, reason="slot_change")
            pending = None
        if pending is None:
            pending = {
                **route, "used_weight_g": 0.0, "consumption_kind": "estimated",
                "estimate_source": point["source"],
                "usage_started_at": before["observed_at"],
                "position_axis": axis, "position_from": begin,
            }
            tracker["pending"][pending_key] = pending
        pending["used_weight_g"] += delta
        pending["usage_ended_at"], pending["position_to"] = observed_at, end
        if index not in tracker.setdefault("charged", []):
            tracker["charged"].append(index)
    _bambu_unclaimed(tracker, issues, counters)
    tracker["issues"] = issues
    tracker["previous"] = current
    tracker["progress"] = progress
    elapsed = (datetime.datetime.fromisoformat(observed_at)
               - datetime.datetime.fromisoformat(tracker["last_emit"])).total_seconds()
    if terminal:
        emit(tracker, outcome="completed" if status == "FINISH" else "failed")
        tracker["terminal"] = True
    elif elapsed >= 300 or status == "PAUSE":
        emit(tracker, reason="paused" if status == "PAUSE" else "periodic")
    return events


def _bambu_stream_key(config):
    return hashlib.sha256(json.dumps([
        config.get("host"), config.get("serial"), config.get("access_code"),
        config.get("bridge_token"), config.get("physical_printer_id"),
        config.get("material_system_id"),
    ]).encode()).hexdigest()


def _buffer_bambu_usage_report(stream, report, observed_at):
    """Keep accounting transitions until the journal has accepted them."""
    feed = parse_bambu_feed(report) or {}
    signature = json.dumps([
        _bambu_job_key(report), report.get("gcode_state"), _bambu_progress(report),
        report.get("ams_mapping"),
        [{name: slot.get(name) for name in (
            "index", "present", "provider_uid", "remaining_g", "remaining_pct",
            "reported_capacity_g",
        )} for slot in feed.get("slots", [])],
    ], sort_keys=True)
    if signature == stream.get("usage_signature") and not stream.get("usage_gap_pending"):
        return
    stream["usage_signature"] = signature
    pending = stream.setdefault("usage_reports", [])
    observation = {"report": json.loads(json.dumps(report)), "observed_at": observed_at}
    if stream.pop("usage_gap_pending", False):
        observation["report"]["_fh_observation_gap"] = True
    if len(pending) >= 256:
        # Do not infer consumption across a lost observation interval. Already
        # journaled deltas remain intact, and the newest point starts a baseline.
        pending.clear()
        observation["report"]["_fh_observation_gap"] = True
    pending.append(observation)


# How many refused reports the books keep for a problem report.
USAGE_REFUSED_LIMIT = 32


def _usage_batch_now(batch):
    """A batch as it is sent: with this computer's time, which the site checks.

    The site compares the times of this plugin's reports with another helper's.
    """
    return dict(batch, sent_at=datetime.datetime.now(datetime.timezone.utc).isoformat())


def _bridge_expected_sequence(status, body):
    """The batch number the server expects next, when it refused ours for its number.

    Books that were lost or started again number their batches from an old
    point, and the server would refuse them for ever. Every event carries its
    own identity, so going on from the server's number counts nothing twice.
    """
    if status != 409:
        return None
    answer = _decode_json_object(body)
    detail = answer.get("detail") if answer else None
    if not isinstance(detail, dict) or detail.get("code") not in {
        "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER",
        "ERR_PRINTER_BRIDGE_BATCH_CONFLICT",
    }:
        return None
    params = detail.get("params")
    expected = params.get("expected_sequence") if isinstance(params, dict) else None
    return expected if type(expected) is int and expected > 0 else None


def _set_aside_refused_usage(books, body):
    """The books without the one event the site will never take, or None.

    What was refused stays in the books for a problem report. Only what waited
    behind it goes on.
    """
    pending = books["outbox"]
    refused = refused_usage_event(_decode_json_object(body), pending["events"])
    if refused is None:
        return None
    index, reason = refused
    events = pending["events"]
    left = events[:index] + events[index + 1:]
    fh_log("usage report set aside: %s" % reason)
    return dict(
        books,
        outbox=dict(pending, events=left) if left else None,
        refused=(books.get("refused") or [])[1 - USAGE_REFUSED_LIMIT:]
        + [{"reason": reason, "event": events[index]}],
    )


class BambuBridgeRuntime:
    """One bounded daemon serializes all configured local Bambu observations."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._restart_requested = False
        self._generation = 0
        self._last_snapshot_digest = {}
        self._last_snapshot_at = {}
        self._last_heartbeat_at = {}
        self._heartbeat_retry_at = {}
        self._lan_unreachable = set()
        self._reported_unreachable = set()
        self._failure_count = {}
        self._retry_at = {}
        self._usage_states = {}
        self._usage_retry_at = {}
        self._usage_log_at = {}
        self._streams = {}

    def _stream_observation(self, config):
        key = _bambu_stream_key(config)
        stream = self._streams.get(key)
        if stream is None or not stream["thread"].is_alive():
            generation = self._generation
            stream = {
                "ready": threading.Event(), "lock": threading.Lock(),
                "stop": threading.Event(),
                # Set when the person acts on a printer: connect now.
                "retry": threading.Event(),
                "binding": (config.get("physical_printer_id"), config.get("material_system_id")),
            }

            def receive(serial, report):
                with stream["lock"]:
                    merged = stream.get("report") or {}
                    # Snapshot packets replace nested feed state; partial MQTT
                    # updates merge fields and slots by their provider IDs.
                    stream["report"] = _merge_bambu_report(merged, report)
                    _buffer_bambu_usage_report(
                        stream, stream["report"],
                        datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    )
                    stream["serial"] = serial
                    stream["at"] = time.monotonic()
                    stream["live"] = True
                    stream["ready"].set()

            def run():
                failures = denied = 0
                with bind_lifecycle_generation(_BambuStreamLifecycle(self, stream["stop"]), generation):
                    while not self._stop.is_set() and not stream["stop"].is_set():
                        try:
                            try:
                                read_bambu_lan_snapshot(config, timeout=3600, on_report=receive)
                            finally:
                                with stream["lock"]:
                                    stream.pop("report", None)
                                    stream.pop("serial", None)
                                    stream.pop("at", None)
                                    stream.pop("usage_signature", None)
                                    stream["usage_gap_pending"] = True
                                    stream["ready"].clear()
                        except Exception as exc:
                            if self._stop.is_set() or stream["stop"].is_set():
                                break
                            with stream["lock"]:
                                was_live = stream.pop("live", False)
                            if was_live:
                                failures = denied = 0
                            failures += 1
                            denied = denied + 1 if bambu_host_denied(exc) else 0
                            # One line per cause: an offline printer retries
                            # every minute and would fill the log.
                            log_key = ("bambu-stream", id(stream))
                            if was_live:
                                forget_logged_state(log_key)
                            cause = failure_text(exc)
                            marker = (
                                "bambu_lan_host_permission" if denied
                                else "bambu_lan_auth_rejected"
                                if isinstance(exc, PermissionError) else ""
                            )
                            if fh_log_change(
                                log_key, (cause, marker),
                                "Bambu LAN stream reconnecting: %s" % cause,
                            ) and marker:
                                fh_log(marker)
                            deadline = time.monotonic() + bambu_stream_retry_wait(denied, failures)
                            while (
                                time.monotonic() < deadline
                                and not self._stop.is_set()
                                and not stream["stop"].is_set()
                                and not stream["retry"].is_set()
                            ):
                                if self._stop.wait(min(1.0, max(0.0, deadline - time.monotonic()))):
                                    break
                            if stream["retry"].is_set():
                                stream["retry"].clear()
                                failures = denied = 0

            stream["thread"] = threading.Thread(target=run, name="filamenthub-bambu-lan", daemon=True)
            self._streams[key] = stream
            if not start_audited_thread(stream["thread"], "Bambu LAN stream"):
                self._streams.pop(key, None)
                raise TimeoutError("Bambu LAN stream is unavailable")
        deadline = time.monotonic() + BAMBU_MQTT_TIMEOUT
        while not stream["ready"].wait(0.1):
            if self._stop.is_set() or stream["stop"].is_set():
                raise PluginLifecycleStopped("Bambu stream observation stopped")
            if time.monotonic() >= deadline:
                break
        with stream["lock"]:
            if "report" not in stream or time.monotonic() - stream.get("at", 0) > 60:
                raise TimeoutError("Bambu LAN stream is unavailable")
            return stream["serial"], json.loads(json.dumps(stream["report"]))

    def _record_stream_usage(self, config, source_instance_id, report, observed_at,
                             stream_config=None):
        key = _bambu_stream_key(stream_config if stream_config is not None else config)
        stream = self._streams.get(key)
        if stream is None:
            return self._record_usage(config, source_instance_id, report, observed_at)
        with stream["lock"]:
            pending = list(stream.get("usage_reports", []))
        if not pending:
            return self._record_usage(config, source_instance_id, report, observed_at)
        for observation in pending:
            if self._stop.is_set():
                return
            if self._record_usage(config, source_instance_id, **observation) is False:
                return
            with stream["lock"]:
                queue = stream["usage_reports"]
                if queue and queue[0] is observation:
                    queue.pop(0)

    def _log_usage_issue(self, binding, stage, detail):
        key = (binding, stage)
        now = time.monotonic()
        previous_detail, previous_at = self._usage_log_at.get(key, (None, 0))
        if detail != previous_detail or now - previous_at >= 300:
            self._usage_log_at[key] = (detail, now)
            fh_log("Bambu usage %s: %s" % (stage, detail))

    def _write_usage_journal(self, binding, path, state, *, stage="journal write"):
        try:
            write_json_atomic(path, state, mode=0o600)
        except OSError as exc:
            self._log_usage_issue(
                binding, stage,
                "%s errno=%s winerror=%s path_chars=%d" % (
                    type(exc).__name__, exc.errno, getattr(exc, "winerror", None),
                    len(_temporary_path(path)),
                ),
            )
            return False
        self._usage_log_at.pop((binding, stage), None)
        return True

    def _record_usage(self, config, source_instance_id, report, observed_at):
        if not config.get("bridge_token"):
            return False
        source_instance_id = _bridge_binding_source(config, source_instance_id)
        log_binding = (config["physical_printer_id"], config["material_system_id"])
        # The books are named for the printer card and this installation, not
        # for the bridge token: linking the printer again issues a new token,
        # while the server goes on numbering this connection's batches.
        binding = hashlib.sha256(json.dumps([
            *log_binding, source_instance_id,
        ]).encode()).hexdigest()
        usage_root = os.path.dirname(BAMBU_CONFIG_FILE)
        path = os.path.join(usage_root, "bambu_usage", binding + ".json")
        state = self._usage_states.get(binding)
        if state is None:
            # Books written before that were named with the token; the ones
            # of the current link are taken over with what they still owe.
            named_with_token = hashlib.sha256(json.dumps([
                *log_binding, source_instance_id, config["bridge_token"],
            ]).encode()).hexdigest()
            names = [binding, named_with_token]
            moved_from = config.get("moved_from")
            if (isinstance(moved_from, list) and len(moved_from) == 2
                    and all(type(value) is int for value in moved_from)):
                # The books of this connection from before its card was merged.
                names.append(hashlib.sha256(json.dumps([
                    *moved_from, source_instance_id,
                ]).encode()).hexdigest())
            # A host upgrade may move the bridge credentials to native storage.
            # Resume the same binding's journal there without resetting its sequence.
            roots = dict.fromkeys((usage_root, fallback_plugin_storage_dir(), PLUGIN_DIR))
            for journal in (
                os.path.join(root, "bambu_usage", name + ".json")
                for root in filter(None, roots)
                for name in names
            ):
                try:
                    if os.path.getsize(journal) > 8 * 1024 * 1024:
                        raise ValueError("Bambu usage journal exceeds limit")
                    with open(journal, encoding="utf-8") as handle:
                        state = json.load(handle)
                except FileNotFoundError:
                    continue
                if not isinstance(state, dict) or state.get("version") != 1:
                    raise ValueError("Invalid Bambu usage journal")
                break
            else:
                state = {"version": 1, "next_sequence": 1, "events": []}
        # A failed disk write must not advance the in-memory accounting baseline.
        state = json.loads(json.dumps(state))
        if report.get("_fh_observation_gap") and state.get("tracker") is not None:
            _bambu_keep_gap_safe_baselines(state["tracker"])
        key = _bambu_job_key(report)
        tracker = state.get("tracker")
        if not state.get("outbox") and not state["events"]:
            idle = report.get("gcode_state") not in {"PREPARE", "RUNNING", "PAUSE"}
            if idle and (tracker is None or (tracker.get("terminal") and tracker.get("key") == key)):
                self._usage_states[binding] = state
                return True
        if state.get("estimate_key") != key:
            state["estimate"] = None
            state["estimate_key"] = key
            # Permission can be restored while Orca is running. Keep the
            # retry deadline across jobs so a new job cannot spam prompts.
            if not state.get("file_permission_denied"):
                state["file_retry_at"] = 0
            state["layer_curve_retry_at"] = 0
        if (report.get("gcode_state") in {"RUNNING", "PAUSE", "FINISH", "FAILED"}
                and state.get("estimate") is None
                and time.time() >= state.get("file_retry_at", 0)):
            state["file_retry_at"] = time.time() + 600
            import ftplib

            try:
                state["estimate"] = read_bambu_consumption_file(config, report)
            except PermissionError:
                state["file_permission_denied"] = True
                self._log_usage_issue(log_binding, "printer artifact", "permission denied")
            except (OSError, ValueError, EOFError, ftplib.Error) as exc:
                self._log_usage_issue(log_binding, "printer artifact", type(exc).__name__)
            else:
                state.pop("file_permission_denied", None)
                if state["estimate"] is None:
                    detail = ("no usable matching file" if _bambu_file_candidates(report)
                              else "no usable file name in printer report")
                    self._log_usage_issue(log_binding, "printer artifact", detail)
                else:
                    self._usage_log_at.pop((log_binding, "printer artifact"), None)
            if state["estimate"] is None:
                # A job sent from this OrcaSlicer is still known from the slice
                # the plugin kept, whatever became of the printer's own file.
                state["estimate"] = bambu_estimate_from_sent_print(config, report)
        if (state.get("estimate") is not None
                and not state["estimate"].get("layer_weights")
                and time.time() >= state.get("layer_curve_retry_at", 0)):
            state["layer_curve_retry_at"] = time.time() + 600
            state["estimate"] = enrich_bambu_estimate_from_slice_cache(
                report, state["estimate"]
            )
        status, body = http_get_bridge_json("/printer-bridge/snapshot", config["bridge_token"])
        observation_accepted = False
        captured = []
        if status == 200:
            desired = json.loads(body.decode("utf-8"))
            if not isinstance(desired, dict):
                raise ValueError("Invalid Bambu desired snapshot")
            # Takes effect from the next reading; these books stay where they are.
            adopt_bambu_bridge_move(dict(config), desired)
            if len(state["events"]) < 512:
                captured = capture_bambu_usage(
                    state, report, desired, state.get("estimate"), observed_at
                )
                state["events"].extend(captured)
                observation_accepted = True
            else:
                fh_log("Bambu usage queue is full; draining before resuming observations")
        elif status == 401:
            invalidate_bambu_bridge_token(
                config.get("physical_printer_id"), config.get("bridge_token")
            )
            return False
        # An unavailable desired snapshot defers this observation. Keep the
        # last durable baseline; a changed route proof after reconnection starts
        # its own interval, while an unchanged assignment can resume accounting.
        if state.get("outbox") is None and state["events"]:
            events = state["events"][:32]
            state["events"] = state["events"][32:]
            state["outbox"] = {
                "material_system_id": config["material_system_id"],
                "provider": "bambu", "transport": "orca_plugin_lan",
                "source_instance_id": source_instance_id,
                "sequence": state["next_sequence"], "events": events,
            }
        if not self._write_usage_journal(log_binding, path, state):
            return False
        self._usage_states[binding] = state
        # Only once the books hold the job's end: a repeated observation after
        # a failed write must not repeat the notice.
        # And not where another helper is the one deducted: that one says it.
        if captured and not usage_on_standby(desired):
            notify_uncounted_prints(captured)
        pending = state.get("outbox")
        if pending is None or time.monotonic() < self._usage_retry_at.get(binding, 0):
            return observation_accepted
        status, body, retry_after = http_post_bridge_json(
            "/printer-bridge/usage-batches", config["bridge_token"], _usage_batch_now(pending)
        )
        if status == 200:
            ack = json.loads(body.decode("utf-8"))
            if ack.get("accepted") is True and ack.get("ack_sequence") == pending["sequence"]:
                committed = dict(state)
                committed["outbox"] = None
                committed["next_sequence"] = pending["sequence"] + 1
                if not self._write_usage_journal(log_binding, path, committed, stage="journal ack"):
                    return observation_accepted
                self._usage_states[binding] = committed
                self._usage_retry_at.pop(binding, None)
                return observation_accepted
        elif status == 401:
            invalidate_bambu_bridge_token(
                config.get("physical_printer_id"), config.get("bridge_token")
            )
            return False
        kept = _set_aside_refused_usage(state, body) if status in {404, 409, 422} else None
        if kept is not None:
            if self._write_usage_journal(log_binding, path, kept, stage="journal refusal"):
                self._usage_states[binding] = kept
            return observation_accepted
        expected = _bridge_expected_sequence(status, body)
        if expected is not None and expected > pending["sequence"]:
            renumbered = dict(state)
            renumbered["outbox"] = dict(pending, sequence=expected)
            renumbered["next_sequence"] = expected
            if self._write_usage_journal(
                log_binding, path, renumbered, stage="journal renumber"
            ):
                self._usage_states[binding] = renumbered
        self._usage_retry_at[binding] = time.monotonic() + max(60, retry_after or 0)
        fh_log("Bambu usage upload pending: HTTP %s" % status)
        return observation_accepted

    def _start_locked(self):
        for stream in self._streams.values():
            stream["stop"].set()
        self._streams = {}
        self._stop.clear()
        self._generation += 1
        generation = self._generation
        thread = threading.Thread(
            target=self._run,
            args=(generation,),
            name="filamenthub-bambu-bridge",
            daemon=True,
        )
        self._thread = thread if start_audited_thread(thread, "Bambu bridge") else None

    def authorize_external_operation(self, generation):
        """Linearize one observer I/O start against stop()."""
        with self._lock:
            if self._stop.is_set() or generation != self._generation:
                raise PluginLifecycleStopped(
                    "Bambu observer lifecycle generation has stopped"
                )

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    # A blocking LAN request can outlive Orca's short unload
                    # wait. Restart only after that generation retires; clearing
                    # its shared stop flag here would revive the old observer.
                    self._restart_requested = True
                return
            self._restart_requested = False
            if not background_threads_permitted():
                _DEFERRED_BACKGROUND.add("Bambu bridge")
                return
            self._start_locked()

    def stop(self, wait_timeout=0.25):
        """Stop observations promptly when Orca unloads the plugin."""
        with self._lock:
            thread = self._thread
            self._restart_requested = False
            self._stop.set()
            for stream in self._streams.values():
                stream["stop"].set()
            self._wake.set()
        if (
            thread is not None
            and thread is not threading.current_thread()
            and wait_timeout > 0
        ):
            thread.join(wait_timeout)

    def wake(self, person_acted=False):
        """Look now; after the person's own action also connect to waiting printers now."""
        if person_acted:
            for stream in list(self._streams.values()):
                stream["retry"].set()
        self.start()
        self._wake.set()

    def _retire_current_thread(self):
        current = threading.current_thread()
        with self._lock:
            if self._thread is current:
                self._thread = None
                if self._restart_requested:
                    self._restart_requested = False
                    self._start_locked()

    def _post_heartbeat(self, config, source_instance_id, reachable, capabilities=None):
        payload = {
            "material_system_id": config["material_system_id"],
            "provider": "bambu",
            "transport": "orca_plugin_lan",
            "source_instance_id": _bridge_binding_source(config, source_instance_id),
            "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "provider_reachable": reachable,
            "contact_interval_s": int(BAMBU_HEARTBEAT_SECONDS),
        }
        if capabilities is not None:
            payload["capabilities"] = capabilities
        return http_post_bridge_json(
            "/printer-bridge/heartbeat", config["bridge_token"], payload
        )

    def _heartbeat_printer_unreachable(self, config, source_instance_id, binding_key, now):
        """Keep the helper visible while its printer does not answer.

        Only the heartbeat is sent: no printer fact exists to report. Without a
        known source id nothing is sent, because the server cannot attribute it.
        """
        if (
            not isinstance(source_instance_id, str)
            or not 16 <= len(source_instance_id) <= 100
            or not config.get("bridge_token")
        ):
            return
        last = self._last_heartbeat_at.get(binding_key)
        if last is not None and now - last < BAMBU_HEARTBEAT_SECONDS:
            return
        if now < self._heartbeat_retry_at.get(binding_key, 0.0) or self._stop.is_set():
            return
        status, _, retry_after = self._post_heartbeat(
            config, source_instance_id, False
        )
        if self._stop.is_set():
            return
        if status == 200:
            self._last_heartbeat_at[binding_key] = now
            self._heartbeat_retry_at.pop(binding_key, None)
            self._reported_unreachable.add(binding_key)
        elif status == 401:
            invalidate_bambu_bridge_token(
                config["physical_printer_id"], config["bridge_token"]
            )
        else:
            self._heartbeat_retry_at[binding_key] = now + min(
                max(BAMBU_RETRY_INITIAL_SECONDS, retry_after or 0.0),
                BAMBU_RETRY_MAX_SECONDS,
            )
            fh_log("Bambu bridge heartbeat failed: HTTP %s" % status)

    def _run(self, generation=None):
        if generation is not None:
            with bind_lifecycle_generation(self, generation):
                return self._run_loop()
        return self._run_loop()

    def _run_loop(self):
        # A slicer update or workstation power recovery can start many plugin
        # instances at once. Spread their first automatic LAN read/upload over
        # two minutes so a fleet restart cannot become an origin request wave.
        # An explicit user action calls wake() and interrupts this delay.
        self._wake.wait(random.uniform(0.0, BAMBU_STARTUP_JITTER_SECONDS))
        self._wake.clear()
        if self._stop.is_set():
            self._retire_current_thread()
            return
        while not self._stop.is_set():
            local = load_bambu_config()
            active = [item for item in local["printers"] if item.get("bridge_token")]
            active_keys = {_bambu_stream_key(item) for item in active}
            for key in list(self._streams):
                if key not in active_keys:
                    self._streams.pop(key)["stop"].set()
            if not active:
                self._retire_current_thread()
                return
            for config in active:
                if self._stop.is_set():
                    break
                binding_key = (
                    config.get("physical_printer_id"),
                    config.get("material_system_id"),
                )
                now_monotonic = time.monotonic()
                if now_monotonic < self._retry_at.get(binding_key, 0.0):
                    # The LAN backoff can outlast the heartbeat interval; the
                    # helper still reports in while the printer is silent.
                    if binding_key in self._lan_unreachable:
                        try:
                            self._heartbeat_printer_unreachable(
                                config, local.get("source_instance_id"),
                                binding_key, now_monotonic,
                            )
                        except Exception as exc:
                            if self._stop.is_set():
                                break
                            fh_log("Bambu bridge heartbeat failed: %s" % failure_text(exc))
                    continue
                lan_read = False
                try:
                    serial, report = self._stream_observation(config)
                    lan_read = True
                    self._lan_unreachable.discard(binding_key)
                    if self._stop.is_set():
                        break
                    stream_config = config
                    config, source_instance_id = _prepare_bambu_observation(
                        config,
                        serial,
                    )
                    snapshot = build_bambu_bridge_snapshot(
                        config, source_instance_id, report
                    )
                    digest_payload = dict(snapshot)
                    digest_payload.pop("observed_at", None)
                    snapshot_digest = hashlib.sha256(
                        json.dumps(
                            digest_payload,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest()
                    snapshot_changed = (
                        self._last_snapshot_digest.get(binding_key) != snapshot_digest
                    )
                    last_snapshot_at = self._last_snapshot_at.get(binding_key)
                    last_heartbeat_at = self._last_heartbeat_at.get(binding_key)
                    snapshot_due = (
                        last_snapshot_at is None
                        or now_monotonic - last_snapshot_at >= BAMBU_SNAPSHOT_MIN_SECONDS
                    )
                    heartbeat_due = (
                        last_heartbeat_at is None
                        or now_monotonic - last_heartbeat_at >= BAMBU_HEARTBEAT_SECONDS
                    )
                    if snapshot_changed and snapshot_due:
                        if self._stop.is_set():
                            break
                        status, _, retry_after = http_post_bridge_json(
                            "/printer-bridge/snapshot",
                            config["bridge_token"],
                            snapshot,
                        )
                        if self._stop.is_set():
                            break
                        if status == 200:
                            self._last_snapshot_digest[binding_key] = snapshot_digest
                            self._last_snapshot_at[binding_key] = now_monotonic
                            self._last_heartbeat_at[binding_key] = now_monotonic
                            if binding_key in self._reported_unreachable:
                                # A snapshot cannot clear "printer unreachable";
                                # only a heartbeat carries that flag.
                                beat, _, beat_retry = self._post_heartbeat(
                                    config, source_instance_id, True,
                                    snapshot["capabilities"],
                                )
                                if beat == 200:
                                    self._reported_unreachable.discard(binding_key)
                                elif beat == 401:
                                    status, retry_after = beat, beat_retry
                    elif heartbeat_due or binding_key in self._reported_unreachable:
                        if self._stop.is_set():
                            break
                        status, _, retry_after = self._post_heartbeat(
                            config, source_instance_id, True, snapshot["capabilities"]
                        )
                        if self._stop.is_set():
                            break
                        if status == 200:
                            self._last_heartbeat_at[binding_key] = now_monotonic
                            self._reported_unreachable.discard(binding_key)
                    else:
                        status = 200
                        retry_after = None
                    if status == 200 and not self._stop.is_set():
                        try:
                            self._record_stream_usage(
                                config, source_instance_id, report, snapshot["observed_at"],
                                stream_config=stream_config,
                            )
                        except Exception as exc:
                            self._log_usage_issue(binding_key, "processing pending", type(exc).__name__)
                    if self._stop.is_set():
                        break
                    if status == 401:
                        # A rejected server token is not a rejected LAN
                        # credential. Keep host/access code/serial for repair;
                        # CAS prevents an old response clearing a new token.
                        invalidate_bambu_bridge_token(
                            config["physical_printer_id"], config["bridge_token"]
                        )
                        continue
                    if status == 200:
                        self._failure_count.pop(binding_key, None)
                        self._retry_at.pop(binding_key, None)
                    else:
                        failures = self._failure_count.get(binding_key, 0) + 1
                        self._failure_count[binding_key] = failures
                        base_delay = min(
                            BAMBU_RETRY_INITIAL_SECONDS * (2 ** (failures - 1)),
                            BAMBU_RETRY_MAX_SECONDS,
                        )
                        spread = base_delay * BAMBU_INTERVAL_JITTER_RATIO
                        delay = random.uniform(
                            max(0.0, base_delay - spread),
                            min(BAMBU_RETRY_MAX_SECONDS, base_delay + spread),
                        )
                        # A throttled server knows better than this backoff how
                        # long the credential has to stay quiet.
                        self._retry_at[binding_key] = now_monotonic + min(
                            max(delay, retry_after or 0.0),
                            BAMBU_RETRY_MAX_SECONDS,
                        )
                        fh_log("Bambu bridge upload failed: HTTP %s" % status)
                except Exception as exc:
                    if self._stop.is_set():
                        break
                    # Never stringify network exceptions: addresses are local
                    # configuration and do not belong in a support log.
                    failures = self._failure_count.get(binding_key, 0) + 1
                    self._failure_count[binding_key] = failures
                    base_delay = min(
                        BAMBU_RETRY_INITIAL_SECONDS * (2 ** (failures - 1)),
                        BAMBU_RETRY_MAX_SECONDS,
                    )
                    spread = base_delay * BAMBU_INTERVAL_JITTER_RATIO
                    self._retry_at[binding_key] = now_monotonic + random.uniform(
                        max(0.0, base_delay - spread),
                        min(BAMBU_RETRY_MAX_SECONDS, base_delay + spread),
                    )
                    fh_log("Bambu bridge poll failed: %s" % failure_text(exc))
                    if isinstance(exc, BambuAuthRejected):
                        fh_log("bambu_lan_auth_rejected")
                    if not lan_read:
                        self._lan_unreachable.add(binding_key)
                        try:
                            self._heartbeat_printer_unreachable(
                                config, local.get("source_instance_id"),
                                binding_key, now_monotonic,
                            )
                        except Exception as beat_exc:
                            if self._stop.is_set():
                                break
                            fh_log(
                                "Bambu bridge heartbeat failed: %s"
                                % type(beat_exc).__name__
                            )
            if self._stop.is_set():
                break
            spread = BAMBU_POLL_SECONDS * BAMBU_INTERVAL_JITTER_RATIO
            self._wake.wait(random.uniform(
                BAMBU_POLL_SECONDS - spread,
                BAMBU_POLL_SECONDS + spread,
            ))
            self._wake.clear()
        self._retire_current_thread()


BAMBU_BRIDGE_RUNTIME = BambuBridgeRuntime()


def wake_bambu_bridge_runtime(person_acted=True):
    """Wake the observer only from the currently loaded worker generation.

    ``person_acted`` is False for a wake no one asked for, such as a renewed
    sign-in token: a printer OrcaSlicer refused is then not asked about again.
    """
    with _PLUGIN_RUNTIME_LOCK:
        expected_epoch = _PLUGIN_RUNTIME_EPOCH
    worker = globals().get("BACKGROUND_WORKER")
    authorize = getattr(worker, "authorize_external_operation", None)
    if callable(authorize):
        authorize()
    else:
        ensure_worker_generation_active()
    # Do not hold the worker lock across thread creation. The runtime epoch is
    # the second half of the hand-off: unload either follows this short wake and
    # stops it, or wins first and makes this callback a no-op. A later reload has
    # a different epoch and cannot be revived by the old callback.
    with _PLUGIN_RUNTIME_LOCK:
        if (
            not _PLUGIN_RUNTIME_ACTIVE
            or _PLUGIN_RUNTIME_EPOCH != expected_epoch
        ):
            return False
        BAMBU_BRIDGE_RUNTIME.wake(person_acted)
        return True


# --------------------------------------------------------------------------- #
# Low-stock alerts from the server -> native OrcaSlicer notifications
# --------------------------------------------------------------------------- #
STOCK_ALERT_POLL_SECONDS = 300.0
STOCK_ALERT_FIRST_POLL_RANGE = (10.0, 30.0)
STOCK_ALERT_IDLE_RECHECK_SECONDS = 60.0
STOCK_ALERT_RETRY_INITIAL_SECONDS = 60.0
STOCK_ALERT_RETRY_MAX_SECONDS = 1800.0
STOCK_ALERT_RETRY_AFTER_CAP_SECONDS = 3600.0
STOCK_ALERT_JITTER_RATIO = 0.2
STOCK_ALERT_PAGE_LIMIT = 50
STOCK_ALERT_SPOOLS_PATH = "/profile?tab=spools"
_STOCK_ALERT_LINK = re.compile(r"/profile(\?[A-Za-z0-9_=&-]{1,100})?")
_STOCK_ALERT_KEY = re.compile(r"fhw_[A-Za-z0-9_-]{8,250}")


def http_get_bearer(path, token):
    """GET with a bearer credential; also returns the server's Retry-After."""
    headers = {
        "Accept": "application/json",
        "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
        "Authorization": "Bearer " + token,
    }
    req = _plugin_request(API_BASE + path, headers=headers, method="GET")
    try:
        with _urlopen_authorized(req, HTTP_TIMEOUT) as resp:
            return resp.getcode(), _read_response_limited(resp), None
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_RESPONSE_BYTES), _bridge_retry_after_seconds(exc.headers)
    except (OSError, ValueError, urllib.error.URLError):
        return 0, b"", None


def load_workstation_key():
    """Read the long-lived workstation key, or None when absent or malformed."""
    try:
        with open(WORKSTATION_KEY_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    key = data.get("key") if isinstance(data, dict) else None
    if isinstance(key, str) and _STOCK_ALERT_KEY.fullmatch(key):
        return key
    return None


def load_workstation_key_id():
    """Server-side id of the stored workstation key, or None."""
    try:
        with open(WORKSTATION_KEY_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    key_id = data.get("id") if isinstance(data, dict) else None
    return key_id if type(key_id) is int and key_id > 0 else None


def save_workstation_key(key, key_id):
    """Keep the long-lived report-only key the page just minted for this machine."""
    if not isinstance(key, str) or not _STOCK_ALERT_KEY.fullmatch(key):
        return False
    if type(key_id) is not int or key_id <= 0:
        return False
    try:
        write_json_atomic(WORKSTATION_KEY_FILE, {"key": key, "id": key_id}, mode=0o600)
        return True
    except OSError:
        return False


def clear_workstation_key(expected_key=None):
    """Forget the stored key; with expected_key, only if it is still that key."""
    if expected_key is not None:
        current = load_workstation_key()
        if current is None or not secrets.compare_digest(current, expected_key):
            return
    with side_effect_transaction():
        try:
            os.remove(WORKSTATION_KEY_FILE)
        except OSError:
            pass


def workstation_key_name():
    """Name the client without querying the computer's protected hostname."""
    return "OrcaSlicer"


def _native_notifications_available():
    ui = getattr(getattr(orca, "host", None), "ui", None)
    level = getattr(getattr(ui, "NotificationLevel", None), "WarningNotificationLevel", None)
    return callable(getattr(ui, "push_notification", None)) and level is not None


def _stock_alert_grams(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    value = max(0.0, float(value))
    if value >= 10:
        return str(int(round(value)))
    return ("%.1f" % value).rstrip("0").rstrip(".") or "0"


def _stock_alert_name(value):
    text = "".join(ch for ch in str(value or "") if ch.isprintable()).strip()
    return text[:80] or "?"


def stock_alert_text(alert):
    """Localized notification text for one server alert, or None if unusable."""
    extra = alert.get("extra_data")
    if not isinstance(extra, dict):
        return None
    threshold = _stock_alert_grams(extra.get("threshold_g"))
    if threshold is None:
        return None
    name = _stock_alert_name(extra.get("name"))
    if alert.get("type") == "low_stock_spool":
        remaining = _stock_alert_grams(extra.get("remaining_g"))
        if remaining is None:
            return None
        return ui_text("stockAlertSpool", name=name, remaining=remaining, threshold=threshold)
    if alert.get("type") == "low_stock_material":
        shelf = _stock_alert_grams(extra.get("shelf_g"))
        if shelf is None:
            return None
        unknown = extra.get("unknown_count")
        if type(unknown) is int and unknown > 0:
            return ui_text(
                "stockAlertMaterialUnknown",
                name=name, shelf=shelf, threshold=threshold, count=unknown,
            )
        return ui_text("stockAlertMaterial", name=name, shelf=shelf, threshold=threshold)
    return None


def _stock_alert_site_path(link):
    if isinstance(link, str) and _STOCK_ALERT_LINK.fullmatch(link):
        return link
    return STOCK_ALERT_SPOOLS_PATH


def load_stock_alert_cursor():
    """Last alert id already handled for this server, or None."""
    try:
        with open(STOCK_ALERT_STATE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("server") != API_BASE:
        return None
    cursor = data.get("last_alert_id")
    if type(cursor) is int and cursor >= 0:
        return cursor
    return None


def save_stock_alert_cursor(alert_id):
    write_json_atomic(
        STOCK_ALERT_STATE_FILE,
        {"version": 1, "server": API_BASE, "last_alert_id": int(alert_id)},
        mode=0o600,
    )


class _BoundedDaemonRuntime:
    """One daemon thread that an unload stops and a reload replaces.

    A subclass names its thread and writes ``_run_loop``, which ends with
    ``_retire_current_thread``. Every I/O it starts is refused once ``stop``
    has been called, and a thread still inside a slow request when the plugin
    is loaded again is replaced only after it has left.
    """

    thread_name = ""
    label = ""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._restart_requested = False
        self._generation = 0

    def _start_locked(self):
        self._stop.clear()
        self._generation += 1
        thread = threading.Thread(
            target=self._run,
            args=(self._generation,),
            name=self.thread_name,
            daemon=True,
        )
        self._thread = thread if start_audited_thread(thread, self.label) else None

    def authorize_external_operation(self, generation):
        with self._lock:
            if self._stop.is_set() or generation != self._generation:
                raise PluginLifecycleStopped(
                    "%s lifecycle generation has stopped" % self.label
                )

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    # Restart only after the retiring generation has exited;
                    # clearing its shared stop flag would revive it.
                    self._restart_requested = True
                return
            self._restart_requested = False
            if not background_threads_permitted():
                _DEFERRED_BACKGROUND.add(self.label)
                return
            self._start_locked()

    def stop(self, wait_timeout=0.25):
        with self._lock:
            thread = self._thread
            self._restart_requested = False
            self._stop.set()
            self._wake.set()
        if (
            thread is not None
            and thread is not threading.current_thread()
            and wait_timeout > 0
        ):
            thread.join(wait_timeout)

    def _retire_current_thread(self):
        current = threading.current_thread()
        with self._lock:
            if self._thread is current:
                self._thread = None
                if self._restart_requested:
                    self._restart_requested = False
                    self._start_locked()

    def _run(self, generation=None):
        if generation is not None:
            with bind_lifecycle_generation(self, generation):
                return self._run_loop()
        return self._run_loop()


class StockAlertRuntime(_BoundedDaemonRuntime):
    """One bounded daemon that shows each new low-stock alert once."""

    thread_name = "filamenthub-stock-alerts"
    label = "stock alerts"

    def __init__(self):
        super().__init__()
        self._failures = 0
        self._rejected = {}

    def _run_loop(self):
        self._wake.wait(random.uniform(*STOCK_ALERT_FIRST_POLL_RANGE))
        self._wake.clear()
        while not self._stop.is_set():
            try:
                delay = self.poll_once()
            except PluginLifecycleStopped:
                break
            except Exception as exc:
                if self._stop.is_set():
                    break
                fh_log("stock alert poll failed: %s" % failure_text(exc))
                delay = self._failure_delay(None)
            if self._stop.is_set():
                break
            self._wake.wait(delay)
            self._wake.clear()
        self._retire_current_thread()

    def _jittered(self, seconds):
        spread = seconds * STOCK_ALERT_JITTER_RATIO
        return random.uniform(seconds - spread, seconds + spread)

    def _failure_delay(self, retry_after):
        self._failures += 1
        base = min(
            STOCK_ALERT_RETRY_INITIAL_SECONDS * (2 ** (self._failures - 1)),
            STOCK_ALERT_RETRY_MAX_SECONDS,
        )
        delay = self._jittered(base)
        if retry_after:
            delay = max(delay, min(retry_after, STOCK_ALERT_RETRY_AFTER_CAP_SECONDS))
        return delay

    def _credential(self):
        """Prefer the workstation key; skip a credential the server rejected."""
        key = load_workstation_key()
        if key and self._rejected.get("workstation") != key:
            return "workstation", key
        token = (load_saved_auth() or {}).get("accessToken") or ""
        if token and self._rejected.get("page") != token:
            return "page", token
        return None

    def poll_once(self):
        """Fetch and show new alerts; return the delay before the next poll."""
        credential = self._credential()
        if credential is None or not _native_notifications_available():
            return STOCK_ALERT_IDLE_RECHECK_SECONDS
        kind, secret = credential
        cursor = load_stock_alert_cursor()
        query = "after_id=%d&limit=%d" % (
            cursor if cursor is not None else 0,
            STOCK_ALERT_PAGE_LIMIT if cursor is not None else 1,
        )
        status, body, retry_after = http_get_bearer(
            "/stock-alerts/events?" + query, secret
        )
        if self._stop.is_set():
            return STOCK_ALERT_POLL_SECONDS
        if status == 401:
            self._rejected[kind] = secret
            if kind == "page":
                clear_auth_if_current(secret)
            else:
                # Revoked on the site: forget it so the page issues a new one
                # the next time it hands the plugin a session.
                clear_workstation_key(secret)
            fh_log("stock alerts: %s credential rejected" % kind)
            return STOCK_ALERT_IDLE_RECHECK_SECONDS
        if status != 200:
            return self._failure_delay(retry_after)
        try:
            payload = json.loads(body.decode("utf-8"))
            items = payload["items"]
            latest = payload["latest_id"]
            if not isinstance(items, list) or type(latest) is not int or latest < 0:
                raise ValueError("unexpected stock alert response")
        except (KeyError, TypeError, ValueError):
            return self._failure_delay(None)
        self._failures = 0
        if cursor is None or latest < cursor:
            # First contact with this account/server, or the server's history
            # moved backwards: adopt its position without showing anything.
            save_stock_alert_cursor(latest)
            return self._jittered(STOCK_ALERT_POLL_SECONDS)
        fresh = sorted(
            (item for item in items
             if isinstance(item, dict) and type(item.get("id")) is int and item["id"] > cursor),
            key=lambda item: item["id"],
        )
        for alert in fresh:
            if self._stop.is_set():
                return STOCK_ALERT_POLL_SECONDS
            previous = cursor
            text = stock_alert_text(alert)
            # The cursor moves first so that a restart can repeat nothing; a
            # push the host refuses puts it back so the alert is not lost.
            save_stock_alert_cursor(alert["id"])
            cursor = alert["id"]
            if text is None:
                continue
            path = _stock_alert_site_path(alert.get("link"))

            def open_spools(*_args, _path=path):
                try:
                    open_site_path(_path)
                except Exception as exc:
                    fh_log("stock alert link failed: %s" % failure_text(exc))

            if not push_native_notification(
                "WarningNotificationLevel", text,
                hyper_text=ui_text("stockAlertOpen"), on_click=open_spools,
            ):
                try:
                    save_stock_alert_cursor(previous)
                except Exception as exc:
                    fh_log("stock alert cursor rollback failed: %s" % failure_text(exc))
                return self._failure_delay(None)
        if len(fresh) >= STOCK_ALERT_PAGE_LIMIT:
            return STOCK_ALERT_FIRST_POLL_RANGE[0]
        return self._jittered(STOCK_ALERT_POLL_SECONDS)


STOCK_ALERT_RUNTIME = StockAlertRuntime()


_PLUGIN_RUNTIME_LOCK = threading.Lock()
_PLUGIN_RUNTIME_ACTIVE = False
_PLUGIN_RUNTIME_EPOCH = 0


def prime_background_runtime(explicit=False):
    """Create the worker thread from a UI-thread entry point, then resume what waited.

    The first thread is the one Orca asks the user about. Doing it here, when
    the person opens FilamentHub, puts the question in context; nothing starts
    a thread just to ask it at plugin load.
    """
    if not _THREAD_PERMISSION_ASKED:
        return False
    worker = globals().get("BACKGROUND_WORKER")
    prime = getattr(worker, "prime", None)
    started = bool(callable(prime) and prime(explicit=explicit))
    resume_deferred_background_threads()
    return started


def resume_deferred_background_threads():
    """Start what waited for the thread permission, once threads work."""
    if not _THREAD_PERMISSION_ASKED:
        return
    if _DEFERRED_BACKGROUND and background_threads_permitted():
        _DEFERRED_BACKGROUND.clear()
        with _PLUGIN_RUNTIME_LOCK:
            active = _PLUGIN_RUNTIME_ACTIVE
        if active:
            try:
                BAMBU_REVOKE_SCHEDULER.start()
                if any(item.get("bridge_token") for item in load_bambu_config()["printers"]):
                    BAMBU_BRIDGE_RUNTIME.start()
                STOCK_ALERT_RUNTIME.start()
                if _load_prusalink_bindings():
                    PRUSALINK_WATCH_RUNTIME.start()
                if _load_flashforge_bindings():
                    FLASHFORGE_WATCH_RUNTIME.start()
                if _load_moonraker_usage_links():
                    MOONRAKER_WATCH_RUNTIME.start()
                if _load_creality_bindings():
                    CREALITY_WATCH_RUNTIME.start()
                if _load_anycubic_bindings():
                    ANYCUBIC_WATCH_RUNTIME.start()
                for provider, runtime in PROFILE_LAN_WATCH_RUNTIMES.items():
                    if _load_profile_lan_bindings(provider):
                        runtime.start()
            except Exception as exc:
                fh_log("deferred background start failed: %s" % failure_text(exc))


def start_plugin_runtime(storage_initialized=False):
    """Start process-wide resources once after a host lifecycle load."""
    global _PLUGIN_RUNTIME_ACTIVE, _PLUGIN_RUNTIME_EPOCH
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            return False
        _PLUGIN_RUNTIME_ACTIVE = True
        _PLUGIN_RUNTIME_EPOCH += 1
    try:
        if not storage_initialized:
            configure_plugin_storage()
        BACKGROUND_WORKER.activate()
        BAMBU_REVOKE_SCHEDULER.start()
        # Best effort: on_load normally runs on a loader thread, where the host
        # refuses the read and the cache is left as it was.
        refresh_ui_language()
        if any(item.get("bridge_token") for item in load_bambu_config()["printers"]):
            BAMBU_BRIDGE_RUNTIME.start()
        STOCK_ALERT_RUNTIME.start()
        if _load_prusalink_bindings():
            PRUSALINK_WATCH_RUNTIME.start()
        if _load_flashforge_bindings():
            FLASHFORGE_WATCH_RUNTIME.start()
        if _load_moonraker_usage_links():
            MOONRAKER_WATCH_RUNTIME.start()
        if _load_creality_bindings():
            CREALITY_WATCH_RUNTIME.start()
        if _load_anycubic_bindings():
            ANYCUBIC_WATCH_RUNTIME.start()
        for provider, runtime in PROFILE_LAN_WATCH_RUNTIMES.items():
            if _load_profile_lan_bindings(provider):
                runtime.start()
        repaired = repair_local_bundle_parents()
        if repaired:
            fh_log("repaired %d local bundle parent reference(s)" % repaired)
        return True
    except Exception:
        stop_plugin_runtime()
        raise


def stop_plugin_runtime():
    """Cooperatively stop plugin-owned work before the host releases Python."""
    global _PLUGIN_RUNTIME_ACTIVE, _PLUGIN_RUNTIME_EPOCH
    with _PLUGIN_RUNTIME_LOCK:
        if not _PLUGIN_RUNTIME_ACTIVE:
            return False
        _PLUGIN_RUNTIME_ACTIVE = False
        _PLUGIN_RUNTIME_EPOCH += 1
    BAMBU_REVOKE_SCHEDULER.stop()
    BACKGROUND_WORKER.stop()
    BAMBU_BRIDGE_RUNTIME.stop()
    STOCK_ALERT_RUNTIME.stop()
    PRUSALINK_WATCH_RUNTIME.stop()
    FLASHFORGE_WATCH_RUNTIME.stop()
    MOONRAKER_WATCH_RUNTIME.stop()
    CREALITY_WATCH_RUNTIME.stop()
    ANYCUBIC_WATCH_RUNTIME.stop()
    for runtime in PROFILE_LAN_WATCH_RUNTIMES.values():
        runtime.stop()
    return True


# --------------------------------------------------------------------------- #
# Flashforge through OrcaSlicer's own printer connection
# --------------------------------------------------------------------------- #
# OrcaSlicer already stores a Flashforge printer's address, serial number and
# check code in its connection settings. The plugin reads them from the host
# for each observation, so it has no credential dialog and keeps none of them:
# its private file holds only the FilamentHub bridge token, the serial number
# that selects the Orca connection, and the account-scoped identity evidence.
#
# The printer is read when the person connects it, opens its card or syncs,
# and while OrcaSlicer is open a watcher follows its prints to count their
# filament. Monitoring without OrcaSlicer is what FH Edge is for.
# fh-bundle: filamenthub_flashforge
from filamenthub_flashforge import (
    FLASHFORGE_AD5X_PID,
    FLASHFORGE_API_PORT,
    FLASHFORGE_AUTH_FAILED,
    FLASHFORGE_CAPABILITIES,
    FLASHFORGE_DISCOVERY_LISTEN_PORT,
    FLASHFORGE_DISCOVERY_MESSAGE,
    FLASHFORGE_DISCOVERY_PORT,
    FLASHFORGE_HOST_TYPE,
    FLASHFORGE_IDENTITY_KIND,
    FLASHFORGE_LAN_MODE_OFF,
    FLASHFORGE_LAN_MODEL_PREFIXES,
    FLASHFORGE_MAX_JOB_LENGTH_MM,
    FLASHFORGE_MAX_SLOTS,
    FLASHFORGE_PROVIDER,
    FLASHFORGE_ROUTE_KNOWN,
    FLASHFORGE_ROUTE_PROBE,
    FLASHFORGE_SINGLE_SPOOL_PIDS,
    FLASHFORGE_STATION_PIDS,
    flashforge_can_set_slots,
    flashforge_capabilities,
    flashforge_check_code,
    flashforge_color_difference,
    flashforge_control_url,
    flashforge_detail_body,
    flashforge_detail_result,
    flashforge_detail_url,
    flashforge_discovery_serial,
    flashforge_host,
    flashforge_material_name,
    flashforge_palette_color,
    flashforge_printer,
    flashforge_product_id,
    flashforge_profile_route,
    flashforge_serial,
    flashforge_slot_command,
    flashforge_slot_settings,
    flashforge_slots,
    flashforge_usage,
)
# fh-bundle-end

MAX_FLASHFORGE_BRIDGES = 32
FLASHFORGE_READ_TIMEOUT = 8
# Orca's presets can be read on the UI thread only. The watcher works from
# the copy taken there the last time the person used FilamentHub; it is
# refreshed when older than this, and never written anywhere.
FLASHFORGE_CONNECTIONS_MAX_AGE_SECONDS = 300.0
_FLASHFORGE_CONNECTIONS = {"items": None, "at": None}
# The person's printer search also asks Flashforge printers for their serial
# numbers: that fills in what a profile lacks and tells a Flashforge printer
# behind another connection type. Linking runs it again only when the last one
# is older than this. What it heard is kept in memory for this session only;
# a link remembers its printer's serial number and address fingerprint.
FLASHFORGE_DISCOVERY_SECONDS = 2.0
FLASHFORGE_DISCOVERY_ASKED_SECONDS = 30.0
_FLASHFORGE_DISCOVERY = {"found": {}, "at": None}
_FLASHFORGE_DISCOVERY_LOCK = threading.Lock()
_FLASHFORGE_CONNECTIONS_LOCK = threading.Lock()
FLASHFORGE_MESSAGES = frozenset({
    "configure-flashforge", "flashforge-refresh", "flashforge-assign",
})
_FLASHFORGE_RESULT_TYPES = {
    "configure-flashforge": "flashforge-setup-result",
    "flashforge-refresh": "flashforge-refresh-result",
    "flashforge-assign": "flashforge-assign-result",
}
# The printer is read back this many times, a second apart, before a slot
# that still says something else is called not set.
FLASHFORGE_WRITE_CHECKS = 3
_FLASHFORGE_CONFIG_LOCK = threading.RLock()


def _snapshot_local_flashforge_connections():
    """Copy Flashforge connections from Orca's user printer presets (UI thread).

    The result stays in memory: it is never written by the plugin and never
    sent to FilamentHub.
    """
    connections = []
    try:
        printers = orca.host.preset_bundle().printers
        for index in range(printers.size()):
            preset = printers.preset(index)
            try:
                if not bool(preset.is_user()):
                    continue
            except Exception:
                continue
            route = flashforge_profile_route(
                _preset_scalar(_preset_config_value(preset, "host_type")),
                _preset_scalar(_preset_config_value(preset, "printer_model")),
            )
            if not route:
                continue
            host = flashforge_host(_preset_scalar(_preset_config_value(preset, "print_host")))
            if not host:
                continue
            connections.append({
                "label": str(preset.name or "")[:200],
                "host": host,
                "route": route,
                "serial": flashforge_serial(_preset_scalar(
                    _preset_config_value(preset, "flashforge_serial_number")
                )),
                "check_code": flashforge_check_code(_preset_scalar(
                    _preset_config_value(preset, "printhost_apikey")
                )),
            })
    except Exception as exc:
        fh_log("local Flashforge scan failed: %s" % failure_text(exc))
    else:
        connections = _with_typed_connections(FLASHFORGE_PROVIDER, connections)
        # Only a completed scan replaces what the watcher works from.
        with _FLASHFORGE_CONNECTIONS_LOCK:
            _FLASHFORGE_CONNECTIONS["items"] = [dict(item) for item in connections]
            _FLASHFORGE_CONNECTIONS["at"] = time.monotonic()
    return connections


def flashforge_printers(connections, source_instance_id):
    """Reduce Orca presets to distinct printers with an opaque local reference.

    Several presets (nozzle variants) usually describe one printer; the serial
    number tells them apart. The reference is a local hash, so the page can
    name a choice without learning an address, a serial or a check code.
    """
    printers = {}
    for connection in connections or []:
        seed = connection["serial"] or "preset\0" + connection["label"]
        ref = "ff_" + hashlib.sha256(
            (source_instance_id + "\0" + seed).encode("utf-8")
        ).hexdigest()[:32]
        known = printers.get(ref)
        if known is None or (not known["check_code"] and connection["check_code"]):
            printers[ref] = dict(connection, connection_ref=ref)
    return list(printers.values())


def _load_flashforge_bindings():
    try:
        with open(FLASHFORGE_CONFIG_FILE, "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_FLASHFORGE_BRIDGES:
        return []
    bindings = []
    for item in items:
        identity = item.get("device_identity") if isinstance(item, dict) else None
        if not (
            isinstance(item, dict)
            and type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and item.get("serial")
            and flashforge_serial(item.get("serial")) == item["serial"]
            and isinstance(identity, dict)
            and identity.get("kind") == FLASHFORGE_IDENTITY_KIND
            and re.fullmatch(r"[0-9a-f]{64}", str(identity.get("token") or ""))
        ):
            continue
        binding = {
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "bridge_token": item["bridge_token"],
            **_bridge_binding_source_field(item),
            "serial": item["serial"],
            "device_identity": {"kind": identity["kind"], "token": identity["token"]},
        }
        check_code = flashforge_check_code(item.get("check_code"))
        if check_code:
            binding["check_code"] = check_code
        if re.fullmatch(r"[0-9a-f]{32}", str(item.get("host_ref") or "")):
            binding["host_ref"] = item["host_ref"]
        bindings.append(binding)
    return bindings


def _save_flashforge_bindings(bindings):
    write_json_atomic(
        FLASHFORGE_CONFIG_FILE, {"version": 1, "printers": bindings}, mode=0o600
    )


def _forget_flashforge_binding(physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _FLASHFORGE_CONFIG_LOCK:
        bindings = _load_flashforge_bindings()
        kept = [
            item for item in bindings
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(bindings):
            _save_flashforge_bindings(kept)


def _host_denied(exc):
    """Whether OrcaSlicer's permission audit refused this operation."""
    return isinstance(exc, PermissionError) or isinstance(
        getattr(exc, "reason", None), PermissionError
    )


def _flashforge_broadcast_addresses(interfaces):
    """Where the search is sent: the addresses OrcaSlicer uses and this computer's /24."""
    addresses = set(_LAN_SEARCH_BROADCASTS)
    for local in interfaces:
        if _discovery_address(local):
            addresses.add(local.rsplit(".", 1)[0] + ".255")
    return sorted(addresses)


def _remember_flashforge_answers(answers):
    with _FLASHFORGE_DISCOVERY_LOCK:
        _FLASHFORGE_DISCOVERY["found"].update(answers)
        _FLASHFORGE_DISCOVERY["at"] = time.monotonic()


def _flashforge_host_ref(host):
    """A local fingerprint of a printer's address, so a link can find its profile again."""
    return hashlib.sha256(
        (plugin_source_instance_id() + "\0flashforge-host\0" + host.lower()).encode("utf-8")
    ).hexdigest()[:32]


def _flashforge_address(host):
    try:
        return _resolved_lan_address(host, FLASHFORGE_API_PORT)[3][0]
    except (OSError, ValueError):
        return ""


def _flashforge_with_serials(connections):
    """Profiles with the serial numbers Flashforge printers told this session (worker).

    ``seen`` says the printer at the profile's address answered the search.
    """
    with _FLASHFORGE_DISCOVERY_LOCK:
        found = dict(_FLASHFORGE_DISCOVERY["found"])
    items = []
    for connection in connections or []:
        item = dict(connection)
        serial = found.get(_flashforge_address(item["host"])) if found else None
        item["seen"] = serial is not None
        if serial and not item["serial"]:
            item["serial"] = serial
        items.append(item)
    return items


def _flashforge_offered(connections):
    """Profiles a person may link: Flashforge by type, or by the printer's own answer (worker)."""
    return [
        item for item in _flashforge_with_serials(connections)
        if item.get("route", FLASHFORGE_ROUTE_KNOWN) != FLASHFORGE_ROUTE_PROBE or item["seen"]
    ]


def _flashforge_search_if_needed(connections):
    """Run the person's printer search once when a profile lacks what only it can tell (worker)."""
    with _FLASHFORGE_DISCOVERY_LOCK:
        last = _FLASHFORGE_DISCOVERY["at"]
    if last is not None and time.monotonic() - last < FLASHFORGE_DISCOVERY_ASKED_SECONDS:
        return
    if any(
        not item["serial"] or (item.get("route") == FLASHFORGE_ROUTE_PROBE and not item["seen"])
        for item in _flashforge_with_serials(connections)
    ):
        if lan_search_refused_lately():
            return
        try:
            discover_lan_printers(FLASHFORGE_DISCOVERY_SECONDS)
        except OSError as exc:
            fh_log("Flashforge search failed: %s" % failure_text(exc))


def _flashforge_binding_connection(binding, connections):
    """How a linked printer is reached, with what its link remembers.

    The serial number comes from the profile, from this session's search, or,
    for a profile without one, from the link that remembers the address's
    fingerprint. The check code typed on the page stands in for one the
    profile lacks. Nothing is searched for here.
    """
    for item in _flashforge_with_serials(connections):
        if item["serial"] != binding["serial"] and not (
            not item["serial"] and binding.get("host_ref") == _flashforge_host_ref(item["host"])
        ):
            continue
        check_code = item["check_code"] or binding.get("check_code", "")
        if check_code:
            return dict(item, serial=binding["serial"], check_code=check_code)
    return None


def read_flashforge_detail(connection):
    """Read one printer's /detail; return ``(detail, failure)``.

    The request goes only to a private or link-local address resolved once,
    over plain HTTP because the firmware offers nothing else. ``failure`` is
    ``"permission"`` when OrcaSlicer has not allowed the address yet.
    """
    try:
        sockaddr = _resolved_lan_address(connection["host"], FLASHFORGE_API_PORT)[3]
        request = _plugin_request(
            flashforge_detail_url(sockaddr[0]),
            data=json.dumps(flashforge_detail_body(
                connection["serial"], connection["check_code"]
            )).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
            },
            method="POST",
        )
        with _urlopen_authorized(request, FLASHFORGE_READ_TIMEOUT) as response:
            status = response.getcode()
            body = _read_response_limited(response)
    except urllib.error.HTTPError:
        return None, "invalid"
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, "invalid"
    return flashforge_detail_result(status, payload)


def build_flashforge_bridge_snapshot(binding, source_instance_id, detail):
    slots, complete = flashforge_slots(detail)
    return {
        "material_system_id": binding["material_system_id"],
        "provider": FLASHFORGE_PROVIDER,
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(binding, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": flashforge_capabilities(detail),
        "printer": flashforge_printer(detail),
        "slots": slots,
        "slot_topology_complete": complete,
        "device_identity": binding["device_identity"],
        **_bridge_shared_identity(binding, "serial"),
    }


def _post_orca_first_bridge_snapshot(bridge_token, snapshot, *, recovering):
    try:
        return http_post_bridge_json("/printer-bridge/snapshot", bridge_token, snapshot)
    except OSError:
        if not recovering:
            raise
        # A temporary upload failure should leave a confirmed local binding
        # available for the background reader to retry.
        return 0, b"", None


def _orca_recovery_snapshot_confirmed(status, body):
    # Stale HTTP 200 reports return before validating device identity.
    reply = _decode_json_object(body) if status == 200 else None
    return reply is not None and reply.get("accepted") is True and reply.get("stale") is False


def _bridge_report_code(status, body):
    """Name FilamentHub's answer to a report in the terms the page explains."""
    if status == 200:
        return "ok"
    if status == 401:
        return "unpaired"
    try:
        detail = json.loads(body.decode("utf-8")).get("detail")
    except (AttributeError, UnicodeDecodeError, ValueError):
        detail = None
    if (
        status == 409
        and isinstance(detail, dict)
        and detail.get("code") == "ERR_PRINTER_IDENTITY_CONFLICT"
    ):
        # The account already knows this serial number as another printer card.
        return "linked"
    return "server"


def observe_flashforge_binding(binding, connections, source_instance_id):
    """Read one linked printer and report it to FilamentHub; return a result code."""
    connection = _flashforge_binding_connection(binding, connections)
    if connection is None:
        detail, failure = None, "credentials"
    else:
        detail, failure = read_flashforge_detail(connection)
    if detail is None:
        if failure != "permission":
            # The helper is alive; say that the printer did not answer it.
            status, _body, _retry_after = http_post_bridge_json(
                "/printer-bridge/heartbeat",
                binding["bridge_token"],
                {
                    "material_system_id": binding["material_system_id"],
                    "provider": FLASHFORGE_PROVIDER,
                    "transport": "orca_plugin_lan",
                    "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                    "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "provider_reachable": False,
                },
            )
            if status == 401:
                _forget_flashforge_binding(
                    binding["physical_printer_id"], binding["bridge_token"]
                )
                return "unpaired"
        return failure
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_flashforge_bridge_snapshot(binding, source_instance_id, detail),
    )
    code = _bridge_report_code(status, body)
    if code == "unpaired":
        _forget_flashforge_binding(binding["physical_printer_id"], binding["bridge_token"])
    return code


def observe_flashforge_bindings(connections, physical_printer_id=None, material_system_id=None):
    """Report every linked printer, or one; return ``{physical_printer_id: code}``."""
    bindings = [
        item for item in _load_flashforge_bindings()
        if physical_printer_id is None or (
            item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        )
    ]
    if not bindings:
        return {}
    source_instance_id = plugin_source_instance_id()
    return {
        binding["physical_printer_id"]: observe_flashforge_binding(
            binding, connections, source_instance_id
        )
        for binding in bindings
    }


def configure_flashforge_bridge(
    physical_printer_id, material_system_id, pairing_code, connection_ref, connections,
    check_code="",
):
    """Link one Flashforge printer known to OrcaSlicer; return the page result.

    ``check_code`` is what the person typed on the page when the profile has
    none, or a wrong one; it is kept on this computer with the link.
    """
    source_instance_id = plugin_source_instance_id()
    _flashforge_search_if_needed(connections)
    printers = flashforge_printers(_flashforge_offered(connections), source_instance_id)
    if not printers:
        return {"ok": False, "code": "notFound"}
    chosen = [item for item in printers if item["connection_ref"] == connection_ref]
    if not chosen and len(printers) == 1 and not connection_ref:
        chosen = printers
    if len(chosen) != 1:
        return {
            "ok": False,
            "code": "choose",
            "candidates": [
                {"connectionRef": item["connection_ref"], "label": item["label"]}
                for item in printers[:MAX_FLASHFORGE_BRIDGES]
            ],
        }
    connection = dict(chosen[0])
    if not connection["serial"]:
        # Neither the profile nor the printer's answer on the network said it.
        return {"ok": False, "code": "serial"}
    with _FLASHFORGE_CONFIG_LOCK:
        bindings = _load_flashforge_bindings()
    if any(
        item["serial"] == connection["serial"] and item["physical_printer_id"] != physical_printer_id
        for item in bindings
    ):
        return {"ok": False, "code": "linked"}
    stored = next(
        (item.get("check_code", "") for item in bindings if item["serial"] == connection["serial"]), ""
    )
    profile_code = connection["check_code"]
    connection["check_code"] = flashforge_check_code(check_code) or profile_code or stored
    if not connection["check_code"]:
        return {"ok": False, "code": "check_code"}
    detail, failure = read_flashforge_detail(connection)
    if detail is None:
        return {"ok": False, "code": failure}
    recovering = _normalize_bridge_recovery_code(pairing_code) is not None
    previous = None
    if recovering:
        with _FLASHFORGE_CONFIG_LOCK:
            previous = _find_local_bridge_binding(_load_flashforge_bindings(), physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != material_system_id or previous["serial"] != connection["serial"]
        ):
            return {"ok": False, "code": "linked"}
    paired = _request_orca_bridge(
        pairing_code, FLASHFORGE_PROVIDER, physical_printer_id, material_system_id,
        source_instance_id, flashforge_capabilities(detail), previous,
    )
    bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else None
    if not _valid_fresh_bridge_token(bridge_token):
        return {"ok": False, "code": "pairing"}
    evidence = _printer_evidence_token(
        paired.get("printer_discovery_key"),
        "device",
        FLASHFORGE_IDENTITY_KIND + "\0" + connection["serial"],
    )
    if (
        paired.get("physical_printer_id") != physical_printer_id
        or paired.get("material_system_id") != material_system_id
        or evidence is None
    ):
        # The code belonged to another printer card: give the credential back.
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if previous is not None and previous["device_identity"].get("token") != evidence:
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "linked"}
    binding = {
        **(previous or {}),
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "bridge_token": bridge_token,
        "serial": connection["serial"],
        "device_identity": {"kind": FLASHFORGE_IDENTITY_KIND, "token": evidence},
    }
    if connection["check_code"] != profile_code:
        # Typed on the page: OrcaSlicer does not have it, so the link keeps it.
        binding["check_code"] = connection["check_code"]
    if connection["seen"]:
        # The profile may never hold the serial number: find it again by its address.
        binding["host_ref"] = _flashforge_host_ref(connection["host"])
    if recovering:
        binding["bridge_source_instance_id"] = paired["source_instance_id"]
        # Confirm the proposed hardware before replacing any saved evidence.
        status, body, _retry_after = _post_orca_first_bridge_snapshot(
            bridge_token, build_flashforge_bridge_snapshot(binding, source_instance_id, detail), recovering=True,
        )
        code = _bridge_report_code(status, body)
        if code in {"linked", "unpaired"}:
            return {"ok": False, "code": code}
        if previous is None and not _orca_recovery_snapshot_confirmed(status, body):
            return {"ok": False, "code": "server"}
    try:
        with _FLASHFORGE_CONFIG_LOCK:
            current = _load_flashforge_bindings()
            if recovering and _find_local_bridge_binding(current, physical_printer_id) != previous:
                raise ValueError("local bridge binding changed during recovery")
            bindings = [
                item for item in current
                if item["physical_printer_id"] != physical_printer_id
            ]
            if len(bindings) >= MAX_FLASHFORGE_BRIDGES:
                raise ValueError("too many Flashforge links")
            _save_flashforge_bindings(bindings + [binding])
    except (OSError, ValueError):
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if recovering:
        return {"ok": True, "code": code}
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        bridge_token,
        build_flashforge_bridge_snapshot(binding, source_instance_id, detail),
    )
    code = _bridge_report_code(status, body)
    if code == "linked":
        # FilamentHub will never accept this printer for this card: undo the link.
        _forget_flashforge_binding(physical_printer_id, bridge_token)
        http_delete_bridge("/printer-bridge/connection", bridge_token)
        return {"ok": False, "code": "linked"}
    # The link itself is saved; a failed first report is retried on refresh.
    return {"ok": True, "code": code}


def send_flashforge_slot_command(connection, provider_index, material, color):
    """Ask the printer to set one station slot; return a failure code or None.

    The firmware answers "Success" even to a command it does not know, so its
    answer proves nothing. The caller reads the slot back.
    """
    try:
        sockaddr = _resolved_lan_address(connection["host"], FLASHFORGE_API_PORT)[3]
        request = _plugin_request(
            flashforge_control_url(sockaddr[0]),
            data=json.dumps(flashforge_slot_command(
                connection["serial"], connection["check_code"], provider_index, material, color
            )).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
            },
            method="POST",
        )
        with _urlopen_authorized(request, FLASHFORGE_READ_TIMEOUT) as response:
            body = _read_response_limited(response)
    except urllib.error.HTTPError:
        return "command_failed"
    except (OSError, ValueError, urllib.error.URLError):
        return "unreachable"
    try:
        answer = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "command_failed"
    if not isinstance(answer, dict) or answer.get("code") != 0:
        return "command_failed"
    return None


def apply_flashforge_slot_material(connection, provider_index, material_type, color_hex, wait=time.sleep):
    """Make one station slot say a spool's material and colour.

    Returns ``(code, detail)``: ``code`` is None only when the printer, read
    again, says what was asked. The colour becomes the nearest of the printer's
    own swatches and the material one of its own names, because it can show
    nothing else. A printer in the middle of a job is left alone.
    """
    detail, _failure = read_flashforge_detail(connection)
    if detail is None:
        return "unreachable", None
    if not flashforge_can_set_slots(detail):
        return "not_applied", detail
    if flashforge_printer(detail)["state"] in ("printing", "paused", "preparing"):
        return "printer_busy", detail
    before = flashforge_slot_settings(detail)
    if provider_index not in before:
        return "slot_not_found", detail
    color = flashforge_palette_color(detail, color_hex)
    if color is None or not isinstance(material_type, str) or not material_type.strip():
        return "spool_facts_unavailable", detail
    material = flashforge_material_name(detail, material_type)
    if material is None:
        return "material_unsupported", detail
    wanted = (material, color)
    if before[provider_index] == wanted:
        return None, detail
    failure = send_flashforge_slot_command(connection, provider_index, material, color)
    if failure:
        return failure, detail
    for check in range(FLASHFORGE_WRITE_CHECKS):
        if check:
            wait(1.0)
        ensure_worker_generation_active()
        current, _failure = read_flashforge_detail(connection)
        if current is None:
            continue
        detail = current
        after = flashforge_slot_settings(current)
        if after.get(provider_index) != wanted:
            continue
        if any(after.get(index) != before[index] for index in before if index != provider_index):
            # The command reached a slot it was not addressed to. Say so rather
            # than call the delivery a success.
            fh_log("Flashforge slot command changed another slot")
            return "verification_failed", detail
        return None, detail
    return "not_applied", detail


def assign_flashforge_slot(
    physical_printer_id, material_system_id, token, commit, connections, deadline
):
    """Deliver one saved assignment to its station slot; return the page result."""
    def failed(code):
        return {"ok": False, "code": code}

    if not token:
        return failed("auth")
    binding = next(
        (
            item for item in _load_flashforge_bindings()
            if item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        ),
        None,
    )
    connection = None if binding is None else _flashforge_binding_connection(binding, connections)
    if connection is None:
        return failed("connection_not_found")
    if time.monotonic() > deadline:
        return failed("expired")
    source_instance_id = plugin_source_instance_id()
    _device, _system, _slot, context_error = _material_commit_context(
        token, source_instance_id, FLASHFORGE_PROVIDER,
        physical_printer_id, material_system_id, commit,
    )
    if context_error:
        return failed(context_error)
    desired = commit.get("desired")
    if desired is None:
        # A slot's material can be replaced, not removed.
        return failed("physical_clear_unsupported")
    if desired.get("spoolId") is None:
        return failed("assignment_incomplete")
    # The spool as the site knows it, asked for with the printer's own link.
    status, body = http_get_bridge_json("/printer-bridge/snapshot", binding["bridge_token"])
    if status == 401:
        _forget_flashforge_binding(physical_printer_id, binding["bridge_token"])
        return failed("connection_not_found")
    snapshot = _decode_json_object(body) if status == 200 else None
    if snapshot is None:
        return failed("server")
    slot = next(
        (
            item for item in snapshot.get("slots") or []
            if isinstance(item, dict)
            and item.get("material_slot_id") == commit.get("materialSlotId")
        ),
        None,
    )
    spool = slot.get("spool") if isinstance(slot, dict) else None
    if (
        slot is None
        or slot.get("index") != commit.get("providerIndex")
        or slot.get("assignment_revision") != commit.get("assignmentRevision")
        or not isinstance(spool, dict)
        or spool.get("id") != desired.get("spoolId")
    ):
        return failed("stale_assignment")
    if time.monotonic() > deadline:
        return failed("expired")
    code, detail = apply_flashforge_slot_material(
        connection, commit["providerIndex"], spool.get("material_type"), spool.get("color_hex")
    )
    if code:
        return failed(code)
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_flashforge_bridge_snapshot(binding, source_instance_id, detail),
    )
    report = _bridge_report_code(status, body)
    if report == "unpaired":
        _forget_flashforge_binding(physical_printer_id, binding["bridge_token"])
    # The slot is set either way; the site just has not been told yet.
    return {"ok": report == "ok", "code": "ok" if report == "ok" else "snapshot_failed"}


def _positive_ids(msg):
    physical_printer_id = msg.get("physicalPrinterId")
    material_system_id = msg.get("materialSystemId")
    if (
        type(physical_printer_id) is int and physical_printer_id > 0
        and type(material_system_id) is int and material_system_id > 0
    ):
        return physical_printer_id, material_system_id
    return None


def handle_flashforge_message(catalog, msg):
    """Run one page request about a Flashforge printer (called on the UI thread)."""
    msg_type = msg.get("type")
    request_id = msg.get("requestId")
    ids = _positive_ids(msg)
    if not (isinstance(request_id, str) and 0 < len(request_id) <= 100 and ids):
        return
    # Host state is copied here, on the UI thread; the worker only does I/O.
    connections = _snapshot_local_flashforge_connections()
    if msg_type == "configure-flashforge":
        check_code = msg.get("checkCode") or ""
        if not (
            _valid_lan_setup_request(msg)
            and isinstance(check_code, str) and len(check_code) <= 64
        ):
            return
        pairing_code = msg["pairingCode"]
        connection_ref = msg.get("connectionRef") or ""
        target, typed_address = _lan_setup_target(FLASHFORGE_PROVIDER, ids[0], msg, connections)

        def job():
            _run_lan_setup(
                catalog, FLASHFORGE_PROVIDER, (request_id, *ids, pairing_code),
                "flashforge-setup-result", FLASHFORGE_WATCH_RUNTIME, typed_address,
                target is not None and (lambda: configure_flashforge_bridge(
                    ids[0], ids[1], pairing_code, connection_ref, target, check_code
                )),
            )
    elif msg_type == "flashforge-assign":
        commit = msg.get("commit")
        if not _valid_immediate_material_commit(commit):
            return
        token = (load_saved_auth() or {}).get("accessToken") or ""
        deadline = time.monotonic() + 20.0

        def job():
            try:
                result = assign_flashforge_slot(
                    ids[0], ids[1], token, commit, connections, deadline
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("Flashforge slot delivery failed: %s" % failure_text(exc))
                result = {"ok": False, "code": "command_failed"}
            catalog._deliver("flashforge-assign-result", requestId=request_id, result=result)
    else:
        def job():
            try:
                code = observe_flashforge_bindings(connections, ids[0], ids[1]).get(
                    ids[0], "unpaired"
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("Flashforge refresh failed: %s" % failure_text(exc))
                code = "invalid"
            catalog._deliver(
                "flashforge-refresh-result",
                requestId=request_id,
                result={"ok": code == "ok", "code": code},
            )
            if code == "ok":
                _wake_usage_watch(FLASHFORGE_WATCH_RUNTIME, (ids[0], ids[1]))

    if BACKGROUND_WORKER.submit(job) is False:
        catalog._deliver(
            _FLASHFORGE_RESULT_TYPES[msg_type],
            requestId=request_id,
            result={"ok": False, "code": "unavailable"},
        )


def refresh_flashforge_bindings_after_sync():
    """Re-read linked Flashforge printers alongside a page-driven sync (UI thread)."""
    if not _load_flashforge_bindings():
        return
    connections = _snapshot_local_flashforge_connections()

    def job():
        try:
            observe_flashforge_bindings(connections)
        except PluginLifecycleStopped:
            raise
        except Exception as exc:
            fh_log("Flashforge refresh failed: %s" % failure_text(exc))

    BACKGROUND_WORKER.submit(job)


# --------------------------------------------------------------------------- #
# Following a print while OrcaSlicer is open
# --------------------------------------------------------------------------- #
# A Flashforge printer measures no filament: a job's usage is the slicer's
# estimate followed by the print progress. Klipper counts what its extruder
# moved. Either way following means reading the printer again and again while
# it prints. One bounded thread per kind of printer does that for every linked
# printer. It asks FilamentHub for the current assignments only while a job is
# being counted, and an idle printer costs the site nothing.
# fh-bundle: filamenthub_usage_books
from filamenthub_usage_books import (
    COUNTER_USAGE_CHECKPOINT_S,
    FINAL_USAGE_REFUSALS,
    capture_counter_usage,
    counter_usage_counted_elsewhere,
    counter_usage_held,
    counter_usage_marked_route,
    counter_usage_route,
    flush_counter_usage,
    refused_usage_event,
    slot_route_proof,
    usage_on_standby,
)
# fh-bundle-end

USAGE_WATCH_PRINTING_SECONDS = 30.0
USAGE_WATCH_IDLE_SECONDS = 120.0
USAGE_WATCH_FIRST_RANGE = (10.0, 60.0)
USAGE_WATCH_JITTER_RATIO = 0.2
USAGE_WATCH_RETRY_SECONDS = 60.0
# After this long without a reading of a job the stretch in between is charged
# to nobody: another helper may have taken the printer over and counted it.
USAGE_WATCH_GAP_SECONDS = 300.0
# A printer OrcaSlicer has not allowed is left alone until the person acts:
# every attempt would be another permission question.
USAGE_WATCH_PERMISSION_BACKOFF_SECONDS = 1800.0
USAGE_WATCH_QUEUE_LIMIT = 512
USAGE_WATCH_BATCH_EVENTS = 32
USAGE_WATCH_JOURNAL_BYTES = 2 * 1024 * 1024
USAGE_WATCH_SNAPSHOT_MIN_SECONDS = 60.0
_BRIDGE_QUIET_STATES = frozenset({"idle", "finished", "failed", "unknown"})
_BRIDGE_TEMPERATURES = (
    "nozzle_temperature", "nozzle_target_temperature", "bed_temperature",
    "bed_target_temperature", "chamber_temperature",
)


def refresh_flashforge_connections():
    """Keep the watcher's copy of Orca's Flashforge connections current (UI thread)."""
    now = time.monotonic()
    with _FLASHFORGE_CONNECTIONS_LOCK:
        checked = _FLASHFORGE_CONNECTIONS["at"]
        if checked is not None and now - checked < FLASHFORGE_CONNECTIONS_MAX_AGE_SECONDS:
            return
        # Also the time of a check that found nothing linked, so that people
        # without a Flashforge printer pay for one small read in five minutes.
        _FLASHFORGE_CONNECTIONS["at"] = now
    if not _load_flashforge_bindings():
        return
    _snapshot_local_flashforge_connections()
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            FLASHFORGE_WATCH_RUNTIME.start()


def _usage_journal(config_file, folder, binding, source_instance_id):
    """Where one link's usage books are kept.

    The bridge token is not part of the name: linking the same printer again
    continues the same numbered sequence of batches on the server.
    """
    name = hashlib.sha256(json.dumps([
        binding["physical_printer_id"], binding["material_system_id"], _bridge_binding_source(binding, source_instance_id),
    ]).encode("utf-8")).hexdigest()
    return os.path.join(os.path.dirname(config_file), folder, name + ".json")


def _load_usage_books(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            books = json.loads(handle.read(USAGE_WATCH_JOURNAL_BYTES + 1))
    except FileNotFoundError:
        return {"version": 1, "next_sequence": 1, "tracker": None, "events": [], "outbox": None}
    except (OSError, ValueError):
        return None
    if (
        isinstance(books, dict)
        and books.get("version") == 1
        and type(books.get("next_sequence")) is int
        and books["next_sequence"] >= 1
        and isinstance(books.get("events"), list)
        and (books.get("tracker") is None or isinstance(books["tracker"], dict))
        and (books.get("outbox") is None or isinstance(books["outbox"], dict))
    ):
        return books
    return None


def _bridge_report_digest(snapshot):
    """What a report says, apart from when it was read.

    The temperatures of a printer that is not printing drift all day and tell
    nobody anything, so they do not make a report new.
    """
    payload = {key: value for key, value in snapshot.items() if key != "observed_at"}
    printer = payload.get("printer") or {}
    if printer.get("state") in _BRIDGE_QUIET_STATES:
        payload["printer"] = {
            key: value for key, value in printer.items() if key not in _BRIDGE_TEMPERATURES
        }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class _UsageWatchRuntime(_BoundedDaemonRuntime):
    """One bounded daemon follows the prints of every linked printer of one kind.

    A subclass reads its printers in ``watch_once`` and says where a link's
    books are kept, which provider it reports as and how a link the site no
    longer accepts is dropped. The books, the queue and the upload are here.
    """

    def __init__(self):
        super().__init__()
        self._books = {}
        self._reported = {}
        self._usage_retry_at = {}
        self._blocked_until = {}
        self._logged = {}

    def _job_estimate(self, books, printer):
        """The slicer's figures for the job on the printer, kept in its books once found."""
        state = printer.get("state")
        if state == "idle":
            return None
        kept = books.get("estimate")
        tracker = books.get("tracker")
        job = printer.get("job_name")
        if not job or state not in _SLICER_ESTIMATE_STATES:
            # The printer does not say what it is doing: the job goes on.
            followed = slicer_estimate_followed(tracker)
            goes_on = followed and job in (None, "", followed)
            return kept if goes_on and isinstance(kept, dict) and kept.get("job") == followed else None
        if (
            isinstance(kept, dict)
            and kept.get("job") == job
            and kept.get("layers") == printer.get("total_layers")
            and isinstance(kept.get("lengths"), list) and kept["lengths"]
            and isinstance(kept.get("switches"), list)
            and len(kept["switches"]) == len(kept["lengths"])
            and isinstance(tracker, dict) and not tracker.get("terminal")
            and tracker.get("file_name") == job
        ):
            # The same job goes on: its figures stay even if the copy of its
            # G-code has made way for newer slices since.
            return kept
        estimate = slicer_job_estimate(job, printer.get("total_layers"))
        if estimate is None:
            books.pop("estimate", None)
        else:
            books["estimate"] = estimate
        return estimate

    def wake(self, key=None):
        """The person just used a printer's card: look now, and ask again if refused.

        ``key`` names that printer, ``(physical_printer_id, material_system_id)``;
        the other printers OrcaSlicer refused stay unasked. Without it every
        printer is asked again.
        """
        with self._lock:
            if key is None:
                self._blocked_until.clear()
            else:
                self._blocked_until.pop(key, None)
        self.start()
        self._wake.set()

    def _run_loop(self):
        # Many plugin instances can start at once after a slicer update; their
        # first automatic reads are spread out. A person's action interrupts it.
        self._wake.wait(random.uniform(*USAGE_WATCH_FIRST_RANGE))
        self._wake.clear()
        while not self._stop.is_set():
            try:
                delay = self.watch_once()
            except PluginLifecycleStopped:
                break
            except Exception as exc:
                if self._stop.is_set():
                    break
                self._log("watch", type(exc).__name__)
                delay = USAGE_WATCH_IDLE_SECONDS
            if delay is None or self._stop.is_set():
                # Nothing is linked: the thread ends until a printer is.
                break
            spread = delay * USAGE_WATCH_JITTER_RATIO
            self._wake.wait(random.uniform(delay - spread, delay + spread))
            self._wake.clear()
        self._retire_current_thread()

    def _log(self, subject, detail):
        if self._logged.get(subject) != detail:
            self._logged[subject] = detail
            if detail is not None:
                fh_log("%s %s: %s" % (self.label, subject, detail))

    def _blocked(self, key, now):
        with self._lock:
            return now < self._blocked_until.get(key, 0.0)

    def _block(self, key, now):
        with self._lock:
            self._blocked_until[key] = now + USAGE_WATCH_PERMISSION_BACKOFF_SECONDS
        self._log("read", "permission")

    def _open_books(self, path, observed_at):
        """A private copy of one link's books, or None when they cannot be read."""
        books = self._books.get(path)
        if books is None:
            books = _load_usage_books(path)
            if books is None:
                # Books that cannot be read are not replaced by empty ones: the
                # numbered sequence they hold is what keeps a batch from being
                # counted twice.
                self._log("usage books", "unreadable")
                return None
        # A failed write must not advance the books kept in memory.
        books = json.loads(json.dumps(books))
        tracker = books.get("tracker")
        read_at = books.pop("read_at", None)
        if isinstance(tracker, dict) and not tracker.get("terminal"):
            now = time.time()
            if (
                isinstance(read_at, (int, float))
                and not 0 <= now - read_at <= USAGE_WATCH_GAP_SECONDS
            ):
                # OrcaSlicer was closed or asleep in the middle of this job.
                self._lost_reading(books, observed_at)
            books["read_at"] = now
        return books

    def _lost_reading(self, books, observed_at):
        """The printer did not answer: hand over what is charged, charge nothing new."""
        # The stretch nobody reads is charged to nobody when readings resume.
        if len(books["events"]) < USAGE_WATCH_QUEUE_LIMIT:
            books["events"].extend(flush_counter_usage(books, observed_at, "disconnect"))
        capture_counter_usage(books, None, None, observed_at, {"reason": "printer_unreachable"})

    def _desired(self, binding):
        """The site's current assignments: ``(desired, linked)``."""
        status, body = http_get_bridge_json("/printer-bridge/snapshot", binding["bridge_token"])
        if status == 401:
            self._forget(binding)
            return None, False
        desired = None
        if status == 200:
            try:
                desired = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                desired = None
        return desired if isinstance(desired, dict) else None, True

    def _settle(self, binding, source_instance_id, path, books):
        """Write the books, then hand the oldest batch to FilamentHub."""
        if books.get("outbox") is None and books["events"]:
            events = books["events"][:USAGE_WATCH_BATCH_EVENTS]
            books["events"] = books["events"][USAGE_WATCH_BATCH_EVENTS:]
            books["outbox"] = {
                "material_system_id": binding["material_system_id"],
                "provider": self._provider(binding),
                "transport": "orca_plugin_lan",
                "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                "sequence": books["next_sequence"],
                "events": [
                    dict(event, event_id="%s:%d" % (event["job_id"], event["segment_sequence"]))
                    for event in events
                ],
            }
        if not self._write(path, books):
            return False
        pending = books.get("outbox")
        if pending is None or time.monotonic() < self._usage_retry_at.get(path, 0.0):
            return True
        if self._stop.is_set():
            return True
        status, body, retry_after = http_post_bridge_json(
            "/printer-bridge/usage-batches", binding["bridge_token"], _usage_batch_now(pending)
        )
        try:
            answer = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, ValueError):
            answer = {}
        if (
            status == 200
            and isinstance(answer, dict)
            and answer.get("accepted") is True
            and answer.get("ack_sequence") == pending["sequence"]
        ):
            self._write(path, dict(books, outbox=None, next_sequence=pending["sequence"] + 1))
            self._usage_retry_at.pop(path, None)
            self._log("usage upload", None)
            return True
        if status == 401:
            self._forget(binding)
            return False
        kept = _set_aside_refused_usage(books, body) if status in {404, 409, 422} else None
        if kept is not None:
            self._write(path, kept)
            return True
        expected = _bridge_expected_sequence(status, body)
        if expected is not None and expected > pending["sequence"]:
            self._write(path, dict(
                books, outbox=dict(pending, sequence=expected), next_sequence=expected
            ))
        self._usage_retry_at[path] = time.monotonic() + max(
            USAGE_WATCH_RETRY_SECONDS, retry_after or 0
        )
        self._log("usage upload", "HTTP %s" % status)
        return True

    def _report(self, binding, key, snapshot, now):
        """Tell FilamentHub what the printer says, when that is news."""
        digest = _bridge_report_digest(snapshot)
        previous_digest, reported_at = self._reported.get(key, (None, None))
        if digest == previous_digest or (
            reported_at is not None and now - reported_at < USAGE_WATCH_SNAPSHOT_MIN_SECONDS
        ):
            return
        if self._stop.is_set():
            return
        status, body, _retry_after = http_post_bridge_json(
            "/printer-bridge/snapshot", binding["bridge_token"], snapshot
        )
        code = _bridge_report_code(status, body)
        if code == "unpaired":
            self._forget(binding)
        elif code == "ok":
            self._reported[key] = (digest, now)
        else:
            # Tried: not again before the usual interval.
            self._reported[key] = (previous_digest, now)

    def _write(self, path, books):
        if self._books.get(path) == books:
            return True
        try:
            write_json_atomic(path, books, mode=0o600)
        except OSError as exc:
            self._log("usage books", type(exc).__name__)
            return False
        self._books[path] = books
        self._log("usage books", None)
        return True


class FlashforgeWatchRuntime(_UsageWatchRuntime):
    """Follows the prints of every linked Flashforge printer."""

    thread_name = "filamenthub-flashforge-watch"
    label = "Flashforge"

    def _provider(self, binding):
        return FLASHFORGE_PROVIDER

    def _forget(self, binding):
        _forget_flashforge_binding(binding["physical_printer_id"], binding["bridge_token"])

    def watch_once(self):
        """Read every linked printer once; return the wait before the next round."""
        bindings = _load_flashforge_bindings()
        if not bindings:
            return None
        with _FLASHFORGE_CONNECTIONS_LOCK:
            connections = _FLASHFORGE_CONNECTIONS["items"]
        if connections is None:
            # Not copied from OrcaSlicer yet in this session.
            return USAGE_WATCH_IDLE_SECONDS
        source_instance_id = plugin_source_instance_id()
        printing = False
        for binding in bindings:
            if self._stop.is_set():
                break
            if self._watch(binding, connections, source_instance_id):
                printing = True
        return USAGE_WATCH_PRINTING_SECONDS if printing else USAGE_WATCH_IDLE_SECONDS

    def _watch(self, binding, connections, source_instance_id):
        """Follow one printer; return whether it is in the middle of a job."""
        key = (binding["physical_printer_id"], binding["material_system_id"])
        now = time.monotonic()
        if self._blocked(key, now):
            return False
        connection = _flashforge_binding_connection(binding, connections)
        if connection is None:
            return False
        path = _usage_journal(
            FLASHFORGE_CONFIG_FILE, "flashforge_usage", binding, source_instance_id
        )
        observed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        books = self._open_books(path, observed_at)
        if books is None:
            return False
        if isinstance(books.get("tracker"), dict):
            # Books written before the source was recorded: every Flashforge
            # figure is the slicer's.
            books["tracker"].setdefault("estimate_source", "slicer_progress")
        detail, failure = read_flashforge_detail(connection)
        if self._stop.is_set():
            return False
        if detail is None:
            if failure == "permission":
                self._block(key, now)
            self._lost_reading(books, observed_at)
            self._settle(binding, source_instance_id, path, books)
            return False
        slots, _complete = flashforge_slots(detail)
        usage = flashforge_usage(detail)
        tracker = books.get("tracker")
        in_job = usage is not None and usage["state"] in ("printing", "paused")
        counting = in_job or (isinstance(tracker, dict) and not tracker.get("terminal"))
        if not counting:
            capture_counter_usage(books, usage, None, observed_at, job_prefix="flashforge")
        else:
            desired, linked = self._desired(binding)
            if not linked:
                return False
            held, held_issue = counter_usage_held(
                desired, len(books["events"]) >= USAGE_WATCH_QUEUE_LIMIT
            )
            if held:
                # No spool can be named here, or another helper deducts it.
                capture_counter_usage(books, None, None, observed_at, held_issue)
            else:
                route, issue = counter_usage_route(slots, desired)
                books["events"].extend(capture_counter_usage(
                    books, usage, route, observed_at, issue, "flashforge"
                ))
        if not self._settle(binding, source_instance_id, path, books):
            return in_job
        self._report(
            binding, key, build_flashforge_bridge_snapshot(binding, source_instance_id, detail), now
        )
        return in_job


FLASHFORGE_WATCH_RUNTIME = FlashforgeWatchRuntime()


def _wake_usage_watch(runtime, key=None):
    """Start or hurry a watcher, only from the currently loaded plugin.

    ``key`` is the printer the person acted on, see ``_UsageWatchRuntime.wake``.
    """
    with _PLUGIN_RUNTIME_LOCK:
        expected_epoch = _PLUGIN_RUNTIME_EPOCH
    worker = globals().get("BACKGROUND_WORKER")
    authorize = getattr(worker, "authorize_external_operation", None)
    if callable(authorize):
        authorize()
    else:
        ensure_worker_generation_active()
    # Unload either follows this short wake and stops the watcher, or wins
    # first and makes this call a no-op; a later reload has another epoch.
    with _PLUGIN_RUNTIME_LOCK:
        if not _PLUGIN_RUNTIME_ACTIVE or _PLUGIN_RUNTIME_EPOCH != expected_epoch:
            return False
        runtime.wake(key)
        return True


class _SlicerEstimateWatchRuntime(_UsageWatchRuntime):
    """Follows printers read through OrcaSlicer's connection, one job at a time.

    A printer that counts no filament is charged the slicer's estimate of the
    job; one that does (``_own_usage``) is charged its own count.

    A subclass names the links it follows (``_bindings``), the OrcaSlicer
    connections it works from (``_connections``, None until they are copied),
    how one printer is read into a bridge report (``_read``) and where its
    books are kept (``_books_config``, ``books_folder``). The figures come
    from the plugin's own copy of the job's G-code, so only a job sliced in
    this OrcaSlicer is charged; another one ends as not counted, with the
    reason. For a printer that counts, they only say where the filament
    changed. A printer whose report does not offer "consumption" is only
    reported.
    """

    books_folder = "usage"
    job_prefix = "job"

    def watch_once(self):
        """Read every linked printer once; return the wait before the next round."""
        bindings = self._bindings()
        if not bindings:
            return None
        connections = self._connections()
        if connections is None:
            # Not copied from OrcaSlicer yet in this session.
            return USAGE_WATCH_IDLE_SECONDS
        source_instance_id = plugin_source_instance_id()
        printing = False
        for binding in bindings:
            if self._stop.is_set():
                break
            if self._watch(binding, connections, source_instance_id):
                printing = True
        return USAGE_WATCH_PRINTING_SECONDS if printing else USAGE_WATCH_IDLE_SECONDS

    def _watch(self, binding, connections, source_instance_id):
        """Follow one printer; return whether it is in the middle of a job."""
        key = (binding["physical_printer_id"], binding["material_system_id"])
        now = time.monotonic()
        if self._blocked(key, now) or not connections:
            return False
        path = _usage_journal(self._books_config(), self.books_folder, binding, source_instance_id)
        observed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        # Books that cannot be read stop the counting, not the reports.
        books = self._open_books(path, observed_at)
        snapshot, failure = self._read(binding, connections, source_instance_id)
        if self._stop.is_set():
            return False
        if snapshot is None:
            if failure == "permission":
                self._block(key, now)
            self._log("read", failure)
            if books is not None:
                self._lost_reading(books, observed_at)
                self._settle(binding, source_instance_id, path, books)
            return False
        self._log("read", None)
        printer = snapshot["printer"]
        in_job = printer.get("state") in ("preparing", "printing", "paused", "attention")
        if books is not None and "consumption" in snapshot["capabilities"]:
            counted = slicer_estimate_ended_unseen(
                books, printer, self._ended_job_state(binding), time.time()
            )
            if not self._count(binding, books, counted, snapshot["slots"], observed_at):
                return False
            if not self._settle(binding, source_instance_id, path, books):
                return in_job
        self._report(binding, key, snapshot, now)
        return in_job

    def _ended_job_state(self, binding):
        """How the printer says its last job ended, where it says so while idle."""
        return None

    def _own_usage(self, binding):
        """The printer's own count of its job's filament in this reading, or None."""
        return None

    def _count(self, binding, books, printer, slots, observed_at):
        """Advance one printer's books; False when the site no longer knows the link."""
        tracker = books.get("tracker")
        estimate = self._job_estimate(books, printer)
        usage, mark = slicer_estimate_usage(printer, estimate, tracker)
        own = self._own_usage(binding)
        open_job = isinstance(tracker, dict) and not tracker.get("terminal")
        measured = own is not None and not own.get("uncounted") and not (
            # A job begun on the slicer's figures ends on them.
            open_job and tracker.get("estimate_source")
        )
        if measured:
            if own["state"] == "standby" and usage is not None and usage["state"] != "standby":
                # The job ended unseen: it is closed with what was counted.
                own = dict(
                    own, state=usage["state"], file_name=usage["file_name"],
                    filament_used_mm=tracker["counter_mm"],
                )
            usage = own
        elif usage is not None:
            # These printers report no time printed; the parts of a long job
            # are told apart by this clock.
            usage["clock_s"] = time.time()
        in_job = usage is not None and usage["state"] in ("printing", "paused")
        if not (in_job or open_job):
            capture_counter_usage(books, usage, None, observed_at, job_prefix=self.job_prefix)
            return True
        desired, linked = self._desired(binding)
        if not linked:
            return False
        held, held_issue = counter_usage_held(
            desired, len(books["events"]) >= USAGE_WATCH_QUEUE_LIMIT
        )
        if held:
            # No spool can be named here, or another helper deducts it.
            capture_counter_usage(books, None, None, observed_at, held_issue)
            return True
        if estimate is None and not measured:
            route, issue = None, {"reason": "print_not_sliced_here"}
        else:
            route, issue = counter_usage_route(slots, desired)
            if route is not None and estimate is not None:
                route = dict(route, feed_mark=mark)
        books["events"].extend(capture_counter_usage(
            books, usage, route, observed_at, issue, self.job_prefix
        ))
        return True


# --------------------------------------------------------------------------- #
# Filament usage of a Klipper printer, through Moonraker
# --------------------------------------------------------------------------- #
# The plugin already reaches a Klipper printer through a connection the person
# bound to its card on FilamentHub. With that it asks the site for a usage
# link of its own: a bridge token kept in a private file next to the reference
# of the connection. The printer's address and API key are not kept: they are
# taken from OrcaSlicer at each sync and stay in memory.
MAX_MOONRAKER_USAGE_LINKS = 32
# Where Moonraker's own Spoolman link points is read again this often: while a
# job is counted, and while nothing prints.
MOONRAKER_USAGE_CONFIG_SECONDS = 300.0
MOONRAKER_USAGE_CONFIG_IDLE_SECONDS = 1800.0
# While this plugin counts a job it tells the site so this often; the site
# hands the printer to another helper only after a longer silence.
MOONRAKER_USAGE_HEARTBEAT_SECONDS = 60.0
_MOONRAKER_USAGE_LOCK = threading.RLock()
_MOONRAKER_USAGE_CONNECTIONS = {}
# Printer cards the site refused a usage link for; not asked again this session.
_MOONRAKER_USAGE_REFUSED = set()
_MOONRAKER_USAGE_SYSTEMS = frozenset({"happy_hare", "legacy", "manual"})


def _load_moonraker_usage_links():
    try:
        with open(MOONRAKER_USAGE_CONFIG_FILE, "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_MOONRAKER_USAGE_LINKS:
        return []
    links = []
    for item in items:
        if not (
            isinstance(item, dict)
            and type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and item.get("provider") in MOONRAKER_USAGE_PROVIDERS
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and isinstance(item.get("connection_ref"), str)
            and 0 < len(item["connection_ref"]) <= 200
        ):
            continue
        links.append({
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "provider": item["provider"],
            "bridge_token": item["bridge_token"],
            "connection_ref": item["connection_ref"],
            **_bridge_binding_source_field(item),
        })
    return links


def _save_moonraker_usage_links(links):
    write_json_atomic(
        MOONRAKER_USAGE_CONFIG_FILE, {"version": 1, "printers": links}, mode=0o600
    )


def _forget_moonraker_usage_link(physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _MOONRAKER_USAGE_LOCK:
        links = _load_moonraker_usage_links()
        kept = [
            item for item in links
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(links):
            _save_moonraker_usage_links(kept)


def _request_moonraker_usage_link(token, source_instance_id, physical_printer_id, system_id):
    """Ask FilamentHub for one printer's usage link; None when it gives none."""
    status, body = http_post_json(
        "/printer-bridge/klipper-usage-link",
        token,
        {
            "physical_printer_id": physical_printer_id,
            "material_system_id": system_id,
            "source_instance_id": source_instance_id,
            "plugin_version": PLUGIN_VERSION,
            # "consumption" is added by the watcher once it has seen that
            # Moonraker does not report this printer's prints itself.
            "capabilities": moonraker_usage_capabilities(True),
        },
    )
    granted = _decode_json_object(body) if status == 200 else None
    if (
        not isinstance(granted, dict)
        or not _valid_fresh_bridge_token(granted.get("bridge_token"))
        or granted.get("provider") not in MOONRAKER_USAGE_PROVIDERS
    ):
        return None, status
    if (
        granted.get("physical_printer_id") != physical_printer_id
        or granted.get("material_system_id") != system_id
    ):
        revoke_fresh_bridge_token(granted["bridge_token"])
        return None, status
    return {
        "physical_printer_id": physical_printer_id,
        "material_system_id": system_id,
        "provider": granted["provider"],
        "bridge_token": granted["bridge_token"],
    }, status


def link_moonraker_usage(token, inventory, local_connections):
    """Keep one usage link per Klipper printer this OrcaSlicer reaches (worker thread).

    ``inventory`` is the account's printers as the site lists them for this
    installation. A link whose printer card is no longer there belongs to
    another account or a deleted card: it is given back.
    """
    source_instance_id = inventory["source_instance_id"]
    reached = {}
    for device in inventory["printers"]:
        physical_printer_id = device.get("id")
        if type(physical_printer_id) is not int:
            continue
        system = next(
            (
                item for item in device.get("material_systems") or []
                if isinstance(item, dict)
                and type(item.get("id")) is int
                and item.get("provider") in _MOONRAKER_USAGE_SYSTEMS
            ),
            None,
        )
        connection, _error = _bound_local_connection(device, local_connections)
        if system is None or connection is None:
            continue
        reached[physical_printer_id] = (system["id"], connection)
    account_printers = {
        device.get("id") for device in inventory["printers"] if isinstance(device, dict)
    }
    with _MOONRAKER_USAGE_LOCK:
        links = _load_moonraker_usage_links()
        kept = []
        for link in links:
            if link["physical_printer_id"] in account_printers:
                kept.append(link)
            else:
                _MOONRAKER_USAGE_CONNECTIONS.pop(link["connection_ref"], None)
                revoke_fresh_bridge_token(link["bridge_token"])
        changed = len(kept) != len(links)
        for physical_printer_id, (system_id, connection) in reached.items():
            connection_ref = connection["connection_ref"]
            _MOONRAKER_USAGE_CONNECTIONS[connection_ref] = {
                "print_host": connection["print_host"],
                "api_key": connection.get("api_key") or "",
            }
            known = next(
                (item for item in kept if item["physical_printer_id"] == physical_printer_id),
                None,
            )
            if known is not None and known["material_system_id"] == system_id:
                if known["connection_ref"] != connection_ref:
                    known["connection_ref"] = connection_ref
                    changed = True
                continue
            if (
                (physical_printer_id, system_id) in _MOONRAKER_USAGE_REFUSED
                or (known is None and len(kept) >= MAX_MOONRAKER_USAGE_LINKS)
            ):
                continue
            link, status = _request_moonraker_usage_link(
                token, source_instance_id, physical_printer_id, system_id
            )
            if link is None:
                if status in (404, 409, 422):
                    # No such feed for usage, or a site that predates this link.
                    _MOONRAKER_USAGE_REFUSED.add((physical_printer_id, system_id))
                continue
            link["connection_ref"] = connection_ref
            MOONRAKER_WATCH_RUNTIME.relinked((physical_printer_id, system_id))
            if known is not None:
                kept.remove(known)
                revoke_fresh_bridge_token(known["bridge_token"])
            kept.append(link)
            changed = True
        if changed:
            _save_moonraker_usage_links(kept)
    if kept:
        with _PLUGIN_RUNTIME_LOCK:
            if _PLUGIN_RUNTIME_ACTIVE:
                MOONRAKER_WATCH_RUNTIME.start()
    return len(kept)


def recover_moonraker_usage_link(code, provider, physical_printer_id, system_id, token, connections):
    """Redeem only after this installation has an explicit local route to the printer."""
    local_source = plugin_source_instance_id()
    inventory, error = _plugin_material_server_inventory(token, source_instance_id=local_source)
    if error or inventory is None:
        return {"ok": False, "code": error or "server"}
    device = next((item for item in inventory["printers"] if item.get("id") == physical_printer_id), None)
    if device is None:
        return {"ok": False, "code": "connection_not_found"}
    system = next((
        item for item in device.get("material_systems") or []
        if isinstance(item, dict) and item.get("id") == system_id
    ), {})
    expected_provider = system.get("provider")
    if expected_provider == "manual" and system.get("kind") == "direct_feed":
        expected_provider = "legacy"
    if not system or expected_provider != provider:
        return {"ok": False, "code": "connection_not_found"}
    connection, error = _bound_local_connection(device, connections)
    if connection is None:
        return {"ok": False, "code": error or "connection_not_found"}

    with _MOONRAKER_USAGE_LOCK:
        links = _load_moonraker_usage_links()
        previous = _find_local_bridge_binding(links, physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != system_id or previous["provider"] != provider
        ):
            return {"ok": False, "code": "connection_not_found"}
        if previous is None and len(links) >= MAX_MOONRAKER_USAGE_LINKS:
            return {"ok": False, "code": "pairing"}
        expected_source = _bridge_binding_source(previous, local_source) if previous else None
        recovered = _recover_orca_bridge(code, provider, physical_printer_id, system_id, expected_source)
        if recovered is None:
            return {"ok": False, "code": "pairing"}
        bridge_token = recovered["bridge_token"]
        connection_ref = connection["connection_ref"]
        binding = {
            "physical_printer_id": physical_printer_id,
            "material_system_id": system_id,
            "provider": provider,
            "bridge_token": bridge_token,
            "bridge_source_instance_id": recovered["source_instance_id"],
            "connection_ref": connection_ref,
        }
        try:
            _save_moonraker_usage_links([item for item in links if item is not previous] + [binding])
        except (OSError, ValueError):
            return {"ok": False, "code": "pairing"}
        _MOONRAKER_USAGE_CONNECTIONS[connection_ref] = {
            "print_host": connection["print_host"],
            "api_key": connection.get("api_key") or "",
        }
        _MOONRAKER_USAGE_REFUSED.discard((physical_printer_id, system_id))
    MOONRAKER_WATCH_RUNTIME.relinked((physical_printer_id, system_id))
    _wake_usage_watch(MOONRAKER_WATCH_RUNTIME, (physical_printer_id, system_id))
    return {"ok": True, "code": "ok"}


class MoonrakerWatchRuntime(_UsageWatchRuntime):
    """Follows the prints of every Klipper printer with a usage link."""

    thread_name = "filamenthub-moonraker-watch"
    label = "Moonraker"

    def __init__(self):
        super().__init__()
        self._server_config = {}
        self._said = {}

    def _provider(self, binding):
        return binding["provider"]

    def _forget(self, binding):
        _forget_moonraker_usage_link(binding["physical_printer_id"], binding["bridge_token"])

    def watch_once(self):
        """Read every linked printer once; return the wait before the next round."""
        links = _load_moonraker_usage_links()
        if not links:
            return None
        with _MOONRAKER_USAGE_LOCK:
            connections = dict(_MOONRAKER_USAGE_CONNECTIONS)
        source_instance_id = plugin_source_instance_id()
        counting = False
        for link in links:
            if self._stop.is_set():
                break
            # A printer no sync has reached in this session has no address yet.
            connection = connections.get(link["connection_ref"])
            if connection is not None and self._watch(link, connection, source_instance_id):
                counting = True
        return USAGE_WATCH_PRINTING_SECONDS if counting else USAGE_WATCH_IDLE_SECONDS

    def _watch(self, link, connection, source_instance_id):
        """Follow one printer; return whether this plugin is counting its job."""
        key = (link["physical_printer_id"], link["material_system_id"])
        now = time.monotonic()
        if self._blocked(key, now):
            return False
        path = _usage_journal(
            MOONRAKER_USAGE_CONFIG_FILE, "moonraker_usage", link, source_instance_id
        )
        observed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        books = self._open_books(path, observed_at)
        if books is None:
            return False
        status, body, error = _moonraker_json(
            connection,
            "/printer/objects/query",
            {"objects": moonraker_usage_query(link["provider"])},
        )
        if self._stop.is_set():
            return False
        if status != 200:
            if error == HOST_PERMISSION_PENDING:
                self._block(key, now)
            self._lost_reading(books, observed_at)
            self._settle(link, source_instance_id, path, books)
            return False
        result = body.get("result")
        status_map = result.get("status") if isinstance(result, dict) else None
        usage = moonraker_usage(status_map)
        printer = moonraker_printer(status_map)
        happy_hare = None
        if link["provider"] == "happy_hare":
            try:
                happy_hare = parse_happy_hare_status(status_map)
            except ValueError:
                # Without the MMU's answer the feeding gate is unknown.
                usage = None
        tracker = books.get("tracker")
        in_job = usage is not None and usage["state"] in ("printing", "paused")
        counting = in_job or (isinstance(tracker, dict) and not tracker.get("terminal"))
        reports_itself = self._moonraker_reports_itself(key, connection, counting, now)
        if self._stop.is_set():
            return False
        counting_here = in_job and not reports_itself
        # Said first: the site names this plugin the one that deducts only once
        # it knows the plugin can.
        if not self._say(link, source_instance_id, key, reports_itself, counting_here, now):
            return False
        if reports_itself or usage is None:
            # Moonraker reports this print to FilamentHub itself, or nothing
            # can be read: this stretch is not charged here, now or later.
            capture_counter_usage(books, None, None, observed_at)
        elif not counting:
            capture_counter_usage(books, usage, None, observed_at, job_prefix="moonraker")
        else:
            desired, linked = self._desired(link)
            if not linked:
                return False
            held, held_issue = counter_usage_held(
                desired, len(books["events"]) >= USAGE_WATCH_QUEUE_LIMIT
            )
            if held:
                # No spool can be named here, or Moonraker itself or another
                # helper deducts it.
                capture_counter_usage(books, None, None, observed_at, held_issue)
            else:
                route, issue = counter_usage_route(
                    moonraker_feed_slots(
                        happy_hare, desired, moonraker_loaded_slot(status_map)
                    ),
                    desired,
                )
                route, issue = counter_usage_marked_route(
                    route,
                    issue,
                    moonraker_feed_mark(status_map),
                    moonraker_feed_switches(happy_hare, status_map),
                )
                books["events"].extend(capture_counter_usage(
                    books, usage, route, observed_at, issue, "moonraker"
                ))
        if printer is not None and self._server_config.get(key, (None, None, False))[2]:
            # Moonraker counts this printer's usage for the site; while it
            # cannot reach the site, nobody does, and the person must see that.
            status, body, _error = _moonraker_json(connection, "/server/spoolman/status")
            connected = moonraker_spoolman_link(body.get("result") if status == 200 else None)
            if connected is not None:
                printer["spoolman_connected"] = connected
        if self._settle(link, source_instance_id, path, books) and printer is not None:
            self._report(link, key, {
                "material_system_id": link["material_system_id"],
                "provider": link["provider"],
                "transport": "orca_plugin_lan",
                "source_instance_id": _bridge_binding_source(link, source_instance_id),
                "observed_at": observed_at,
                "printer": printer,
            }, now)
        return counting_here

    def _moonraker_reports_itself(self, key, connection, counting, now):
        """Whether Moonraker's own Spoolman link reports to FilamentHub.

        Moonraker's ``/server/config`` is read for that one answer. Nothing else
        of it is looked at, and only the answer is kept, in memory. An answer
        that could not be read is asked for again at the next reading.
        """
        known = self._server_config.get(key)
        max_age = MOONRAKER_USAGE_CONFIG_SECONDS if counting else MOONRAKER_USAGE_CONFIG_IDLE_SECONDS
        if known is not None and now - known[1] < max_age:
            return known[0]
        status, body, _error = _moonraker_json(connection, "/server/config")
        spoolman = moonraker_spoolman_server(body.get("result") if status == 200 else None)
        answer = moonraker_reports_usage_itself(spoolman, {
            (urllib.parse.urlsplit(site).hostname or "").lower() for site in _own_site_urls()
        })
        if spoolman is not None:
            # The third item: the [spoolman] address is FilamentHub's for sure.
            self._server_config[key] = (answer, now, answer and spoolman["server"] is not None)
        return answer

    def _say(self, link, source_instance_id, key, reports_itself, counting_here, now):
        """Tell FilamentHub whether this link deducts, and that it is on duty.

        Returns False when the site no longer accepts the link.
        """
        capabilities = moonraker_usage_capabilities(reports_itself)
        said = self._said.get(key)
        if said is not None and said[0] == capabilities and (
            not counting_here or now - said[1] < MOONRAKER_USAGE_HEARTBEAT_SECONDS
        ):
            return True
        if self._stop.is_set():
            return True
        status, _body, _retry_after = http_post_bridge_json(
            "/printer-bridge/heartbeat",
            link["bridge_token"],
            {
                "material_system_id": link["material_system_id"],
                "provider": link["provider"],
                "transport": "orca_plugin_lan",
                "source_instance_id": _bridge_binding_source(link, source_instance_id),
                "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "capabilities": capabilities,
                "provider_reachable": True,
            },
        )
        if status == 401:
            self._forget(link)
            return False
        if status == 200:
            self._said[key] = (capabilities, now)
        else:
            # Tried: not again before the usual interval.
            self._said[key] = (said[0] if said is not None else None, now)
        return True

    def relinked(self, key):
        """A new link starts with no capability to deduct: say it again."""
        self._said.pop(key, None)


MOONRAKER_WATCH_RUNTIME = MoonrakerWatchRuntime()


# --------------------------------------------------------------------------- #
# Anycubic Kobra 3 / S1 / X through OrcaSlicer's own printer profile
# --------------------------------------------------------------------------- #
# OrcaSlicer keeps the printer's address in its connection settings, under
# whatever host type the person chose (the vendor profiles say Octo/Klipper),
# so the printer is found by the model of its profile. With LAN mode on, the
# printer hands out the login of its MQTT broker to a signed request; nothing
# from that answer is kept. The plugin's private file holds only the
# FilamentHub bridge token, the printer's serial number that selects the Orca
# connection, and the account-scoped identity evidence.
#
# The printer is read when the person connects it, opens its card or syncs,
# and while OrcaSlicer is open a watcher reports its state. The plugin only
# reads: it sends the printer no command.
# fh-bundle: filamenthub_anycubic
from filamenthub_anycubic import (
    ANYCUBIC_CAPABILITIES,
    ANYCUBIC_EXTERNAL_INDEX,
    ANYCUBIC_IDENTITY_KIND,
    ANYCUBIC_INFO_PORT,
    ANYCUBIC_MAX_BOXES,
    ANYCUBIC_MAX_JOB_LENGTH_MM,
    ANYCUBIC_MAX_MESSAGE_BYTES,
    ANYCUBIC_MODELS,
    ANYCUBIC_PROVIDER,
    ANYCUBIC_QUERIES,
    ANYCUBIC_SLOTS_PER_BOX,
    ANYCUBIC_TOPIC_PREFIX,
    anycubic_aes_cbc_decrypt,
    anycubic_ctrl_url,
    anycubic_info,
    anycubic_info_url,
    anycubic_merge_boxes,
    anycubic_printer,
    anycubic_profile,
    anycubic_query,
    anycubic_report,
    anycubic_report_filter,
    anycubic_serial,
    anycubic_session,
    anycubic_sign,
    anycubic_slots,
    anycubic_usage,
)
# fh-bundle-end

MAX_ANYCUBIC_BRIDGES = 32
ANYCUBIC_READ_TIMEOUT = 8.0
# How long the printer is given to answer the three requests, and how much
# longer once its state has arrived: a printer without an ACE unit never
# answers for one, and one with a unit never answers for the spool holder.
ANYCUBIC_REPLY_SECONDS = 4.0
ANYCUBIC_AFTER_INFO_SECONDS = 1.5
ANYCUBIC_CONNECTIONS_MAX_AGE_SECONDS = 300.0
_ANYCUBIC_CONNECTIONS = {"items": None, "at": None}
_ANYCUBIC_CONNECTIONS_LOCK = threading.Lock()
# Which serial number answered at an address last time, so a linked printer
# is asked first where it was found.
_ANYCUBIC_KNOWN_HOSTS = {}
ANYCUBIC_MESSAGES = frozenset({"configure-anycubic", "anycubic-refresh"})
_ANYCUBIC_RESULT_TYPES = {
    "configure-anycubic": "anycubic-setup-result",
    "anycubic-refresh": "anycubic-refresh-result",
}
_ANYCUBIC_CONFIG_LOCK = threading.RLock()


class _AnycubicNoRedirect(urllib.request.HTTPRedirectHandler):
    """A printer's request ends at the printer: a redirect is an invalid answer."""

    def redirect_request(self, *args, **kwargs):
        return None


def _snapshot_local_anycubic_connections():
    """Copy Anycubic connections from Orca's user printer presets (UI thread).

    The result stays in memory: it is never written by the plugin and never
    sent to FilamentHub.
    """
    connections = []
    try:
        printers = orca.host.preset_bundle().printers
        for index in range(printers.size()):
            preset = printers.preset(index)
            try:
                if not bool(preset.is_user()):
                    continue
            except Exception:
                continue
            if not anycubic_profile(_preset_scalar(_preset_config_value(preset, "printer_model"))):
                continue
            # The printer's ports are fixed; only the host is taken from print_host.
            host = creality_host(_preset_scalar(_preset_config_value(preset, "print_host")))
            if host:
                connections.append({"label": str(preset.name or "")[:200], "host": host})
    except Exception as exc:
        fh_log("local Anycubic scan failed: %s" % failure_text(exc))
    else:
        connections = _with_typed_connections(ANYCUBIC_PROVIDER, connections)
        # Only a completed scan replaces what the watcher works from.
        with _ANYCUBIC_CONNECTIONS_LOCK:
            _ANYCUBIC_CONNECTIONS["items"] = [dict(item) for item in connections]
            _ANYCUBIC_CONNECTIONS["at"] = time.monotonic()
    return connections


def anycubic_printers(connections, source_instance_id):
    """Reduce Orca presets to distinct printers with an opaque local reference."""
    printers = {}
    for connection in connections or []:
        ref = "ac_" + hashlib.sha256(
            (source_instance_id + "\0" + connection["host"].lower()).encode("utf-8")
        ).hexdigest()[:32]
        printers.setdefault(ref, dict(connection, connection_ref=ref))
    return list(printers.values())


def _load_anycubic_bindings():
    try:
        with open(ANYCUBIC_CONFIG_FILE, "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_ANYCUBIC_BRIDGES:
        return []
    bindings = []
    for item in items:
        identity = item.get("device_identity") if isinstance(item, dict) else None
        if not (
            isinstance(item, dict)
            and type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and anycubic_serial(item.get("serial"))
            and isinstance(identity, dict)
            and identity.get("kind") == ANYCUBIC_IDENTITY_KIND
            and re.fullmatch(r"[0-9a-f]{64}", str(identity.get("token") or ""))
        ):
            continue
        bindings.append({
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "bridge_token": item["bridge_token"],
            **_bridge_binding_source_field(item),
            "serial": item["serial"],
            "device_identity": {"kind": identity["kind"], "token": identity["token"]},
        })
    return bindings


def _save_anycubic_bindings(bindings):
    write_json_atomic(
        ANYCUBIC_CONFIG_FILE, {"version": 1, "printers": bindings}, mode=0o600
    )


def _forget_anycubic_binding(physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _ANYCUBIC_CONFIG_LOCK:
        bindings = _load_anycubic_bindings()
        kept = [
            item for item in bindings
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(bindings):
            _save_anycubic_bindings(kept)


def _anycubic_http_json(url, method="GET"):
    """One request to the printer: ``(body, failure)``. Redirects are refused."""
    request = _plugin_request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
        },
        method=method,
    )
    opener = urllib.request.build_opener(_AnycubicNoRedirect)
    try:
        with external_operation():
            response = opener.open(request, timeout=ANYCUBIC_READ_TIMEOUT)
        with response:
            body = _read_response_limited(response)
    except urllib.error.HTTPError:
        return None, "invalid"
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    try:
        return json.loads(body.decode("utf-8")), None
    except (UnicodeDecodeError, ValueError):
        return None, "invalid"


def read_anycubic_info(connection):
    """Read one printer's ``/info``; return ``(info, failure)``.

    The request goes only to a private or link-local address resolved once,
    over plain HTTP because the firmware offers nothing else. With LAN mode
    off, ``info`` still names the serial number when the printer gave one.
    """
    try:
        sockaddr = _resolved_lan_address(connection["host"], ANYCUBIC_INFO_PORT)[3]
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    body, failure = _anycubic_http_json(anycubic_info_url(sockaddr[0]))
    if failure:
        return None, failure
    info, failure = anycubic_info(body)
    if info is not None:
        info["address"] = sockaddr[0]
    return info, failure


def _anycubic_publish(sock, topic, text):
    packet = _mqtt_field(topic.encode("utf-8")) + text.encode("utf-8")
    with external_operation():
        sock.sendall(b"\x30" + _mqtt_len(len(packet)) + packet)


def _anycubic_tls_context():
    # The printer presents a certificate of its own that nothing can vouch
    # for, and its login came over plain HTTP in the same network.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _anycubic_mqtt_reading(info, session):
    """Ask the printer's broker for its state, units and holder: ``(reading, failure)``."""
    address = info["address"]
    try:
        family, socktype, proto, sockaddr = _resolved_lan_address(address, session["port"])
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    deadline = time.monotonic() + ANYCUBIC_READ_TIMEOUT
    raw = socket.socket(family, socktype, proto)
    raw.settimeout(ANYCUBIC_READ_TIMEOUT)
    sock = raw
    reading = {"info": None, "boxes": None, "holder": None}
    try:
        with external_operation():
            raw.connect(sockaddr)
        with external_operation():
            sock = _anycubic_tls_context().wrap_socket(raw, server_hostname=None)
        client_id = ("fhub-" + secrets.token_hex(6)).encode("ascii")
        connect = (
            _mqtt_field(b"MQTT") + bytes([4, 0xC2]) + struct.pack("!H", 30)
            + _mqtt_field(client_id)
            + _mqtt_field(session["username"].encode("utf-8"))
            + _mqtt_field(session["password"].encode("utf-8"))
        )
        with external_operation():
            sock.sendall(b"\x10" + _mqtt_len(len(connect)) + connect)
        header, connack = _mqtt_read_packet(sock, deadline)
        if (header & 0xF0) != 0x20 or len(connack) < 2 or connack[1] != 0:
            return None, "refused"
        model_id, device_id = info["model_id"], session["device_id"]
        subscribe = (
            struct.pack("!H", 1)
            + _mqtt_field(anycubic_report_filter(model_id, device_id).encode("utf-8"))
            + b"\x00"
        )
        with external_operation():
            sock.sendall(b"\x82" + _mqtt_len(len(subscribe)) + subscribe)
        header, suback = _mqtt_read_packet(sock, deadline)
        if (header & 0xF0) != 0x90 or len(suback) < 3 or suback[2] == 0x80:
            return None, "invalid"
        for report_type, action in ANYCUBIC_QUERIES:
            _anycubic_publish(sock, *anycubic_query(
                model_id, device_id, report_type, action,
                uuid.uuid4().hex, int(time.time() * 1000),
            ))
        wait_until = min(deadline, time.monotonic() + ANYCUBIC_REPLY_SECONDS)
        while time.monotonic() < wait_until:
            try:
                header, packet = _mqtt_read_packet(sock, wait_until)
            except TimeoutError:
                break
            if (header & 0xF0) != 0x30 or len(packet) < 2:
                continue
            topic_length = struct.unpack("!H", packet[:2])[0]
            offset = 2 + topic_length + (2 if (header >> 1) & 0x03 else 0)
            if len(packet) < offset:
                continue
            report = anycubic_report(
                packet[2:2 + topic_length].decode("utf-8", "replace"),
                packet[offset:], model_id, device_id,
            )
            if report is None:
                continue
            report_type, data = report
            if report_type == "info":
                if reading["info"] is None:
                    wait_until = min(wait_until, time.monotonic() + ANYCUBIC_AFTER_INFO_SECONDS)
                reading["info"] = data
            elif report_type == "multiColorBox":
                reading["boxes"] = anycubic_merge_boxes(reading["boxes"], data)
            elif report_type == "extfilbox":
                reading["holder"] = data
            if reading["info"] is not None and reading["boxes"] is not None:
                break
        try:
            with external_operation():
                sock.sendall(b"\xE0\x00")
        except OSError:
            pass
    except PluginLifecycleStopped:
        raise
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if reading["info"] is None:
        return None, "invalid"
    return reading, None


def read_anycubic_status(connection, serial=""):
    """Read one printer through its LAN handshake; return ``(reading, failure)``.

    ``serial`` names the printer expected at this address: another one is
    ``"other"`` and is not asked for a login. ``reading`` holds the serial
    number, the model and the ``info``, ACE and holder reports.
    """
    info, failure = read_anycubic_info(connection)
    found = (info or {}).get("serial") or ""
    if found:
        with _ANYCUBIC_CONNECTIONS_LOCK:
            _ANYCUBIC_KNOWN_HOSTS[connection["host"]] = found
    if serial and found and found != serial:
        return None, "other"
    if failure:
        return None, failure
    timestamp_ms = int(time.time() * 1000)
    nonce = secrets.token_hex(3)
    client_id = secrets.token_hex(16).upper()
    body, failure = _anycubic_http_json(
        anycubic_ctrl_url(info["address"], info, timestamp_ms, nonce, client_id), "POST"
    )
    if failure:
        return None, failure
    session, failure = anycubic_session(body, info)
    if failure:
        return None, failure
    reading, failure = _anycubic_mqtt_reading(info, session)
    if reading is None:
        return None, failure
    reading.update(
        serial=info["serial"], model_id=info["model_id"], model_name=info["model_name"]
    )
    return reading, None


_ANYCUBIC_FAILURE_ORDER = ("permission", "lan_mode", "refused", "unsupported", "invalid",
                           "unreachable")


def read_anycubic_printer(binding, connections):
    """Read a linked printer through whichever Orca connection reaches it."""
    with _ANYCUBIC_CONNECTIONS_LOCK:
        known = dict(_ANYCUBIC_KNOWN_HOSTS)
    ordered = sorted(
        connections or [], key=lambda item: known.get(item["host"]) != binding["serial"]
    )
    failures = []
    for connection in ordered:
        reading, failure = read_anycubic_status(connection, binding["serial"])
        if reading is not None:
            return reading, None
        if failure != "other":
            failures.append(failure)
    for failure in _ANYCUBIC_FAILURE_ORDER:
        if failure in failures:
            return None, failure
    # None of the connections in OrcaSlicer is this printer.
    return None, "credentials"


def build_anycubic_bridge_snapshot(binding, source_instance_id, reading):
    slots, complete = anycubic_slots(reading.get("boxes"), reading.get("holder"))
    return {
        "material_system_id": binding["material_system_id"],
        "provider": ANYCUBIC_PROVIDER,
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(binding, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": list(ANYCUBIC_CAPABILITIES),
        "printer": anycubic_printer(reading["info"]),
        "slots": slots,
        "slot_topology_complete": complete,
        "device_identity": binding["device_identity"],
        **_bridge_shared_identity(binding, "serial"),
    }


def observe_anycubic_binding(binding, connections, source_instance_id):
    """Read one linked printer and report it to FilamentHub; return a result code."""
    reading, failure = read_anycubic_printer(binding, connections)
    if reading is None:
        if failure != "permission":
            # The helper is alive; say that the printer did not answer it.
            status, _body, _retry_after = http_post_bridge_json(
                "/printer-bridge/heartbeat",
                binding["bridge_token"],
                {
                    "material_system_id": binding["material_system_id"],
                    "provider": ANYCUBIC_PROVIDER,
                    "transport": "orca_plugin_lan",
                    "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                    "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "provider_reachable": False,
                },
            )
            if status == 401:
                _forget_anycubic_binding(binding["physical_printer_id"], binding["bridge_token"])
                return "unpaired"
        return failure
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_anycubic_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "unpaired":
        _forget_anycubic_binding(binding["physical_printer_id"], binding["bridge_token"])
    return code


def observe_anycubic_bindings(connections, physical_printer_id=None, material_system_id=None):
    """Report every linked printer, or one; return ``{physical_printer_id: code}``."""
    bindings = [
        item for item in _load_anycubic_bindings()
        if physical_printer_id is None or (
            item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        )
    ]
    if not bindings:
        return {}
    source_instance_id = plugin_source_instance_id()
    return {
        binding["physical_printer_id"]: observe_anycubic_binding(
            binding, connections, source_instance_id
        )
        for binding in bindings
    }


def configure_anycubic_bridge(
    physical_printer_id, material_system_id, pairing_code, connection_ref, connections
):
    """Link one Anycubic printer known to OrcaSlicer; return the page result."""
    source_instance_id = plugin_source_instance_id()
    printers = anycubic_printers(connections, source_instance_id)
    if not printers:
        return {"ok": False, "code": "notFound"}
    chosen = [item for item in printers if item["connection_ref"] == connection_ref]
    if not chosen and len(printers) == 1 and not connection_ref:
        chosen = printers
    if len(chosen) != 1:
        return {
            "ok": False,
            "code": "choose",
            "candidates": [
                {"connectionRef": item["connection_ref"], "label": item["label"]}
                for item in printers[:MAX_ANYCUBIC_BRIDGES]
            ],
        }
    reading, failure = read_anycubic_status(chosen[0])
    if reading is None:
        return {"ok": False, "code": failure}
    serial = reading["serial"]
    with _ANYCUBIC_CONFIG_LOCK:
        if any(
            item["serial"] == serial and item["physical_printer_id"] != physical_printer_id
            for item in _load_anycubic_bindings()
        ):
            return {"ok": False, "code": "linked"}
    recovering = _normalize_bridge_recovery_code(pairing_code) is not None
    previous = None
    if recovering:
        with _ANYCUBIC_CONFIG_LOCK:
            previous = _find_local_bridge_binding(_load_anycubic_bindings(), physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != material_system_id or previous["serial"] != serial
        ):
            return {"ok": False, "code": "linked"}
    paired = _request_orca_bridge(
        pairing_code, ANYCUBIC_PROVIDER, physical_printer_id, material_system_id,
        source_instance_id, list(ANYCUBIC_CAPABILITIES), previous,
    )
    bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else None
    if not _valid_fresh_bridge_token(bridge_token):
        return {"ok": False, "code": "pairing"}
    evidence = _printer_evidence_token(
        paired.get("printer_discovery_key"), "device", ANYCUBIC_IDENTITY_KIND + "\0" + serial
    )
    if (
        paired.get("physical_printer_id") != physical_printer_id
        or paired.get("material_system_id") != material_system_id
        or evidence is None
    ):
        # The code belonged to another printer card: give the credential back.
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if previous is not None and previous["device_identity"].get("token") != evidence:
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "linked"}
    binding = {
        **(previous or {}),
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "bridge_token": bridge_token,
        "serial": serial,
        "device_identity": {"kind": ANYCUBIC_IDENTITY_KIND, "token": evidence},
    }
    if recovering:
        binding["bridge_source_instance_id"] = paired["source_instance_id"]
        # Confirm the proposed hardware before replacing any saved evidence.
        status, body, _retry_after = _post_orca_first_bridge_snapshot(
            bridge_token, build_anycubic_bridge_snapshot(binding, source_instance_id, reading), recovering=True,
        )
        code = _bridge_report_code(status, body)
        if code in {"linked", "unpaired"}:
            return {"ok": False, "code": code}
        if previous is None and not _orca_recovery_snapshot_confirmed(status, body):
            return {"ok": False, "code": "server"}
    try:
        with _ANYCUBIC_CONFIG_LOCK:
            current = _load_anycubic_bindings()
            if recovering and _find_local_bridge_binding(current, physical_printer_id) != previous:
                raise ValueError("local bridge binding changed during recovery")
            bindings = [
                item for item in current
                if item["physical_printer_id"] != physical_printer_id
            ]
            if len(bindings) >= MAX_ANYCUBIC_BRIDGES:
                raise ValueError("too many Anycubic links")
            _save_anycubic_bindings(bindings + [binding])
    except (OSError, ValueError):
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if recovering:
        return {"ok": True, "code": code}
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        bridge_token,
        build_anycubic_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "linked":
        # FilamentHub will never accept this printer for this card: undo the link.
        _forget_anycubic_binding(physical_printer_id, bridge_token)
        http_delete_bridge("/printer-bridge/connection", bridge_token)
        return {"ok": False, "code": "linked"}
    # The link itself is saved; a failed first report is retried on refresh.
    return {"ok": True, "code": code}


def handle_anycubic_message(catalog, msg):
    """Run one page request about an Anycubic printer (called on the UI thread)."""
    msg_type = msg.get("type")
    request_id = msg.get("requestId")
    ids = _positive_ids(msg)
    if not (isinstance(request_id, str) and 0 < len(request_id) <= 100 and ids):
        return
    # Host state is copied here, on the UI thread; the worker only does I/O.
    connections = _snapshot_local_anycubic_connections()
    if msg_type == "configure-anycubic":
        if not _valid_lan_setup_request(msg):
            return
        pairing_code = msg["pairingCode"]
        connection_ref = msg.get("connectionRef") or ""
        target, typed_address = _lan_setup_target(ANYCUBIC_PROVIDER, ids[0], msg, connections)

        def job():
            _run_lan_setup(
                catalog, ANYCUBIC_PROVIDER, (request_id, *ids, pairing_code), "anycubic-setup-result",
                ANYCUBIC_WATCH_RUNTIME, typed_address,
                target is not None and (lambda: configure_anycubic_bridge(
                    ids[0], ids[1], pairing_code, connection_ref, target
                )),
            )
    else:
        def job():
            try:
                code = observe_anycubic_bindings(connections, ids[0], ids[1]).get(
                    ids[0], "unpaired"
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("Anycubic refresh failed: %s" % failure_text(exc))
                code = "invalid"
            catalog._deliver(
                "anycubic-refresh-result",
                requestId=request_id,
                result={"ok": code == "ok", "code": code},
            )
            if code == "ok":
                _wake_usage_watch(ANYCUBIC_WATCH_RUNTIME, (ids[0], ids[1]))

    if BACKGROUND_WORKER.submit(job) is False:
        catalog._deliver(
            _ANYCUBIC_RESULT_TYPES[msg_type],
            requestId=request_id,
            result={"ok": False, "code": "unavailable"},
        )


def refresh_anycubic_bindings_after_sync():
    """Re-read linked Anycubic printers alongside a page-driven sync (UI thread)."""
    if not _load_anycubic_bindings():
        return
    connections = _snapshot_local_anycubic_connections()

    def job():
        try:
            observe_anycubic_bindings(connections)
        except PluginLifecycleStopped:
            raise
        except Exception as exc:
            fh_log("Anycubic refresh failed: %s" % failure_text(exc))

    BACKGROUND_WORKER.submit(job)


def refresh_anycubic_connections():
    """Keep the watcher's copy of Orca's Anycubic connections current (UI thread)."""
    now = time.monotonic()
    with _ANYCUBIC_CONNECTIONS_LOCK:
        checked = _ANYCUBIC_CONNECTIONS["at"]
        if checked is not None and now - checked < ANYCUBIC_CONNECTIONS_MAX_AGE_SECONDS:
            return
        # Also the time of a check that found nothing linked.
        _ANYCUBIC_CONNECTIONS["at"] = now
    if not _load_anycubic_bindings():
        return
    _snapshot_local_anycubic_connections()
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            ANYCUBIC_WATCH_RUNTIME.start()


class AnycubicWatchRuntime(_SlicerEstimateWatchRuntime):
    """Follows every linked Anycubic printer while OrcaSlicer is open.

    The printer counts the filament it moves, whoever sliced the job. A firmware
    that tells no length is charged the slicer's estimate instead.
    """

    thread_name = "filamenthub-anycubic-watch"
    label = "Anycubic"
    books_folder = "anycubic_usage"
    job_prefix = "anycubic"

    def __init__(self):
        super().__init__()
        # What the last reading counted, by printer card.
        self._usage = {}

    def _provider(self, binding):
        return ANYCUBIC_PROVIDER

    def _forget(self, binding):
        _forget_anycubic_binding(binding["physical_printer_id"], binding["bridge_token"])

    def _bindings(self):
        return _load_anycubic_bindings()

    def _connections(self):
        with _ANYCUBIC_CONNECTIONS_LOCK:
            return _ANYCUBIC_CONNECTIONS["items"]

    def _books_config(self):
        return ANYCUBIC_CONFIG_FILE

    def _read(self, binding, connections, source_instance_id):
        reading, failure = read_anycubic_printer(binding, connections)
        if reading is None:
            return None, failure
        self._usage[binding["physical_printer_id"]] = anycubic_usage(reading["info"])
        return build_anycubic_bridge_snapshot(binding, source_instance_id, reading), None

    def _own_usage(self, binding):
        return self._usage.get(binding["physical_printer_id"])

    def _ended_job_state(self, binding):
        # A free printer may keep the job that is over under ``project``.
        usage = self._own_usage(binding) or {}
        return {"complete": "finished", "error": "failed"}.get(usage.get("state"))


ANYCUBIC_WATCH_RUNTIME = AnycubicWatchRuntime()


def anycubic_setup_candidates(connections):
    """Printer-setup list entries for the Anycubic printers OrcaSlicer knows.

    A printer's card is named only when the address answered with a linked
    serial number earlier in this session; nothing is asked here.
    """
    linked = {item["serial"]: item["physical_printer_id"] for item in _load_anycubic_bindings()}
    with _ANYCUBIC_CONNECTIONS_LOCK:
        known = dict(_ANYCUBIC_KNOWN_HOSTS)
    return [{
        "connectionRef": item["connection_ref"], "label": item["label"] or "Anycubic",
        "physicalPrinterId": linked.get(known.get(item["host"])),
        "provider": ANYCUBIC_PROVIDER, "source": "profile",
    } for item in anycubic_printers(connections, plugin_source_instance_id())]


# --------------------------------------------------------------------------- #
# PrusaLink through OrcaSlicer's own printer connection
# --------------------------------------------------------------------------- #
# OrcaSlicer stores a Prusa printer's address and its login (an API key, or a
# user name and password for HTTP Digest) in its connection settings. They are
# copied from the host for each request and never written by the plugin: its
# private file holds only the FilamentHub bridge token, the printer's serial
# number that selects the Orca connection, and the account-scoped identity
# evidence.
#
# The printer is read when the person connects it, opens its card or syncs, and
# while OrcaSlicer is open a watcher reports its state. The plugin only reads:
# every request is a GET, and the printer is sent no command.
# fh-bundle: filamenthub_prusalink
from filamenthub_prusalink import (
    PRUSALINK_CAPABILITIES,
    PRUSALINK_DEFAULT_PORT,
    PRUSALINK_HOST_TYPE,
    PRUSALINK_IDENTITY_KIND,
    PRUSALINK_INFO_PATH,
    PRUSALINK_JOB_PATH,
    PRUSALINK_LEGACY_PRINTER_PATH,
    PRUSALINK_PROVIDER,
    PRUSALINK_STATUS_PATH,
    PRUSALINK_VERSION_PATH,
    prusalink_capabilities,
    prusalink_job_file,
    prusalink_credentials,
    prusalink_digest_authorization,
    prusalink_digest_challenge,
    prusalink_endpoint,
    prusalink_printer,
    prusalink_serial,
    prusalink_single_spool,
    prusalink_slots,
    prusalink_url,
    prusalink_version_kind,
)
# fh-bundle-end

MAX_PRUSALINK_BRIDGES = 32
PRUSALINK_READ_TIMEOUT = 8.0
PRUSALINK_CONNECTIONS_MAX_AGE_SECONDS = 300.0
_PRUSALINK_CONNECTIONS = {"items": None, "at": None}
_PRUSALINK_CONNECTIONS_LOCK = threading.Lock()
# What each address answered as this session: the printer's serial number and
# its /api/version, which names the model. Another serial sends it back to be
# identified again.
_PRUSALINK_KNOWN_HOSTS = {}
# A printer's answer to /api/version is asked again after this long: a firmware
# update can add the model name (Buddy 6.5.1), and the serial number stays the same.
_PRUSALINK_VERSION_MAX_AGE_SECONDS = 3600.0
PRUSALINK_MESSAGES = frozenset({"configure-prusalink", "prusalink-refresh"})
_PRUSALINK_RESULT_TYPES = {
    "configure-prusalink": "prusalink-setup-result",
    "prusalink-refresh": "prusalink-refresh-result",
}
_PRUSALINK_CONFIG_LOCK = threading.RLock()
# A failure worth telling the person ahead of "unreachable" when several Orca
# connections were tried.
_PRUSALINK_FAILURE_ORDER = (
    "auth", "credentials", "permission", "firmware", "octoprint", "identity",
    "invalid", "unreachable",
)


def _prusalink_config_file():
    # Beside the other links, in whichever storage configure_plugin_storage chose.
    return os.path.join(PLUGIN_STORAGE_DIR, ".fh_prusalink.json")


def _snapshot_local_prusalink_connections():
    """Copy PrusaLink connections from Orca's user printer presets (UI thread).

    The result, login included, stays in memory: it is never written by the
    plugin and never sent to FilamentHub.
    """
    connections = []
    try:
        printers = orca.host.preset_bundle().printers
        for index in range(printers.size()):
            preset = printers.preset(index)
            try:
                if not bool(preset.is_user()):
                    continue
            except Exception:
                continue
            host_type = _preset_scalar(_preset_config_value(preset, "host_type"))
            if host_type.lower() != PRUSALINK_HOST_TYPE:
                continue
            endpoint = prusalink_endpoint(_preset_scalar(_preset_config_value(preset, "print_host")))
            if endpoint is None:
                continue
            connections.append({
                "label": str(preset.name or "")[:200],
                "host": endpoint[0],
                "port": endpoint[1],
                "credentials": prusalink_credentials(*(
                    _preset_scalar(_preset_config_value(preset, key)) for key in (
                        "printhost_authorization_type", "printhost_apikey",
                        "printhost_user", "printhost_password",
                    )
                )),
            })
    except Exception as exc:
        fh_log("local PrusaLink scan failed: %s" % failure_text(exc))
    else:
        connections = _with_typed_connections(PRUSALINK_PROVIDER, connections)
        # Only a completed scan replaces what the watcher works from.
        with _PRUSALINK_CONNECTIONS_LOCK:
            _PRUSALINK_CONNECTIONS["items"] = [dict(item) for item in connections]
            _PRUSALINK_CONNECTIONS["at"] = time.monotonic()
    return connections


def prusalink_printers(connections, source_instance_id):
    """Reduce Orca presets to distinct printers with an opaque local reference.

    Nozzle variants usually share one address. The reference is a local hash,
    so the page can name a choice without learning the address.
    """
    printers = {}
    for connection in connections or []:
        endpoint = "%s:%d" % (connection["host"].lower(), connection["port"])
        ref = "pl_" + hashlib.sha256(
            (source_instance_id + "\0" + endpoint).encode("utf-8")
        ).hexdigest()[:32]
        printers.setdefault(ref, dict(connection, connection_ref=ref))
    return list(printers.values())


def _load_prusalink_bindings():
    try:
        with open(_prusalink_config_file(), "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_PRUSALINK_BRIDGES:
        return []
    bindings = []
    for item in items:
        identity = item.get("device_identity") if isinstance(item, dict) else None
        if not (
            isinstance(item, dict)
            and type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and item.get("serial")
            and prusalink_serial({"serial": item.get("serial")}) == item["serial"]
            and isinstance(identity, dict)
            and identity.get("kind") == PRUSALINK_IDENTITY_KIND
            and re.fullmatch(r"[0-9a-f]{64}", str(identity.get("token") or ""))
        ):
            continue
        bindings.append({
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "bridge_token": item["bridge_token"],
            **_bridge_binding_source_field(item),
            "serial": item["serial"],
            "device_identity": {"kind": identity["kind"], "token": identity["token"]},
        })
    return bindings


def _save_prusalink_bindings(bindings):
    write_json_atomic(
        _prusalink_config_file(), {"version": 1, "printers": bindings}, mode=0o600
    )


def _forget_prusalink_binding(physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _PRUSALINK_CONFIG_LOCK:
        bindings = _load_prusalink_bindings()
        kept = [
            item for item in bindings
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(bindings):
            _save_prusalink_bindings(kept)


class _PrusaLinkFailure(Exception):
    """A reading stopped for a reason the page explains."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _PrusaLinkSession:
    """The GET requests of one reading, with the login from Orca.

    The address is resolved once, to a private or link-local destination only.
    A Digest challenge is answered and kept for the following requests, as
    both firmwares allow; the User-Agent stays the same, because Prusa-Link
    ties its nonce to it.
    """

    def __init__(self, connection):
        self._connection = connection
        self._address = None
        self._challenge = None
        self._count = 0
        self._cnonce = secrets.token_hex(8)

    def get(self, path):
        """Return ``(status, payload)``; raise _PrusaLinkFailure when it cannot be read."""
        credentials = self._connection.get("credentials")
        if not credentials:
            raise _PrusaLinkFailure("credentials")
        if self._address is None:
            try:
                sockaddr = _resolved_lan_address(
                    self._connection["host"], self._connection["port"]
                )[3]
            except (OSError, ValueError) as exc:
                raise _PrusaLinkFailure("permission" if _host_denied(exc) else "unreachable")
            self._address = sockaddr[0]
        url = prusalink_url(self._address, self._connection["port"], path)
        for attempt in range(2):
            headers = {
                "Accept": "application/json",
                "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
            }
            if credentials["mode"] == "key":
                headers["X-Api-Key"] = credentials["key"]
            elif self._challenge is not None:
                self._count += 1
                headers["Authorization"] = prusalink_digest_authorization(
                    self._challenge, "GET", path, credentials["user"],
                    credentials["password"], self._cnonce, self._count,
                )
            request = _plugin_request(url, headers=headers)
            try:
                with _urlopen_authorized(request, PRUSALINK_READ_TIMEOUT) as response:
                    status = response.getcode()
                    body = _read_response_limited(response)
            except urllib.error.HTTPError as exc:
                challenge = None
                if exc.code == 401 and credentials["mode"] == "digest" and attempt == 0:
                    challenge = prusalink_digest_challenge(
                        exc.headers.get_all("WWW-Authenticate") if exc.headers else None
                    )
                exc.close()
                if challenge is not None:
                    # First contact, or a nonce the printer let expire.
                    self._challenge, self._count = challenge, 0
                    continue
                if exc.code in (401, 403):
                    raise _PrusaLinkFailure("auth")
                return exc.code, None
            except (OSError, ValueError, urllib.error.URLError) as exc:
                raise _PrusaLinkFailure("permission" if _host_denied(exc) else "unreachable")
            if status == 204:
                return status, None
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise _PrusaLinkFailure("invalid")
            if not isinstance(payload, dict):
                raise _PrusaLinkFailure("invalid")
            return status, payload
        raise _PrusaLinkFailure("auth")


def read_prusalink_status(connection):
    """Read one printer through the API generation it answers; return ``(reading, failure)``.

    ``reading`` holds the printer's serial number and the answers of
    ``/api/version``, ``/api/v1/info``, ``/api/v1/status``, ``/api/v1/job`` and,
    for a single-spool printer, ``/api/printer``. A printer without the
    ``/api/v1`` generation names no serial number and is reported as
    ``"firmware"``; a real OctoPrint as ``"octoprint"``.
    """
    session = _PrusaLinkSession(connection)
    key = (connection["host"].lower(), connection["port"])
    try:
        with _PRUSALINK_CONNECTIONS_LOCK:
            known = _PRUSALINK_KNOWN_HOSTS.get(key)
        fresh = known and time.monotonic() - known["at"] < _PRUSALINK_VERSION_MAX_AGE_SECONDS
        version = known["version"] if fresh else None
        if version is None:
            code, version = session.get(PRUSALINK_VERSION_PATH)
            kind = prusalink_version_kind(version) if code == 200 else None
            if kind != "prusalink":
                raise _PrusaLinkFailure(kind if kind == "octoprint" else "invalid")
        code, info = session.get(PRUSALINK_INFO_PATH)
        if code == 404:
            raise _PrusaLinkFailure("firmware")
        if code != 200 or info is None:
            raise _PrusaLinkFailure("invalid")
        serial = prusalink_serial(info)
        if not serial:
            raise _PrusaLinkFailure("identity")
        if known and known["serial"] != serial:
            # Another printer took this address: its model is asked again.
            code, version = session.get(PRUSALINK_VERSION_PATH)
            if code != 200 or prusalink_version_kind(version) != "prusalink":
                raise _PrusaLinkFailure("invalid")
        with _PRUSALINK_CONNECTIONS_LOCK:
            _PRUSALINK_KNOWN_HOSTS[key] = {
                "serial": serial, "version": version, "at": time.monotonic(),
            }
        code, status = session.get(PRUSALINK_STATUS_PATH)
        if code != 200 or status is None:
            raise _PrusaLinkFailure("invalid")
        job = None
        if isinstance(status.get("job"), dict):
            code, job = session.get(PRUSALINK_JOB_PATH)
            job = job if code == 200 else None
        legacy = None
        if prusalink_single_spool(version, info):
            # Only the OctoPrint-compatible answer names the loaded material.
            code, legacy = session.get(PRUSALINK_LEGACY_PRINTER_PATH)
            legacy = legacy if code == 200 else None
    except _PrusaLinkFailure as failure:
        if failure.code not in {"permission", "credentials"}:
            with _PRUSALINK_CONNECTIONS_LOCK:
                # Whoever answers here next is identified again.
                _PRUSALINK_KNOWN_HOSTS.pop(key, None)
        return None, failure.code
    return {
        "serial": serial, "version": version, "info": info,
        "status": status, "job": job, "printer": legacy,
    }, None


def _prusalink_worst(failures):
    return next((code for code in _PRUSALINK_FAILURE_ORDER if code in failures), None)


def read_prusalink_printer(binding, connections):
    """Read a linked printer through whichever Orca connection reaches it.

    The connection that answered with this serial number before is tried
    first, so a person with several Prusa printers does not have all of them
    read for each one.
    """
    def known_serial(connection):
        with _PRUSALINK_CONNECTIONS_LOCK:
            known = _PRUSALINK_KNOWN_HOSTS.get((connection["host"].lower(), connection["port"]))
        return known["serial"] if known else None

    failures = set()
    ordered = sorted(connections or [], key=lambda item: known_serial(item) != binding["serial"])
    for connection in ordered:
        reading, failure = read_prusalink_status(connection)
        if reading is not None and reading["serial"] == binding["serial"]:
            return reading, None
        if failure:
            failures.add(failure)
    # Every connection answered as another printer: this one is not in Orca.
    return None, _prusalink_worst(failures) or "other"


def build_prusalink_bridge_snapshot(binding, source_instance_id, reading):
    slots, complete = prusalink_slots(reading["version"], reading["info"], reading["printer"])
    return {
        "material_system_id": binding["material_system_id"],
        "provider": PRUSALINK_PROVIDER,
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(binding, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": prusalink_capabilities(slots),
        "printer": prusalink_printer(reading["status"], reading["job"]),
        "slots": slots,
        "slot_topology_complete": complete,
        "device_identity": binding["device_identity"],
        **_bridge_shared_identity(binding, "serial"),
    }


def observe_prusalink_binding(binding, connections, source_instance_id):
    """Read one linked printer and report it to FilamentHub; return a result code."""
    reading, failure = read_prusalink_printer(binding, connections)
    if reading is None:
        if failure != "permission":
            # The helper is alive; say that the printer did not answer it.
            status, _body, _retry_after = http_post_bridge_json(
                "/printer-bridge/heartbeat",
                binding["bridge_token"],
                {
                    "material_system_id": binding["material_system_id"],
                    "provider": PRUSALINK_PROVIDER,
                    "transport": "orca_plugin_lan",
                    "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                    "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "provider_reachable": False,
                },
            )
            if status == 401:
                _forget_prusalink_binding(binding["physical_printer_id"], binding["bridge_token"])
                return "unpaired"
        return failure
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_prusalink_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "unpaired":
        _forget_prusalink_binding(binding["physical_printer_id"], binding["bridge_token"])
    return code


def observe_prusalink_bindings(connections, physical_printer_id=None, material_system_id=None):
    """Report every linked printer, or one; return ``{physical_printer_id: code}``."""
    bindings = [
        item for item in _load_prusalink_bindings()
        if physical_printer_id is None or (
            item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        )
    ]
    if not bindings:
        return {}
    source_instance_id = plugin_source_instance_id()
    return {
        binding["physical_printer_id"]: observe_prusalink_binding(
            binding, connections, source_instance_id
        )
        for binding in bindings
    }


def configure_prusalink_bridge(
    physical_printer_id, material_system_id, pairing_code, connection_ref, connections
):
    """Link one Prusa printer known to OrcaSlicer; return the page result."""
    source_instance_id = plugin_source_instance_id()
    printers = prusalink_printers(connections, source_instance_id)
    if not printers:
        return {"ok": False, "code": "notFound"}
    chosen = [item for item in printers if item["connection_ref"] == connection_ref]
    if not chosen and len(printers) == 1 and not connection_ref:
        chosen = printers
    if len(chosen) != 1:
        return {
            "ok": False,
            "code": "choose",
            "candidates": [
                {"connectionRef": item["connection_ref"], "label": item["label"]}
                for item in printers[:MAX_PRUSALINK_BRIDGES]
            ],
        }
    connection = chosen[0]
    with _PRUSALINK_CONNECTIONS_LOCK:
        # The person is linking this address now: ask it who it is again.
        _PRUSALINK_KNOWN_HOSTS.pop((connection["host"].lower(), connection["port"]), None)
    reading, failure = read_prusalink_status(connection)
    if reading is None:
        return {"ok": False, "code": failure}
    serial = reading["serial"]
    with _PRUSALINK_CONFIG_LOCK:
        if any(
            item["serial"] == serial and item["physical_printer_id"] != physical_printer_id
            for item in _load_prusalink_bindings()
        ):
            return {"ok": False, "code": "linked"}
    slots, _complete = prusalink_slots(reading["version"], reading["info"], reading["printer"])
    recovering = _normalize_bridge_recovery_code(pairing_code) is not None
    previous = None
    if recovering:
        with _PRUSALINK_CONFIG_LOCK:
            previous = _find_local_bridge_binding(_load_prusalink_bindings(), physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != material_system_id or previous["serial"] != serial
        ):
            return {"ok": False, "code": "linked"}
    paired = _request_orca_bridge(
        pairing_code, PRUSALINK_PROVIDER, physical_printer_id, material_system_id,
        source_instance_id, prusalink_capabilities(slots), previous,
    )
    bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else None
    if not _valid_fresh_bridge_token(bridge_token):
        return {"ok": False, "code": "pairing"}
    evidence = _printer_evidence_token(
        paired.get("printer_discovery_key"), "device", PRUSALINK_IDENTITY_KIND + "\0" + serial
    )
    if (
        paired.get("physical_printer_id") != physical_printer_id
        or paired.get("material_system_id") != material_system_id
        or evidence is None
    ):
        # The code belonged to another printer card: give the credential back.
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if previous is not None and previous["device_identity"].get("token") != evidence:
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "linked"}
    binding = {
        **(previous or {}),
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "bridge_token": bridge_token,
        "serial": serial,
        "device_identity": {"kind": PRUSALINK_IDENTITY_KIND, "token": evidence},
    }
    if recovering:
        binding["bridge_source_instance_id"] = paired["source_instance_id"]
        # Confirm the proposed hardware before replacing any saved evidence.
        status, body, _retry_after = _post_orca_first_bridge_snapshot(
            bridge_token, build_prusalink_bridge_snapshot(binding, source_instance_id, reading), recovering=True,
        )
        code = _bridge_report_code(status, body)
        if code in {"linked", "unpaired"}:
            return {"ok": False, "code": code}
        if previous is None and not _orca_recovery_snapshot_confirmed(status, body):
            return {"ok": False, "code": "server"}
    try:
        with _PRUSALINK_CONFIG_LOCK:
            current = _load_prusalink_bindings()
            if recovering and _find_local_bridge_binding(current, physical_printer_id) != previous:
                raise ValueError("local bridge binding changed during recovery")
            bindings = [
                item for item in current
                if item["physical_printer_id"] != physical_printer_id
            ]
            if len(bindings) >= MAX_PRUSALINK_BRIDGES:
                raise ValueError("too many PrusaLink links")
            _save_prusalink_bindings(bindings + [binding])
    except (OSError, ValueError):
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if recovering:
        return {"ok": True, "code": code}
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        bridge_token,
        build_prusalink_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "linked":
        # FilamentHub will never accept this printer for this card: undo the link.
        _forget_prusalink_binding(physical_printer_id, bridge_token)
        http_delete_bridge("/printer-bridge/connection", bridge_token)
        return {"ok": False, "code": "linked"}
    # The link itself is saved; a failed first report is retried on refresh.
    return {"ok": True, "code": code}


def handle_prusalink_message(catalog, msg):
    """Run one page request about a Prusa printer (called on the UI thread)."""
    msg_type = msg.get("type")
    request_id = msg.get("requestId")
    ids = _positive_ids(msg)
    if not (isinstance(request_id, str) and 0 < len(request_id) <= 100 and ids):
        return
    # Host state is copied here, on the UI thread; the worker only does I/O.
    connections = _snapshot_local_prusalink_connections()
    if msg_type == "configure-prusalink":
        if not _valid_lan_setup_request(msg):
            return
        pairing_code = msg["pairingCode"]
        connection_ref = msg.get("connectionRef") or ""
        target, typed_address = _lan_setup_target(PRUSALINK_PROVIDER, ids[0], msg, connections)

        def job():
            _run_lan_setup(
                catalog, PRUSALINK_PROVIDER, (request_id, *ids, pairing_code), "prusalink-setup-result",
                PRUSALINK_WATCH_RUNTIME, typed_address,
                target is not None and (lambda: configure_prusalink_bridge(
                    ids[0], ids[1], pairing_code, connection_ref, target
                )),
            )
    else:
        def job():
            try:
                code = observe_prusalink_bindings(connections, ids[0], ids[1]).get(
                    ids[0], "unpaired"
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("PrusaLink refresh failed: %s" % failure_text(exc))
                code = "invalid"
            catalog._deliver(
                "prusalink-refresh-result",
                requestId=request_id,
                result={"ok": code == "ok", "code": code},
            )
            if code == "ok":
                _wake_usage_watch(PRUSALINK_WATCH_RUNTIME, (ids[0], ids[1]))

    if BACKGROUND_WORKER.submit(job) is False:
        catalog._deliver(
            _PRUSALINK_RESULT_TYPES[msg_type],
            requestId=request_id,
            result={"ok": False, "code": "unavailable"},
        )


def refresh_prusalink_bindings_after_sync():
    """Re-read linked Prusa printers alongside a page-driven sync (UI thread)."""
    if not _load_prusalink_bindings():
        return
    connections = _snapshot_local_prusalink_connections()

    def job():
        try:
            observe_prusalink_bindings(connections)
        except PluginLifecycleStopped:
            raise
        except Exception as exc:
            fh_log("PrusaLink refresh failed: %s" % failure_text(exc))

    BACKGROUND_WORKER.submit(job)


def refresh_prusalink_connections():
    """Keep the watcher's copy of Orca's PrusaLink connections current (UI thread)."""
    now = time.monotonic()
    with _PRUSALINK_CONNECTIONS_LOCK:
        checked = _PRUSALINK_CONNECTIONS["at"]
        if checked is not None and now - checked < PRUSALINK_CONNECTIONS_MAX_AGE_SECONDS:
            return
        # Also the time of a check that found nothing linked, so that people
        # without a Prusa printer pay for one small read in five minutes.
        _PRUSALINK_CONNECTIONS["at"] = now
    if not _load_prusalink_bindings():
        return
    _snapshot_local_prusalink_connections()
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            PRUSALINK_WATCH_RUNTIME.start()


class PrusaLinkWatchRuntime(_SlicerEstimateWatchRuntime):
    """Follows every linked Prusa printer while OrcaSlicer is open.

    The printer counts no filament: a single-spool printer is charged the
    slicer's estimate of the job by its progress. An MMU or an XL names no
    feeding slot, so it is only reported.
    """

    thread_name = "filamenthub-prusalink-watch"
    label = "PrusaLink"
    books_folder = "prusalink_usage"
    job_prefix = "prusalink"

    def _provider(self, binding):
        return PRUSALINK_PROVIDER

    def _forget(self, binding):
        _forget_prusalink_binding(binding["physical_printer_id"], binding["bridge_token"])

    def _bindings(self):
        return _load_prusalink_bindings()

    def _connections(self):
        with _PRUSALINK_CONNECTIONS_LOCK:
            return _PRUSALINK_CONNECTIONS["items"]

    def _books_config(self):
        return _prusalink_config_file()

    def _read(self, binding, connections, source_instance_id):
        reading, failure = read_prusalink_printer(binding, connections)
        if reading is None:
            return None, failure
        return build_prusalink_bridge_snapshot(binding, source_instance_id, reading), None


PRUSALINK_WATCH_RUNTIME = PrusaLinkWatchRuntime()


# --------------------------------------------------------------------------- #
# Creality through OrcaSlicer's own printer connection
# --------------------------------------------------------------------------- #
# OrcaSlicer stores a Creality printer's address in its connection settings.
# The stock firmware asks for no password, so there is nothing else to keep:
# the plugin's private file holds only the FilamentHub bridge token, the
# printer's MAC address that selects the Orca connection, and the
# account-scoped identity evidence.
#
# The printer is read when the person connects it, opens its card or syncs,
# and while OrcaSlicer is open a watcher follows its prints to count their
# filament. The plugin only reads: it sends the printer no command.
# fh-bundle: filamenthub_creality
from filamenthub_creality import (
    CREALITY_CAPABILITIES,
    CREALITY_EXTERNAL_INDEX,
    CREALITY_HEARTBEAT_REPLY,
    CREALITY_HOST_TYPE,
    CREALITY_IDENTITY_KIND,
    CREALITY_INFO_PORT,
    CREALITY_MAX_BOXES,
    CREALITY_MAX_FRAME_BYTES,
    CREALITY_MAX_JOB_LENGTH_MM,
    CREALITY_PROVIDER,
    CREALITY_ROUTE_KNOWN,
    CREALITY_ROUTE_PROBE,
    CREALITY_SLOT_QUERY,
    CREALITY_SLOTS_PER_BOX,
    CREALITY_STOCK_MODEL_PREFIXES,
    CREALITY_WS_PORT,
    creality_host,
    creality_info_url,
    creality_is_heartbeat,
    creality_mac,
    creality_message,
    creality_printer,
    creality_profile_route,
    creality_slots,
    creality_usage,
    creality_ws_accepted,
    creality_ws_frame,
    creality_ws_frames,
    creality_ws_handshake,
)
# fh-bundle-end

MAX_CREALITY_BRIDGES = 32
CREALITY_READ_TIMEOUT = 8.0
# How long the printer is given to list its CFS slots, and how long once it
# has said that no CFS is connected.
CREALITY_SLOTS_REPLY_SECONDS = 3.0
CREALITY_NO_CFS_REPLY_SECONDS = 2.0  # SPARKX i7 lists its slots late (OrcaSlicer #17675)
CREALITY_CONNECTIONS_MAX_AGE_SECONDS = 300.0
_CREALITY_CONNECTIONS = {"items": None, "at": None}
_CREALITY_CONNECTIONS_LOCK = threading.Lock()
# What each address answered as this session: its MAC address and host name.
# A printer that answers under another name is identified again.
_CREALITY_KNOWN_HOSTS = {}
CREALITY_MESSAGES = frozenset({"configure-creality", "creality-refresh"})
_CREALITY_RESULT_TYPES = {
    "configure-creality": "creality-setup-result",
    "creality-refresh": "creality-refresh-result",
}
_CREALITY_CONFIG_LOCK = threading.RLock()


def _snapshot_local_creality_connections():
    """Copy Creality connections from Orca's user printer presets (UI thread).

    The result stays in memory: it is never written by the plugin and never
    sent to FilamentHub.
    """
    connections = []
    try:
        printers = orca.host.preset_bundle().printers
        for index in range(printers.size()):
            preset = printers.preset(index)
            try:
                if not bool(preset.is_user()):
                    continue
            except Exception:
                continue
            route = creality_profile_route(*(
                _preset_scalar(_preset_config_value(preset, key))
                for key in ("host_type", "printer_agent", "printer_model")
            ))
            if not route:
                continue
            host = creality_host(_preset_scalar(_preset_config_value(preset, "print_host")))
            if host:
                connections.append({
                    "label": str(preset.name or "")[:200], "host": host, "route": route,
                })
    except Exception as exc:
        fh_log("local Creality scan failed: %s" % failure_text(exc))
    else:
        connections = _with_typed_connections(CREALITY_PROVIDER, connections)
        # Only a completed scan replaces what the watcher works from.
        with _CREALITY_CONNECTIONS_LOCK:
            _CREALITY_CONNECTIONS["items"] = [dict(item) for item in connections]
            _CREALITY_CONNECTIONS["at"] = time.monotonic()
    return connections


def creality_printers(connections, source_instance_id):
    """Reduce Orca presets to distinct printers with an opaque local reference.

    Several presets (nozzle variants) usually point at one printer; the address
    tells them apart. The reference is a local hash, so the page can name a
    choice without learning the address.
    """
    printers = {}
    for connection in connections or []:
        ref = "cr_" + hashlib.sha256(
            (source_instance_id + "\0" + connection["host"].lower()).encode("utf-8")
        ).hexdigest()[:32]
        if ref in printers and connection.get("route") == CREALITY_ROUTE_KNOWN:
            # Another preset of the same address says it is a Creality printer.
            printers[ref]["route"] = CREALITY_ROUTE_KNOWN
        printers.setdefault(ref, dict(connection, connection_ref=ref))
    return list(printers.values())


def creality_setup_candidates(connections):
    """Creality printers to offer when a printer is added on the site (worker).

    A profile of another connection type is offered only if the printer
    answers ``/info`` with a MAC address, as the stock firmware does. Which
    card a printer is linked to is known only after asking it for that MAC
    address, so it is not said here.
    """
    candidates = []
    for item in creality_printers(connections, plugin_source_instance_id()):
        if item.get("route") == CREALITY_ROUTE_PROBE:
            info, _failure = read_creality_info(item)
            if not creality_mac(info):
                continue
        candidates.append({
            "connectionRef": item["connection_ref"], "label": item["label"] or "Creality",
            "physicalPrinterId": None, "provider": "creality", "source": "profile",
        })
    return candidates


def _load_creality_bindings():
    try:
        with open(CREALITY_CONFIG_FILE, "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_CREALITY_BRIDGES:
        return []
    bindings = []
    for item in items:
        identity = item.get("device_identity") if isinstance(item, dict) else None
        if not (
            isinstance(item, dict)
            and type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and item.get("mac")
            and creality_mac({"mac": item.get("mac")}) == item["mac"]
            and isinstance(identity, dict)
            and identity.get("kind") == CREALITY_IDENTITY_KIND
            and re.fullmatch(r"[0-9a-f]{64}", str(identity.get("token") or ""))
        ):
            continue
        bindings.append({
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "bridge_token": item["bridge_token"],
            **_bridge_binding_source_field(item),
            "mac": item["mac"],
            "device_identity": {"kind": identity["kind"], "token": identity["token"]},
        })
    return bindings


def _save_creality_bindings(bindings):
    write_json_atomic(
        CREALITY_CONFIG_FILE, {"version": 1, "printers": bindings}, mode=0o600
    )


def _forget_creality_binding(physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _CREALITY_CONFIG_LOCK:
        bindings = _load_creality_bindings()
        kept = [
            item for item in bindings
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(bindings):
            _save_creality_bindings(kept)


def read_creality_info(connection):
    """Read one printer's ``/info`` (model and MAC address); return ``(info, failure)``.

    The request goes only to a private or link-local address resolved once,
    over plain HTTP because the firmware offers nothing else.
    """
    try:
        sockaddr = _resolved_lan_address(connection["host"], CREALITY_INFO_PORT)[3]
        request = _plugin_request(
            creality_info_url(sockaddr[0]),
            headers={
                "Accept": "application/json",
                "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
            },
        )
        with _urlopen_authorized(request, CREALITY_READ_TIMEOUT) as response:
            body = _read_response_limited(response)
    except urllib.error.HTTPError:
        return None, "invalid"
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    try:
        info = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, "invalid"
    return (info, None) if isinstance(info, dict) else (None, "invalid")


def _creality_send(sock, text, opcode=1):
    with external_operation():
        sock.sendall(creality_ws_frame(text, secrets.token_bytes(4), opcode))


def read_creality_status(connection):
    """Read one printer's status and CFS slots; return ``(reading, failure)``.

    ``reading`` is ``{"status": {...}, "boxes": {...} or None}``. The printer
    sends its whole status to a new client by itself; the only thing asked for
    is the list of CFS slots. No command is sent, and the connection is closed
    after the one reading.
    """
    try:
        family, socktype, proto, sockaddr = _resolved_lan_address(
            connection["host"], CREALITY_WS_PORT
        )
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    deadline = time.monotonic() + CREALITY_READ_TIMEOUT
    key = secrets.token_bytes(16)
    status = {}
    boxes = None
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(CREALITY_READ_TIMEOUT)
        with external_operation():
            sock.connect(sockaddr)
        with external_operation():
            sock.sendall(creality_ws_handshake(sockaddr[0], key))
        buffer = b""
        while b"\r\n\r\n" not in buffer:
            if len(buffer) > 8192 or time.monotonic() > deadline:
                return None, "invalid"
            with external_operation():
                chunk = sock.recv(4096)
            if not chunk:
                return None, "invalid"
            buffer += chunk
        head, _separator, buffer = buffer.partition(b"\r\n\r\n")
        if not creality_ws_accepted(head, key):
            return None, "invalid"
        _creality_send(sock, json.dumps(CREALITY_SLOT_QUERY, separators=(",", ":")))
        slots_deadline = min(deadline, time.monotonic() + CREALITY_SLOTS_REPLY_SECONDS)
        pending = b""
        closed = False
        while boxes is None and not closed:
            frames, buffer = creality_ws_frames(buffer)
            for final, opcode, payload in frames:
                if opcode == 8:
                    closed = True
                    break
                if opcode == 9:
                    _creality_send(sock, payload, opcode=10)
                    continue
                if opcode not in (0, 1, 2):
                    continue
                pending += payload
                if len(pending) > CREALITY_MAX_FRAME_BYTES:
                    return None, "invalid"
                if not final:
                    continue
                message, pending = creality_message(pending), b""
                if creality_is_heartbeat(message):
                    _creality_send(sock, CREALITY_HEARTBEAT_REPLY)
                    continue
                if message is None:
                    continue
                if "boxsInfo" in message:
                    boxes = {"boxsInfo": message.pop("boxsInfo")}
                status.update(message)
                if message.get("cfsConnect") == 0 and "state" in status:
                    # No CFS is connected: it will list no slots, or soon.
                    slots_deadline = min(
                        slots_deadline, time.monotonic() + CREALITY_NO_CFS_REPLY_SECONDS
                    )
            remaining = slots_deadline - time.monotonic()
            if boxes is not None or closed or remaining <= 0:
                break
            sock.settimeout(max(0.05, remaining))
            try:
                with external_operation():
                    chunk = sock.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            buffer += chunk
        if not closed:
            try:
                sock.settimeout(1.0)
                _creality_send(sock, b"", opcode=8)
            except OSError:
                pass
    except PluginLifecycleStopped:
        raise
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if "state" not in status:
        return None, "invalid"
    return {"status": status, "boxes": boxes}, None


def _creality_printer_mac(connection):
    """The MAC address of the printer at this address: ``(mac, failure)``."""
    with _CREALITY_CONNECTIONS_LOCK:
        known = _CREALITY_KNOWN_HOSTS.get(connection["host"])
    if known:
        return known["mac"], None
    info, failure = read_creality_info(connection)
    if info is None:
        return "", failure
    mac = creality_mac(info)
    if not mac:
        return "", "identity"
    with _CREALITY_CONNECTIONS_LOCK:
        _CREALITY_KNOWN_HOSTS[connection["host"]] = {"mac": mac, "hostname": None}
    return mac, None


def _creality_same_printer(connection, reading):
    """Whether the status came from the printer identified at this address.

    An address can pass to another printer. Every status carries the printer's
    host name, so a changed name sends the address back to be identified.
    """
    hostname = reading["status"].get("hostname")
    hostname = hostname if isinstance(hostname, str) and hostname else None
    with _CREALITY_CONNECTIONS_LOCK:
        known = _CREALITY_KNOWN_HOSTS.get(connection["host"])
        if known is None:
            return False
        if known["hostname"] in (None, hostname):
            known["hostname"] = hostname
            return True
        _CREALITY_KNOWN_HOSTS.pop(connection["host"], None)
        return False


def _creality_connection_for(binding, connections):
    """The Orca connection of a linked printer: ``(connection, failure)``."""
    failure = "credentials"
    for connection in connections or []:
        mac, problem = _creality_printer_mac(connection)
        if mac == binding["mac"]:
            return connection, None
        if problem == "permission":
            failure = "permission"
        elif problem and failure != "permission":
            failure = "unreachable"
    return None, failure


def read_creality_printer(binding, connections):
    """Read a linked printer through whichever Orca connection reaches it."""
    connection, failure = _creality_connection_for(binding, connections)
    if connection is None:
        return None, failure
    reading, failure = read_creality_status(connection)
    if reading is None:
        if failure != "permission":
            with _CREALITY_CONNECTIONS_LOCK:
                # Whoever answers here next is identified again.
                _CREALITY_KNOWN_HOSTS.pop(connection["host"], None)
        return None, failure
    if not _creality_same_printer(connection, reading):
        return None, "unreachable"
    return reading, None


def build_creality_bridge_snapshot(binding, source_instance_id, reading):
    slots, complete = creality_slots(reading.get("boxes"))
    return {
        "material_system_id": binding["material_system_id"],
        "provider": CREALITY_PROVIDER,
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(binding, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": list(CREALITY_CAPABILITIES),
        "printer": creality_printer(reading["status"]),
        "slots": slots,
        "slot_topology_complete": complete,
        "device_identity": binding["device_identity"],
        **_bridge_shared_identity(binding, "mac"),
    }


def observe_creality_binding(binding, connections, source_instance_id):
    """Read one linked printer and report it to FilamentHub; return a result code."""
    reading, failure = read_creality_printer(binding, connections)
    if reading is None:
        if failure != "permission":
            # The helper is alive; say that the printer did not answer it.
            status, _body, _retry_after = http_post_bridge_json(
                "/printer-bridge/heartbeat",
                binding["bridge_token"],
                {
                    "material_system_id": binding["material_system_id"],
                    "provider": CREALITY_PROVIDER,
                    "transport": "orca_plugin_lan",
                    "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                    "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "provider_reachable": False,
                },
            )
            if status == 401:
                _forget_creality_binding(binding["physical_printer_id"], binding["bridge_token"])
                return "unpaired"
        return failure
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_creality_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "unpaired":
        _forget_creality_binding(binding["physical_printer_id"], binding["bridge_token"])
    return code


def observe_creality_bindings(connections, physical_printer_id=None, material_system_id=None):
    """Report every linked printer, or one; return ``{physical_printer_id: code}``."""
    bindings = [
        item for item in _load_creality_bindings()
        if physical_printer_id is None or (
            item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        )
    ]
    if not bindings:
        return {}
    source_instance_id = plugin_source_instance_id()
    return {
        binding["physical_printer_id"]: observe_creality_binding(
            binding, connections, source_instance_id
        )
        for binding in bindings
    }


def configure_creality_bridge(
    physical_printer_id, material_system_id, pairing_code, connection_ref, connections
):
    """Link one Creality printer known to OrcaSlicer; return the page result."""
    source_instance_id = plugin_source_instance_id()
    printers = creality_printers(connections, source_instance_id)
    if not printers:
        return {"ok": False, "code": "notFound"}
    chosen = [item for item in printers if item["connection_ref"] == connection_ref]
    if not chosen and len(printers) == 1 and not connection_ref:
        chosen = printers
    if len(chosen) != 1:
        return {
            "ok": False,
            "code": "choose",
            "candidates": [
                {"connectionRef": item["connection_ref"], "label": item["label"]}
                for item in printers[:MAX_CREALITY_BRIDGES]
            ],
        }
    connection = chosen[0]
    with _CREALITY_CONNECTIONS_LOCK:
        # The person is linking this address now: ask it who it is again.
        _CREALITY_KNOWN_HOSTS.pop(connection["host"], None)
    mac, failure = _creality_printer_mac(connection)
    if not mac:
        return {"ok": False, "code": failure}
    with _CREALITY_CONFIG_LOCK:
        if any(
            item["mac"] == mac and item["physical_printer_id"] != physical_printer_id
            for item in _load_creality_bindings()
        ):
            return {"ok": False, "code": "linked"}
    reading, failure = read_creality_status(connection)
    if reading is None or not _creality_same_printer(connection, reading):
        return {"ok": False, "code": failure or "unreachable"}
    recovering = _normalize_bridge_recovery_code(pairing_code) is not None
    previous = None
    if recovering:
        with _CREALITY_CONFIG_LOCK:
            previous = _find_local_bridge_binding(_load_creality_bindings(), physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != material_system_id or previous["mac"] != mac
        ):
            return {"ok": False, "code": "linked"}
    paired = _request_orca_bridge(
        pairing_code, CREALITY_PROVIDER, physical_printer_id, material_system_id,
        source_instance_id, list(CREALITY_CAPABILITIES), previous,
    )
    bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else None
    if not _valid_fresh_bridge_token(bridge_token):
        return {"ok": False, "code": "pairing"}
    evidence = _printer_evidence_token(
        paired.get("printer_discovery_key"), "device", CREALITY_IDENTITY_KIND + "\0" + mac
    )
    if (
        paired.get("physical_printer_id") != physical_printer_id
        or paired.get("material_system_id") != material_system_id
        or evidence is None
    ):
        # The code belonged to another printer card: give the credential back.
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if previous is not None and previous["device_identity"].get("token") != evidence:
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "linked"}
    binding = {
        **(previous or {}),
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "bridge_token": bridge_token,
        "mac": mac,
        "device_identity": {"kind": CREALITY_IDENTITY_KIND, "token": evidence},
    }
    if recovering:
        binding["bridge_source_instance_id"] = paired["source_instance_id"]
        # Confirm the proposed hardware before replacing any saved evidence.
        status, body, _retry_after = _post_orca_first_bridge_snapshot(
            bridge_token, build_creality_bridge_snapshot(binding, source_instance_id, reading), recovering=True,
        )
        code = _bridge_report_code(status, body)
        if code in {"linked", "unpaired"}:
            return {"ok": False, "code": code}
        if previous is None and not _orca_recovery_snapshot_confirmed(status, body):
            return {"ok": False, "code": "server"}
    try:
        with _CREALITY_CONFIG_LOCK:
            current = _load_creality_bindings()
            if recovering and _find_local_bridge_binding(current, physical_printer_id) != previous:
                raise ValueError("local bridge binding changed during recovery")
            bindings = [
                item for item in current
                if item["physical_printer_id"] != physical_printer_id
            ]
            if len(bindings) >= MAX_CREALITY_BRIDGES:
                raise ValueError("too many Creality links")
            _save_creality_bindings(bindings + [binding])
    except (OSError, ValueError):
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if recovering:
        return {"ok": True, "code": code}
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        bridge_token,
        build_creality_bridge_snapshot(binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "linked":
        # FilamentHub will never accept this printer for this card: undo the link.
        _forget_creality_binding(physical_printer_id, bridge_token)
        http_delete_bridge("/printer-bridge/connection", bridge_token)
        return {"ok": False, "code": "linked"}
    # The link itself is saved; a failed first report is retried on refresh.
    return {"ok": True, "code": code}


def handle_creality_message(catalog, msg):
    """Run one page request about a Creality printer (called on the UI thread)."""
    msg_type = msg.get("type")
    request_id = msg.get("requestId")
    ids = _positive_ids(msg)
    if not (isinstance(request_id, str) and 0 < len(request_id) <= 100 and ids):
        return
    # Host state is copied here, on the UI thread; the worker only does I/O.
    connections = _snapshot_local_creality_connections()
    if msg_type == "configure-creality":
        if not _valid_lan_setup_request(msg):
            return
        pairing_code = msg["pairingCode"]
        connection_ref = msg.get("connectionRef") or ""
        target, typed_address = _lan_setup_target(CREALITY_PROVIDER, ids[0], msg, connections)

        def job():
            _run_lan_setup(
                catalog, CREALITY_PROVIDER, (request_id, *ids, pairing_code), "creality-setup-result",
                CREALITY_WATCH_RUNTIME, typed_address,
                target is not None and (lambda: configure_creality_bridge(
                    ids[0], ids[1], pairing_code, connection_ref, target
                )),
            )
    else:
        def job():
            try:
                code = observe_creality_bindings(connections, ids[0], ids[1]).get(
                    ids[0], "unpaired"
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("Creality refresh failed: %s" % failure_text(exc))
                code = "invalid"
            catalog._deliver(
                "creality-refresh-result",
                requestId=request_id,
                result={"ok": code == "ok", "code": code},
            )
            if code == "ok":
                _wake_usage_watch(CREALITY_WATCH_RUNTIME, (ids[0], ids[1]))

    if BACKGROUND_WORKER.submit(job) is False:
        catalog._deliver(
            _CREALITY_RESULT_TYPES[msg_type],
            requestId=request_id,
            result={"ok": False, "code": "unavailable"},
        )


def refresh_creality_bindings_after_sync():
    """Re-read linked Creality printers alongside a page-driven sync (UI thread)."""
    if not _load_creality_bindings():
        return
    connections = _snapshot_local_creality_connections()

    def job():
        try:
            observe_creality_bindings(connections)
        except PluginLifecycleStopped:
            raise
        except Exception as exc:
            fh_log("Creality refresh failed: %s" % failure_text(exc))

    BACKGROUND_WORKER.submit(job)


def refresh_creality_connections():
    """Keep the watcher's copy of Orca's Creality connections current (UI thread)."""
    now = time.monotonic()
    with _CREALITY_CONNECTIONS_LOCK:
        checked = _CREALITY_CONNECTIONS["at"]
        if checked is not None and now - checked < CREALITY_CONNECTIONS_MAX_AGE_SECONDS:
            return
        # Also the time of a check that found nothing linked, so that people
        # without a Creality printer pay for one small read in five minutes.
        _CREALITY_CONNECTIONS["at"] = now
    if not _load_creality_bindings():
        return
    _snapshot_local_creality_connections()
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            CREALITY_WATCH_RUNTIME.start()


class CrealityWatchRuntime(_UsageWatchRuntime):
    """Follows the prints of every linked Creality printer."""

    thread_name = "filamenthub-creality-watch"
    label = "Creality"

    def _provider(self, binding):
        return CREALITY_PROVIDER

    def _forget(self, binding):
        _forget_creality_binding(binding["physical_printer_id"], binding["bridge_token"])

    def watch_once(self):
        """Read every linked printer once; return the wait before the next round."""
        bindings = _load_creality_bindings()
        if not bindings:
            return None
        with _CREALITY_CONNECTIONS_LOCK:
            connections = _CREALITY_CONNECTIONS["items"]
        if connections is None:
            # Not copied from OrcaSlicer yet in this session.
            return USAGE_WATCH_IDLE_SECONDS
        source_instance_id = plugin_source_instance_id()
        printing = False
        for binding in bindings:
            if self._stop.is_set():
                break
            if self._watch(binding, connections, source_instance_id):
                printing = True
        return USAGE_WATCH_PRINTING_SECONDS if printing else USAGE_WATCH_IDLE_SECONDS

    def _watch(self, binding, connections, source_instance_id):
        """Follow one printer; return whether it is in the middle of a job."""
        key = (binding["physical_printer_id"], binding["material_system_id"])
        now = time.monotonic()
        if self._blocked(key, now) or not connections:
            return False
        path = _usage_journal(CREALITY_CONFIG_FILE, "creality_usage", binding, source_instance_id)
        observed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        books = self._open_books(path, observed_at)
        if books is None:
            return False
        reading, failure = read_creality_printer(binding, connections)
        if self._stop.is_set():
            return False
        if reading is None:
            if failure == "permission":
                self._block(key, now)
            self._lost_reading(books, observed_at)
            self._settle(binding, source_instance_id, path, books)
            return False
        slots, _complete = creality_slots(reading.get("boxes"))
        usage = creality_usage(reading["status"])
        tracker = books.get("tracker")
        in_job = usage is not None and usage["state"] in ("printing", "paused")
        counting = in_job or (isinstance(tracker, dict) and not tracker.get("terminal"))
        if not counting:
            capture_counter_usage(books, usage, None, observed_at, job_prefix="creality")
        else:
            desired, linked = self._desired(binding)
            if not linked:
                return False
            held, held_issue = counter_usage_held(
                desired, len(books["events"]) >= USAGE_WATCH_QUEUE_LIMIT
            )
            if held:
                # No spool can be named here, or another helper deducts it.
                capture_counter_usage(books, None, None, observed_at, held_issue)
            else:
                route, issue = counter_usage_route(slots, desired)
                # One counter serves every colour and the slot is read every
                # half minute. This OrcaSlicer's copy of the job's G-code says
                # how many colour changes were made by the layer the printer
                # is on, so a stretch with a change in it is charged to nobody.
                printer = creality_printer(reading["status"])
                estimate = self._job_estimate(books, printer)
                if route is not None and estimate is not None:
                    _estimated, mark = slicer_estimate_usage(printer, estimate, tracker)
                    route = dict(route, feed_mark=mark)
                books["events"].extend(capture_counter_usage(
                    books, usage, route, observed_at, issue, "creality"
                ))
        if not self._settle(binding, source_instance_id, path, books):
            return in_job
        self._report(
            binding, key, build_creality_bridge_snapshot(binding, source_instance_id, reading), now
        )
        return in_job


CREALITY_WATCH_RUNTIME = CrealityWatchRuntime()


# --------------------------------------------------------------------------- #
# SDCP printers and Elegoo's MQTT API through OrcaSlicer's own connection
# --------------------------------------------------------------------------- #
# Two adapters share this glue, one per protocol: SDCP (Chitu's open protocol;
# the Elegoo Centauri Carbon is a known device) and Elegoo's MQTT API (the
# Centauri Carbon 2). OrcaSlicer stores the printer's address, and for the
# MQTT API its access code, in the connection settings. Both stay in memory
# here: the plugin's private files hold only the FilamentHub bridge token, the
# printer's own identifier (SDCP's MainboardID, the MQTT API's serial number)
# that selects the Orca connection, and the account-scoped identity evidence.
#
# The printer is read when the person connects it, opens its card or syncs.
# Neither protocol reports the filament a job has used, so nothing follows the
# prints in between. The plugin only reads: it sends no command that changes
# the printer.
# fh-bundle: filamenthub_sdcp
from filamenthub_sdcp import (
    SDCP_CAPABILITIES,
    SDCP_CMD_ATTRIBUTES,
    SDCP_CMD_CANVAS,
    SDCP_CMD_STATUS,
    SDCP_HOST_TYPES,
    SDCP_IDENTITY_KIND,
    SDCP_PATH,
    SDCP_PORT,
    SDCP_PROVIDER,
    SDCP_ROUTE_KNOWN,
    SDCP_ROUTE_PROBE,
    sdcp_attributes,
    sdcp_canvas_supported,
    sdcp_ended_job_state,
    sdcp_job_file,
    sdcp_mainboard_id,
    sdcp_message,
    sdcp_printer,
    sdcp_profile_route,
    sdcp_request,
    sdcp_response,
    sdcp_status,
    sdcp_topic,
)
# fh-bundle-end
# fh-bundle: filamenthub_elegoo_mqtt
from filamenthub_elegoo_mqtt import (
    ELEGOO_MQTT_CANVAS,
    ELEGOO_MQTT_CAPABILITIES,
    ELEGOO_MQTT_DEFAULT_ACCESS_CODE,
    ELEGOO_MQTT_HOST_TYPES,
    ELEGOO_MQTT_HTTP_PORT,
    ELEGOO_MQTT_IDENTITY_KIND,
    ELEGOO_MQTT_MONO_FILAMENT,
    ELEGOO_MQTT_PORT,
    ELEGOO_MQTT_PROVIDER,
    ELEGOO_MQTT_STATUS,
    ELEGOO_MQTT_USERNAME,
    elegoo_mqtt_access_code,
    elegoo_mqtt_canvas_info,
    elegoo_mqtt_message,
    elegoo_mqtt_mono_filament,
    elegoo_mqtt_printer,
    elegoo_mqtt_profile,
    elegoo_mqtt_register_payload,
    elegoo_mqtt_register_result,
    elegoo_mqtt_request,
    elegoo_mqtt_serial,
    elegoo_mqtt_system_info,
    elegoo_mqtt_system_serial,
    elegoo_mqtt_topics,
)
# fh-bundle-end
# fh-bundle: filamenthub_canvas
from filamenthub_canvas import (
    CANVAS_EXTERNAL_INDEX,
    CANVAS_MAX_UNITS,
    CANVAS_SLOTS_PER_UNIT,
    canvas_feed,
    canvas_single_spool,
    canvas_slots,
    canvas_units,
)
# fh-bundle-end

PROFILE_LAN_PROVIDERS = (SDCP_PROVIDER, ELEGOO_MQTT_PROVIDER)
MAX_PROFILE_LAN_BRIDGES = 32
PROFILE_LAN_READ_TIMEOUT = 8.0
# How long a printer is given to answer each read once it is connected.
PROFILE_LAN_REPLY_SECONDS = 4.0
# A profile of unknown protocol is asked once, briefly, when printers are listed.
PROFILE_LAN_PROBE_SECONDS = 2.0
PROFILE_LAN_MAX_MESSAGE_BYTES = 1024 * 1024
# What each address answered as this session, per protocol: the printer's own identifier.
_PROFILE_LAN_KNOWN_HOSTS = {}
_PROFILE_LAN_KNOWN_HOSTS_LOCK = threading.Lock()
# One Elegoo MQTT client for the plugin's whole run, as Elegoo's own library
# keeps one per printer (elegooofficial/elegoo-link @ ec2d2269,
# elegoo_fdm_cc2_protocol.cpp l. 15-17, mqtt_protocol.cpp l. 236-247): a
# reading registers it again rather than taking another client's place.
_ELEGOO_MQTT_CLIENT_ID = "1_PC_%04d" % (1000 + secrets.randbelow(9000))
PROFILE_LAN_MESSAGES = frozenset(
    message for provider in PROFILE_LAN_PROVIDERS
    for message in ("configure-" + provider, provider + "-refresh")
)
# The most telling reason first when no connection reached the printer.
_PROFILE_LAN_FAILURE_ORDER = (
    "permission", "auth", "access_code", "busy", "identity", "invalid", "unreachable",
)
_PROFILE_LAN_CONFIG_LOCK = threading.RLock()
# The watchers' copy of OrcaSlicer's connections, per protocol; read again
# when a page message arrives and the copy is older than this.
PROFILE_LAN_CONNECTIONS_MAX_AGE_SECONDS = 300.0
_PROFILE_LAN_CONNECTIONS = {"items": None, "at": None}
_PROFILE_LAN_CONNECTIONS_LOCK = threading.Lock()


def _profile_lan_config_file(provider):
    return SDCP_CONFIG_FILE if provider == SDCP_PROVIDER else ELEGOO_MQTT_CONFIG_FILE


def _profile_lan_identity_kind(provider):
    return SDCP_IDENTITY_KIND if provider == SDCP_PROVIDER else ELEGOO_MQTT_IDENTITY_KIND


def _profile_lan_capabilities(provider):
    return list(
        SDCP_CAPABILITIES if provider == SDCP_PROVIDER else ELEGOO_MQTT_CAPABILITIES
    )


def _profile_lan_device_id(provider, value):
    return sdcp_mainboard_id(value) if provider == SDCP_PROVIDER else elegoo_mqtt_serial(value)


def _snapshot_profile_lan_connections():
    """Copy SDCP and Elegoo MQTT connections from Orca's user printer presets (UI thread).

    The result stays in memory: it is never written by the plugin and never
    sent to FilamentHub. A profile is matched by its model and host type; one
    that may run Moonraker instead is marked to be confirmed by the printer's
    own answer.
    """
    connections = {provider: [] for provider in PROFILE_LAN_PROVIDERS}
    try:
        printers = orca.host.preset_bundle().printers
        for index in range(printers.size()):
            preset = printers.preset(index)
            try:
                if not bool(preset.is_user()):
                    continue
            except Exception:
                continue
            host_type = _preset_scalar(_preset_config_value(preset, "host_type")).lower()
            if host_type not in SDCP_HOST_TYPES and host_type not in ELEGOO_MQTT_HOST_TYPES:
                continue
            model = _preset_scalar(_preset_config_value(preset, "printer_model"))
            # The address alone is used: the printer's ports are fixed.
            host = creality_host(_preset_scalar(_preset_config_value(preset, "print_host")))
            if not host:
                continue
            label = str(preset.name or "")[:200]
            if elegoo_mqtt_profile(host_type, model):
                connections[ELEGOO_MQTT_PROVIDER].append({
                    "label": label, "host": host,
                    "access_code": elegoo_mqtt_access_code(
                        _preset_scalar(_preset_config_value(preset, "printhost_apikey"))
                    ),
                })
                continue
            route = sdcp_profile_route(host_type, model)
            if route:
                connections[SDCP_PROVIDER].append({"label": label, "host": host, "route": route})
    except Exception as exc:
        fh_log("local SDCP and Elegoo MQTT scan failed: %s" % failure_text(exc))
    else:
        connections = {
            provider: _with_typed_connections(provider, items)
            for provider, items in connections.items()
        }
        # Only a completed scan replaces what the watchers work from.
        with _PROFILE_LAN_CONNECTIONS_LOCK:
            _PROFILE_LAN_CONNECTIONS["items"] = {
                provider: [dict(item) for item in items] for provider, items in connections.items()
            }
            _PROFILE_LAN_CONNECTIONS["at"] = time.monotonic()
    return connections


def profile_lan_printers(provider, connections, source_instance_id):
    """Reduce Orca presets to distinct printers with an opaque local reference.

    Nozzle variants of one printer share its address; the reference is a local
    hash, so the page can name a choice without learning the address.
    """
    printers = {}
    for connection in connections or []:
        ref = provider[:2] + "_" + hashlib.sha256((
            source_instance_id + "\0" + provider + "\0" + connection["host"].lower()
        ).encode("utf-8")).hexdigest()[:32]
        if ref in printers and connection.get("route") == SDCP_ROUTE_KNOWN:
            # Another variant already says the model: the address is known to speak SDCP.
            printers[ref]["route"] = SDCP_ROUTE_KNOWN
        printers.setdefault(ref, dict(connection, connection_ref=ref))
    return list(printers.values())


def profile_lan_setup_candidates(snapshot):
    """SDCP and Elegoo MQTT printers to offer when a printer is added on the site.

    Runs on the worker. A profile that may run Moonraker is offered only if
    the printer answers SDCP; Moonraker itself is found by its own search.
    """
    source_instance_id = plugin_source_instance_id()
    candidates = []
    for provider in PROFILE_LAN_PROVIDERS:
        for item in profile_lan_printers(provider, (snapshot or {}).get(provider), source_instance_id):
            if item.get("route") == SDCP_ROUTE_PROBE:
                reading, _failure = read_sdcp(item, probe=True)
                if reading is None:
                    continue
            # Which card a printer is linked to is known only after reading it.
            candidates.append({
                "connectionRef": item["connection_ref"],
                "label": item["label"] or (
                    "SDCP printer" if provider == SDCP_PROVIDER else "Elegoo Centauri Carbon 2"
                ),
                "physicalPrinterId": None, "provider": provider, "source": "profile",
            })
    return candidates


def _load_profile_lan_bindings(provider):
    try:
        with open(_profile_lan_config_file(provider), "r", encoding="utf-8") as handle:
            payload = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return []
    items = payload.get("printers")
    if not isinstance(items, list) or len(items) > MAX_PROFILE_LAN_BRIDGES:
        return []
    kind = _profile_lan_identity_kind(provider)
    bindings = []
    for item in items:
        identity = item.get("device_identity") if isinstance(item, dict) else None
        if not (
            type(item.get("physical_printer_id")) is int
            and item["physical_printer_id"] > 0
            and type(item.get("material_system_id")) is int
            and item["material_system_id"] > 0
            and _valid_fresh_bridge_token(item.get("bridge_token"))
            and item.get("device_id")
            and _profile_lan_device_id(provider, item.get("device_id")) == item["device_id"]
            and isinstance(identity, dict)
            and identity.get("kind") == kind
            and re.fullmatch(r"[0-9a-f]{64}", str(identity.get("token") or ""))
        ):
            continue
        bindings.append({
            "physical_printer_id": item["physical_printer_id"],
            "material_system_id": item["material_system_id"],
            "bridge_token": item["bridge_token"],
            **_bridge_binding_source_field(item),
            "device_id": item["device_id"],
            "device_identity": {"kind": kind, "token": identity["token"]},
            **(
                {"host_token": item["host_token"]}
                if re.fullmatch(r"[0-9a-f]{64}", str(item.get("host_token") or "")) else {}
            ),
        })
    return bindings


def _save_profile_lan_bindings(provider, bindings):
    write_json_atomic(
        _profile_lan_config_file(provider), {"version": 1, "printers": bindings}, mode=0o600
    )


def _forget_profile_lan_binding(provider, physical_printer_id, expected_bridge_token):
    """Drop a link the server no longer accepts; a newer token is left alone."""
    with _PROFILE_LAN_CONFIG_LOCK:
        bindings = _load_profile_lan_bindings(provider)
        kept = [
            item for item in bindings
            if not (
                item["physical_printer_id"] == physical_printer_id
                and item["bridge_token"] == expected_bridge_token
            )
        ]
        if len(kept) != len(bindings):
            _save_profile_lan_bindings(provider, kept)


def _sdcp_send(sock, text, opcode=1):
    with external_operation():
        sock.sendall(creality_ws_frame(text, secrets.token_bytes(4), opcode))


def read_sdcp(connection, probe=False):
    """Read an SDCP printer; return ``(reading, failure)``.

    The printer is asked for its attributes and status (commands 1 and 0) and,
    when its firmware has multi-colour support, for its CANVAS slots (324). A
    probe asks only for the attributes, which name the printer. The
    connection is closed after the one reading.
    """
    try:
        family, socktype, proto, sockaddr = _resolved_lan_address(connection["host"], SDCP_PORT)
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    timeout = PROFILE_LAN_PROBE_SECONDS if probe else PROFILE_LAN_READ_TIMEOUT
    deadline = time.monotonic() + timeout
    key = secrets.token_bytes(16)
    status = None
    attributes = None
    mainboard_id = ""
    canvas = None
    canvas_request = None
    canvas_done = False
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(timeout)
        with external_operation():
            sock.connect(sockaddr)
        with external_operation():
            sock.sendall(creality_ws_handshake(sockaddr[0], key, SDCP_PORT, SDCP_PATH))
        buffer = b""
        while b"\r\n\r\n" not in buffer:
            if len(buffer) > 8192 or time.monotonic() > deadline:
                return None, "invalid"
            with external_operation():
                chunk = sock.recv(4096)
            if not chunk:
                return None, "invalid"
            buffer += chunk
        head, _separator, buffer = buffer.partition(b"\r\n\r\n")
        if not creality_ws_accepted(head, key):
            return None, "invalid"
        commands = (SDCP_CMD_ATTRIBUTES,) if probe else (SDCP_CMD_ATTRIBUTES, SDCP_CMD_STATUS)
        for command in commands:
            _sdcp_send(sock, sdcp_request(command, secrets.token_hex(16), int(time.time() * 1000)))
        reply_deadline = min(deadline, time.monotonic() + PROFILE_LAN_REPLY_SECONDS)
        pending = b""
        closed = False

        def finished():
            if probe:
                return attributes is not None
            return status is not None and attributes is not None and (
                canvas_done or (canvas_request is None and not sdcp_canvas_supported(attributes, status))
            )

        while not closed and not finished():
            frames, buffer = creality_ws_frames(buffer)
            for final, opcode, payload in frames:
                if opcode == 8:
                    closed = True
                    break
                if opcode == 9:
                    _sdcp_send(sock, payload, opcode=10)
                    continue
                if opcode not in (0, 1, 2):
                    continue
                pending += payload
                if len(pending) > PROFILE_LAN_MAX_MESSAGE_BYTES:
                    return None, "invalid"
                if not final:
                    continue
                message, pending = sdcp_message(pending), b""
                kind = sdcp_topic(message)
                if kind == "status" and sdcp_status(message) is not None:
                    status = sdcp_status(message)
                    mainboard_id = mainboard_id or sdcp_mainboard_id(message.get("MainboardID"))
                elif kind == "attributes":
                    attributes = sdcp_attributes(message) or {}
                    mainboard_id = sdcp_mainboard_id(attributes.get("MainboardID")) or mainboard_id
                elif kind == "response" and canvas_request is not None:
                    data = message.get("Data")
                    if isinstance(data, dict) and data.get("RequestID") == canvas_request:
                        canvas = sdcp_response(message, canvas_request)
                        canvas_done = True
            if (
                not probe and not closed and canvas_request is None and status is not None
                and mainboard_id and sdcp_canvas_supported(attributes, status)
            ):
                canvas_request = secrets.token_hex(16)
                _sdcp_send(sock, sdcp_request(
                    SDCP_CMD_CANVAS, canvas_request, int(time.time() * 1000), mainboard_id
                ))
                reply_deadline = min(deadline, time.monotonic() + PROFILE_LAN_REPLY_SECONDS)
            remaining = reply_deadline - time.monotonic()
            if closed or finished() or remaining <= 0:
                break
            sock.settimeout(max(0.05, remaining))
            try:
                with external_operation():
                    chunk = sock.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            buffer += chunk
        if not closed:
            try:
                sock.settimeout(1.0)
                _sdcp_send(sock, b"", opcode=8)
            except OSError:
                pass
    except PluginLifecycleStopped:
        raise
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if (attributes if probe else status) is None:
        return None, "invalid"
    if not mainboard_id:
        return None, "identity"
    return {
        "device_id": mainboard_id,
        "status": status,
        "canvas": canvas,
        # The firmware takes command 324, and so has a say about CANVAS.
        "canvas_asked": canvas_request is not None,
    }, None


def read_elegoo_mqtt_serial(connection, sockaddr):
    """The serial number the printer reports for this access code: ``(serial, failure)``."""
    host = "[%s]" % sockaddr[0] if ":" in sockaddr[0] else sockaddr[0]
    try:
        request = _plugin_request(
            "http://%s:%d/system/info?X-Token=%s" % (
                host, ELEGOO_MQTT_HTTP_PORT,
                urllib.parse.quote(connection["access_code"], safe=""),
            ),
            headers={
                "Accept": "application/json",
                "X-Token": connection["access_code"],
                "User-Agent": "FilamentHub-OrcaPlugin/" + PLUGIN_VERSION,
            },
        )
        with _urlopen_authorized(request, PROFILE_LAN_READ_TIMEOUT) as response:
            body = _read_response_limited(response)
    except urllib.error.HTTPError as exc:
        return "", "auth" if exc.code in (401, 403) else "invalid"
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return "", "permission" if _host_denied(exc) else "unreachable"
    return elegoo_mqtt_system_info(body)


def _elegoo_mqtt_publish(sock, topic, text):
    packet = _mqtt_field(topic.encode("utf-8")) + text.encode("utf-8")
    with external_operation():
        sock.sendall(b"\x30" + _mqtt_len(len(packet)) + packet)


def _elegoo_mqtt_received(sock, header, body):
    """Topic and JSON of a received PUBLISH, acknowledging it if asked: ``(topic, message)``."""
    if header >> 4 != 3 or len(body) < 2:
        return None, None
    size = struct.unpack("!H", body[:2])[0]
    topic = body[2:2 + size].decode("utf-8", "replace")
    offset = 2 + size
    if (header >> 1) & 0x03:
        packet_id = body[offset:offset + 2]
        offset += 2
        with external_operation():
            sock.sendall(b"\x40\x02" + packet_id)
    return topic, elegoo_mqtt_message(body[offset:])


def read_elegoo_mqtt(connection):
    """Read a printer over Elegoo's MQTT API; return ``(reading, failure)``.

    The plugin registers as a client and asks for the status, the CANVAS slots
    and, without CANVAS, the single spool. Nothing else is sent, and the
    connection is closed after the one reading.
    """
    if not connection.get("access_code"):
        return None, "access_code"
    try:
        sockaddr = _resolved_lan_address(connection["host"], ELEGOO_MQTT_HTTP_PORT)[3]
        family, socktype, proto, mqtt_address = _resolved_lan_address(
            connection["host"], ELEGOO_MQTT_PORT
        )
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    serial, failure = read_elegoo_mqtt_serial(connection, sockaddr)
    if not serial:
        return None, failure
    client_id = _ELEGOO_MQTT_CLIENT_ID
    topics = elegoo_mqtt_topics(serial, client_id)
    answers = {}
    registered = False
    deadline = time.monotonic() + PROFILE_LAN_READ_TIMEOUT
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(PROFILE_LAN_READ_TIMEOUT)
        with external_operation():
            sock.connect(mqtt_address)
        variable = _mqtt_field(b"MQTT") + bytes([4, 0xC2]) + struct.pack("!H", 60)
        connect = (
            variable
            + _mqtt_field(client_id.encode("ascii"))
            + _mqtt_field(ELEGOO_MQTT_USERNAME.encode("ascii"))
            + _mqtt_field(connection["access_code"].encode("utf-8"))
        )
        with external_operation():
            sock.sendall(b"\x10" + _mqtt_len(len(connect)) + connect)
        header, connack = _mqtt_read_packet(sock, deadline)
        if header >> 4 != 2 or len(connack) < 2:
            return None, "invalid"
        if connack[1] in (4, 5):
            return None, "auth"
        if connack[1] != 0:
            return None, "invalid"
        subscribe = struct.pack("!H", 1) + b"".join(
            _mqtt_field(topics[name].encode("utf-8")) + b"\x00"
            for name in ("register_response", "response")
        )
        with external_operation():
            sock.sendall(b"\x82" + _mqtt_len(len(subscribe)) + subscribe)
        while True:
            header, _suback = _mqtt_read_packet(sock, deadline)
            if header >> 4 == 9:
                break
        _elegoo_mqtt_publish(sock, topics["register"], elegoo_mqtt_register_payload(client_id))
        reply_deadline = min(deadline, time.monotonic() + PROFILE_LAN_REPLY_SECONDS)
        asked = None
        try:
            while True:
                header, body = _mqtt_read_packet(sock, reply_deadline)
                topic, message = _elegoo_mqtt_received(sock, header, body)
                if topic == topics["register_response"] and not registered:
                    outcome = elegoo_mqtt_register_result(message, client_id)
                    if outcome == "busy":
                        return None, "busy"
                    if outcome == "refused":
                        return None, "invalid"
                    if outcome != "ok":
                        continue
                    registered = True
                    asked = (1, ELEGOO_MQTT_STATUS)
                elif topic == topics["response"] and message and asked:
                    result = message.get("result")
                    if message.get("id") != asked[0] or not isinstance(result, dict):
                        continue
                    if result.get("error_code", 0) == 0:
                        answers[asked[1]] = result
                    if asked[1] == ELEGOO_MQTT_STATUS:
                        asked = (2, ELEGOO_MQTT_CANVAS)
                    elif asked[1] == ELEGOO_MQTT_CANVAS and not canvas_units(
                        elegoo_mqtt_canvas_info(answers.get(ELEGOO_MQTT_CANVAS))
                    ):
                        # Without CANVAS the printer names its single spool.
                        asked = (3, ELEGOO_MQTT_MONO_FILAMENT)
                    else:
                        break
                else:
                    continue
                reply_deadline = min(deadline, time.monotonic() + PROFILE_LAN_REPLY_SECONDS)
                _elegoo_mqtt_publish(sock, topics["request"], elegoo_mqtt_request(*asked))
        except TimeoutError:
            # What the printer answered in time is still a reading.
            pass
        try:
            with external_operation():
                sock.sendall(b"\xe0\x00")
        except OSError:
            pass
    except PluginLifecycleStopped:
        raise
    except (OSError, ValueError) as exc:
        return None, "permission" if _host_denied(exc) else "unreachable"
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if ELEGOO_MQTT_STATUS not in answers:
        return None, "invalid" if registered else "unreachable"
    return {
        "device_id": serial,
        "status": answers[ELEGOO_MQTT_STATUS],
        "canvas": elegoo_mqtt_canvas_info(answers.get(ELEGOO_MQTT_CANVAS)),
        "canvas_asked": ELEGOO_MQTT_CANVAS in answers,
        "mono": elegoo_mqtt_mono_filament(answers.get(ELEGOO_MQTT_MONO_FILAMENT)),
    }, None


def read_profile_lan_status(provider, connection):
    """Read one printer by its protocol; return ``(reading, failure)``."""
    if provider == SDCP_PROVIDER:
        return read_sdcp(connection)
    return read_elegoo_mqtt(connection)


def profile_lan_observation(provider, reading):
    """The printer state and slots of one reading: ``(printer, slots, complete)``."""
    if provider == SDCP_PROVIDER:
        printer = sdcp_printer(reading["status"])
    else:
        printer = elegoo_mqtt_printer(reading["status"])
    slots, complete = canvas_feed(
        reading.get("canvas"),
        reading.get("mono"),
        # SDCP firmware without the CANVAS request has nothing more to say.
        reading.get("canvas") is not None
        or (provider == SDCP_PROVIDER and not reading.get("canvas_asked")),
    )
    return printer, slots, complete


def _profile_lan_worst(failures):
    return next((code for code in _PROFILE_LAN_FAILURE_ORDER if code in failures), "unreachable")


def read_profile_lan_printer(provider, binding, connections):
    """Read a linked printer through whichever Orca connection reaches it.

    Every reading carries the printer's own identifier, so an address that has
    passed to another printer is never taken for this one.
    """
    with _PROFILE_LAN_KNOWN_HOSTS_LOCK:
        known = {
            host: device_id for (kind, host), device_id in _PROFILE_LAN_KNOWN_HOSTS.items()
            if kind == provider
        }
    candidates = [
        item for item in connections or []
        if known.get(item["host"]) in (None, binding["device_id"])
    ]
    candidates.sort(key=lambda item: known.get(item["host"]) != binding["device_id"])
    failures = set()
    for connection in candidates:
        reading, failure = read_profile_lan_status(provider, connection)
        with _PROFILE_LAN_KNOWN_HOSTS_LOCK:
            if reading is None:
                _PROFILE_LAN_KNOWN_HOSTS.pop((provider, connection["host"]), None)
            else:
                _PROFILE_LAN_KNOWN_HOSTS[(provider, connection["host"])] = reading["device_id"]
        if reading is not None and reading["device_id"] == binding["device_id"]:
            return reading, None
        if failure:
            failures.add(failure)
    # No connection in OrcaSlicer answered as this printer.
    return None, _profile_lan_worst(failures) if failures else "credentials"


def build_profile_lan_bridge_snapshot(provider, binding, source_instance_id, reading):
    printer, slots, complete = profile_lan_observation(provider, reading)
    return {
        "material_system_id": binding["material_system_id"],
        "provider": provider,
        "transport": "orca_plugin_lan",
        "source_instance_id": _bridge_binding_source(binding, source_instance_id),
        "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "capabilities": _profile_lan_capabilities(provider),
        "printer": printer,
        "slots": slots,
        "slot_topology_complete": complete,
        "device_identity": binding["device_identity"],
        **_bridge_shared_identity(binding, "device_id"),
    }


def observe_profile_lan_binding(provider, binding, connections, source_instance_id):
    """Read one linked printer and report it to FilamentHub; return a result code."""
    reading, failure = read_profile_lan_printer(provider, binding, connections)
    if reading is None:
        fh_log("%s printer not read: %s" % (provider, failure))
        if failure != "permission":
            # The helper is alive; say that the printer did not answer it.
            status, _body, _retry_after = http_post_bridge_json(
                "/printer-bridge/heartbeat",
                binding["bridge_token"],
                {
                    "material_system_id": binding["material_system_id"],
                    "provider": provider,
                    "transport": "orca_plugin_lan",
                    "source_instance_id": _bridge_binding_source(binding, source_instance_id),
                    "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "provider_reachable": False,
                },
            )
            if status == 401:
                _forget_profile_lan_binding(
                    provider, binding["physical_printer_id"], binding["bridge_token"]
                )
                return "unpaired"
        return failure
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        binding["bridge_token"],
        build_profile_lan_bridge_snapshot(provider, binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "unpaired":
        _forget_profile_lan_binding(provider, binding["physical_printer_id"], binding["bridge_token"])
    return code


def observe_profile_lan_bindings(
    provider, connections, physical_printer_id=None, material_system_id=None
):
    """Report every linked printer of a protocol, or one; return ``{physical_printer_id: code}``."""
    bindings = [
        item for item in _load_profile_lan_bindings(provider)
        if physical_printer_id is None or (
            item["physical_printer_id"] == physical_printer_id
            and item["material_system_id"] == material_system_id
        )
    ]
    if not bindings:
        return {}
    source_instance_id = plugin_source_instance_id()
    return {
        binding["physical_printer_id"]: observe_profile_lan_binding(
            provider, binding, connections, source_instance_id
        )
        for binding in bindings
    }


def configure_profile_lan_bridge(
    provider, physical_printer_id, material_system_id, pairing_code, connection_ref, connections
):
    """Link one printer known to OrcaSlicer; return the page result."""
    source_instance_id = plugin_source_instance_id()
    printers = profile_lan_printers(provider, connections, source_instance_id)
    if not printers:
        return {"ok": False, "code": "notFound"}
    chosen = [item for item in printers if item["connection_ref"] == connection_ref]
    if not chosen and len(printers) == 1 and not connection_ref:
        chosen = printers
    if len(chosen) != 1:
        return {
            "ok": False,
            "code": "choose",
            "candidates": [
                {"connectionRef": item["connection_ref"], "label": item["label"]}
                for item in printers[:MAX_PROFILE_LAN_BRIDGES]
            ],
        }
    connection = chosen[0]
    reading, failure = read_profile_lan_status(provider, connection)
    if reading is None:
        fh_log("%s setup could not read the printer: %s" % (provider, failure))
        return {"ok": False, "code": failure}
    with _PROFILE_LAN_KNOWN_HOSTS_LOCK:
        _PROFILE_LAN_KNOWN_HOSTS[(provider, connection["host"])] = reading["device_id"]
    device_id = reading["device_id"]
    with _PROFILE_LAN_CONFIG_LOCK:
        if any(
            item["device_id"] == device_id and item["physical_printer_id"] != physical_printer_id
            for item in _load_profile_lan_bindings(provider)
        ):
            return {"ok": False, "code": "linked"}
    recovering = _normalize_bridge_recovery_code(pairing_code) is not None
    previous = None
    if recovering:
        with _PROFILE_LAN_CONFIG_LOCK:
            previous = _find_local_bridge_binding(_load_profile_lan_bindings(provider), physical_printer_id)
        if previous is not None and (
            previous["material_system_id"] != material_system_id or previous["device_id"] != device_id
        ):
            return {"ok": False, "code": "linked"}
    paired = _request_orca_bridge(
        pairing_code, provider, physical_printer_id, material_system_id,
        source_instance_id, _profile_lan_capabilities(provider), previous,
    )
    bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else None
    if not _valid_fresh_bridge_token(bridge_token):
        return {"ok": False, "code": "pairing"}
    kind = _profile_lan_identity_kind(provider)
    evidence = _printer_evidence_token(
        paired.get("printer_discovery_key"), "device", kind + "\0" + device_id
    )
    if (
        paired.get("physical_printer_id") != physical_printer_id
        or paired.get("material_system_id") != material_system_id
        or evidence is None
    ):
        # The code belonged to another printer card: give the credential back.
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if previous is not None and previous["device_identity"].get("token") != evidence:
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "linked"}
    binding = {
        **(previous or {}),
        "physical_printer_id": physical_printer_id,
        "material_system_id": material_system_id,
        "bridge_token": bridge_token,
        "device_id": device_id,
        "device_identity": {"kind": kind, "token": evidence},
    }
    host_token = _connection_host_token(paired.get("printer_discovery_key"), connection["host"])
    if host_token:
        # Not the address: a keyed token, by which the printer's other
        # OrcaSlicer profiles are known to be this same device.
        binding["host_token"] = host_token
    if recovering:
        binding["bridge_source_instance_id"] = paired["source_instance_id"]
        # Confirm the proposed hardware before replacing any saved evidence.
        status, body, _retry_after = _post_orca_first_bridge_snapshot(
            bridge_token, build_profile_lan_bridge_snapshot(provider, binding, source_instance_id, reading), recovering=True,
        )
        code = _bridge_report_code(status, body)
        if code in {"linked", "unpaired"}:
            return {"ok": False, "code": code}
        if previous is None and not _orca_recovery_snapshot_confirmed(status, body):
            return {"ok": False, "code": "server"}
    try:
        with _PROFILE_LAN_CONFIG_LOCK:
            current = _load_profile_lan_bindings(provider)
            if recovering and _find_local_bridge_binding(current, physical_printer_id) != previous:
                raise ValueError("local bridge binding changed during recovery")
            bindings = [
                item for item in current
                if item["physical_printer_id"] != physical_printer_id
            ]
            if len(bindings) >= MAX_PROFILE_LAN_BRIDGES:
                raise ValueError("too many %s links" % provider)
            _save_profile_lan_bindings(provider, bindings + [binding])
    except (OSError, ValueError):
        if not recovering:
            revoke_fresh_bridge_token(bridge_token)
        return {"ok": False, "code": "pairing"}
    if recovering:
        return {"ok": True, "code": code}
    status, body, _retry_after = http_post_bridge_json(
        "/printer-bridge/snapshot",
        bridge_token,
        build_profile_lan_bridge_snapshot(provider, binding, source_instance_id, reading),
    )
    code = _bridge_report_code(status, body)
    if code == "linked":
        # FilamentHub will never accept this printer for this card: undo the link.
        _forget_profile_lan_binding(provider, physical_printer_id, bridge_token)
        http_delete_bridge("/printer-bridge/connection", bridge_token)
        return {"ok": False, "code": "linked"}
    # The link itself is saved; a failed first report is retried on refresh.
    return {"ok": True, "code": code}


def handle_profile_lan_message(catalog, msg):
    """Run one page request about an SDCP or Elegoo MQTT printer (called on the UI thread)."""
    msg_type = msg.get("type")
    setup = msg_type.startswith("configure-")
    provider = msg_type[len("configure-"):] if setup else msg_type[:-len("-refresh")]
    result_type = provider + ("-setup-result" if setup else "-refresh-result")
    request_id = msg.get("requestId")
    ids = _positive_ids(msg)
    if not (isinstance(request_id, str) and 0 < len(request_id) <= 100 and ids):
        return
    # Host state is copied here, on the UI thread; the worker only does I/O.
    connections = _snapshot_profile_lan_connections()[provider]
    if setup:
        if not _valid_lan_setup_request(msg):
            return
        pairing_code = msg["pairingCode"]
        connection_ref = msg.get("connectionRef") or ""
        target, typed_address = _lan_setup_target(provider, ids[0], msg, connections)

        def job():
            _run_lan_setup(
                catalog, provider, (request_id, *ids, pairing_code), result_type,
                PROFILE_LAN_WATCH_RUNTIMES[provider], typed_address,
                target is not None and (lambda: configure_profile_lan_bridge(
                    provider, ids[0], ids[1], pairing_code, connection_ref, target
                )),
            )
    else:
        def job():
            try:
                code = observe_profile_lan_bindings(provider, connections, ids[0], ids[1]).get(
                    ids[0], "unpaired"
                )
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("%s refresh failed: %s" % (provider, failure_text(exc)))
                code = "invalid"
            catalog._deliver(
                result_type, requestId=request_id, result={"ok": code == "ok", "code": code}
            )
            if code == "ok":
                _wake_usage_watch(PROFILE_LAN_WATCH_RUNTIMES[provider], (ids[0], ids[1]))

    if BACKGROUND_WORKER.submit(job) is False:
        catalog._deliver(
            result_type, requestId=request_id, result={"ok": False, "code": "unavailable"}
        )


def refresh_profile_lan_bindings_after_sync():
    """Re-read linked SDCP and Elegoo MQTT printers alongside a page-driven sync (UI thread)."""
    providers = [provider for provider in PROFILE_LAN_PROVIDERS if _load_profile_lan_bindings(provider)]
    if not providers:
        return
    connections = _snapshot_profile_lan_connections()

    def job():
        for provider in providers:
            try:
                observe_profile_lan_bindings(provider, connections[provider])
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("%s refresh failed: %s" % (provider, failure_text(exc)))

    BACKGROUND_WORKER.submit(job)


def refresh_profile_lan_connections():
    """Keep the watchers' copy of Orca's SDCP and Elegoo MQTT connections current (UI thread)."""
    now = time.monotonic()
    with _PROFILE_LAN_CONNECTIONS_LOCK:
        checked = _PROFILE_LAN_CONNECTIONS["at"]
        if checked is not None and now - checked < PROFILE_LAN_CONNECTIONS_MAX_AGE_SECONDS:
            return
        # Also the time of a check that found nothing linked.
        _PROFILE_LAN_CONNECTIONS["at"] = now
    linked = [provider for provider in PROFILE_LAN_PROVIDERS if _load_profile_lan_bindings(provider)]
    if not linked:
        return
    _snapshot_profile_lan_connections()
    with _PLUGIN_RUNTIME_LOCK:
        if _PLUGIN_RUNTIME_ACTIVE:
            for provider in linked:
                PROFILE_LAN_WATCH_RUNTIMES[provider].start()


class ProfileLanWatchRuntime(_SlicerEstimateWatchRuntime):
    """Follows every linked printer of one protocol, SDCP or Elegoo MQTT.

    Neither protocol reports the filament a job uses; the slicer's estimate
    of the job is charged while OrcaSlicer is open.
    """

    def __init__(self, provider):
        super().__init__()
        self.provider = provider
        self.thread_name = "filamenthub-%s-watch" % provider.replace("_", "-")
        self.label = "SDCP" if provider == SDCP_PROVIDER else "Elegoo MQTT"
        self.books_folder = provider + "_usage"
        self.job_prefix = provider
        # What an idle SDCP printer said of its last job, by printer card.
        self._ended_jobs = {}

    def _provider(self, binding):
        return self.provider

    def _forget(self, binding):
        _forget_profile_lan_binding(
            self.provider, binding["physical_printer_id"], binding["bridge_token"]
        )

    def _bindings(self):
        return _load_profile_lan_bindings(self.provider)

    def _connections(self):
        with _PROFILE_LAN_CONNECTIONS_LOCK:
            items = _PROFILE_LAN_CONNECTIONS["items"]
        return None if items is None else items.get(self.provider) or []

    def _books_config(self):
        return _profile_lan_config_file(self.provider)

    def _ended_job_state(self, binding):
        return self._ended_jobs.pop(binding["physical_printer_id"], None)

    def _read(self, binding, connections, source_instance_id):
        reading, failure = read_profile_lan_printer(self.provider, binding, connections)
        if reading is None:
            return None, failure
        if self.provider == SDCP_PROVIDER:
            self._ended_jobs[binding["physical_printer_id"]] = sdcp_ended_job_state(
                reading.get("status")
            )
        return build_profile_lan_bridge_snapshot(
            self.provider, binding, source_instance_id, reading
        ), None


PROFILE_LAN_WATCH_RUNTIMES = {
    provider: ProfileLanWatchRuntime(provider) for provider in PROFILE_LAN_PROVIDERS
}


class _PluginRuntimeLifecycleMixin:
    """Use the common lifecycle supplied by every current capability base."""

    def on_load(self):
        configure_plugin_storage()
        start_plugin_runtime(storage_initialized=True)

    def on_cancelled(self):
        stop_plugin_runtime()

    def on_unload(self):
        stop_plugin_runtime()


# --------------------------------------------------------------------------- #
# Slices leaving the slicer
# --------------------------------------------------------------------------- #
# FilamentHub is told only what identifies a slice: the file's name and the
# machine it was sliced for, which Orca writes into the G-code's config block.
# No weights or times — those come from reading the file itself, so a listed
# slice and a calculation can never disagree. The path stays here, behind a key:
# it carries a person's folders, and the site asks for the file through the
# window bridge when they want a calculation.
# Older hosts have no slicing pipeline at all: the capability is declared only
# when the base class exists, so the plugin still loads there without it.
_SLICING = getattr(orca, "slicing", None)
_SLICE_CAPABILITY_BASE = getattr(_SLICING, "SlicingPipelineCapabilityBase", None)
_TAIL_BYTES = 300000
_BINARY_GCODE_MAGIC = b"GCDE"
_SLICE_INDEX_FILE = os.path.join(PLUGIN_DIR, ".fh_slices.json")
_SLICE_REPORT_OUTBOX_FILE = os.path.join(PLUGIN_DIR, ".fh_slice_reports.json")
_SLICE_INDEX_LIMIT = 300
_SLICE_INDEX_LOCK = threading.Lock()
_SLICE_PARSE_LOCK = threading.Lock()
_SLICE_REPORT_OUTBOX_LIMIT = 300
_SLICE_REPORT_OUTBOX_LOCK = threading.Lock()
# Sending a print writes the G-code to a temporary file the host deletes right
# after the upload, so the path alone would be worthless by the time a person
# asks for a calculation. Those slices are kept here instead, newest few only.
_SLICE_CACHE_DIR = os.path.join(PLUGIN_DIR, "slices")
_SLICE_CACHE_FILES = 5
_SLICE_CACHE_LOCK = threading.Lock()
_SLICE_CACHE_BYTES = 500 * 1024 * 1024
_FHUB_IDENTITY_KEY = "fhub_identity_v1"
_FHUB_IDENTITY_KINDS = {
    "material_preset": (user_filament_dir, None),
    "print_profile": (user_process_dir, "process"),
    "printer_profile": (user_machine_dir, "machine"),
}
_FHUB_IDENTITY_RE = re.compile(
    r"^kind=(material_preset|print_profile|printer_profile);"
    r"(?:(?:tool=(\d+));)?id=(\d+)$"
)
_MAX_FHUB_TOOL_INDEX = 255
_MAX_FHUB_IDENTITY_ID = 2 ** 63 - 1


def _serialized_config_values(value):
    """Decode Orca's opt_serialize output without losing material slot order."""
    if value is None:
        return []
    try:
        return [item.strip() for item in next(csv.reader(
            [str(value)], delimiter=";", quotechar='"', escapechar="\\"
        ))]
    except (csv.Error, StopIteration):
        return []


def _managed_identity_id(value, identity_kind):
    """Resolve one selected profile only through a plugin-owned managed file."""
    spec = _FHUB_IDENTITY_KINDS.get(identity_kind)
    if spec is None or not isinstance(value, str):
        return None
    stem = value.strip().strip('"\'').replace("\\", "/").rsplit("/", 1)[-1]
    if not stem or stem in {".", ".."} or "\x00" in stem:
        return None
    folder_factory, managed_kind = spec
    folder = os.path.realpath(folder_factory())
    path = os.path.realpath(os.path.join(folder, stem + ".json"))
    try:
        if os.path.commonpath([folder, path]) != folder or not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            profile = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(profile, dict):
        return None
    if identity_kind == "material_preset":
        return managed_preset_id(path, profile)
    return managed_profile_id(path, profile, managed_kind)


def _fhub_identity_line(identity_kind, entity_id, tool_index=None):
    parts = ["kind=%s" % identity_kind]
    if tool_index is not None:
        parts.append("tool=%d" % int(tool_index))
    parts.append("id=%d" % int(entity_id))
    return "; %s = %s" % (_FHUB_IDENTITY_KEY, ";".join(parts))


def _parse_fhub_identity_value(value):
    match = _FHUB_IDENTITY_RE.fullmatch((value or "").strip())
    if match is None:
        return None
    identity_kind, tool_index, entity_id = match.groups()
    if identity_kind == "material_preset" and tool_index is None:
        return None
    if identity_kind != "material_preset" and tool_index is not None:
        return None
    entity_id = int(entity_id)
    if (
        entity_id <= 0
        or entity_id > _MAX_FHUB_IDENTITY_ID
        or (tool_index is not None and int(tool_index) > _MAX_FHUB_TOOL_INDEX)
    ):
        return None
    return {
        "kind": identity_kind,
        "tool_index": int(tool_index) if tool_index is not None else None,
        "id": entity_id,
    }


def _slice_managed_identities(ctx):
    """Stable FilamentHub identities selected in the resolved slice config."""
    identities = []
    try:
        material_values = _serialized_config_values(
            ctx.config_value("filament_settings_id")
        )
    except Exception:
        material_values = []
    for tool_index, value in enumerate(material_values):
        preset_id = _managed_identity_id(value, "material_preset")
        if preset_id is not None:
            identities.append({
                "kind": "material_preset",
                "tool_index": tool_index,
                "id": preset_id,
            })

    for config_key, identity_kind in (
        ("print_settings_id", "print_profile"),
        ("printer_settings_id", "printer_profile"),
    ):
        try:
            values = _serialized_config_values(ctx.config_value(config_key))
        except Exception:
            values = []
        if not values:
            continue
        profile_id = _managed_identity_id(values[0], identity_kind)
        if profile_id is not None:
            identities.append({"kind": identity_kind, "tool_index": None, "id": profile_id})
    return identities


def _append_fhub_slice_identities(path, identities):
    """Append missing namespaced identity comments; repeated host calls are safe."""
    lines = [
        _fhub_identity_line(item["kind"], item["id"], item.get("tool_index"))
        for item in identities
    ]
    if not lines:
        return True
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            # Appending text would corrupt a binary G-code container.
            if fh.read(4) == _BINARY_GCODE_MAGIC:
                fh_log("slice identity annotation skipped: binary G-code")
                return False
            fh.seek(max(0, size - _TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
        existing = {line.strip() for line in tail.splitlines()}
        missing = [line for line in lines if line not in existing]
        if not missing:
            return True
        with open(path, "ab") as fh:
            if size > 0 and not tail.endswith(("\n", "\r")):
                fh.write(b"\n")
            fh.write(("\n".join(missing) + "\n").encode("utf-8"))
        return True
    except OSError as exc:
        fh_log("slice identity annotation failed: %s" % exc)
        return False


def _read_slice_identity(path):
    """The preset and model Orca names in a produced G-code, plus its version."""
    identity = {}
    try:
        size = os.path.getsize(path)
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(2000)
            fh.seek(max(0, size - _TAIL_BYTES))
            tail = fh.read()
    except OSError:
        return None

    match = re.search(r"generated by OrcaSlicer\s+([\w.+-]+)", head)
    if match:
        identity["slicer_version"] = match.group(1)[:50]
    for line in tail.splitlines():
        s = line.strip()
        if not s.startswith(";"):
            continue
        if "printer_settings_id =" in s:
            identity["printer_settings_id"] = s.split("=", 1)[1].strip().strip('"')[:200]
        elif "print_settings_id =" in s:
            identity["print_settings_id"] = s.split("=", 1)[1].strip().strip('"')[:200]
        elif "printer_model =" in s:
            identity["printer_model"] = s.split("=", 1)[1].strip().strip('"')[:200]
        elif s.startswith("; %s =" % _FHUB_IDENTITY_KEY):
            item = _parse_fhub_identity_value(s.split("=", 1)[1])
            if item is None:
                continue
            if item["kind"] == "printer_profile":
                identity["fhub_printer_profile_id"] = item["id"]
            elif item["kind"] == "print_profile":
                identity["fhub_print_profile_id"] = item["id"]
    return identity or None


def _prune_slice_cache(keep):
    """Keep the newest few copies while they fit the budget; ``keep`` always."""
    try:
        names = os.listdir(_SLICE_CACHE_DIR)
    except OSError:
        return
    entries = []
    for name in names:
        cached = os.path.join(_SLICE_CACHE_DIR, name)
        if _same_file_path(cached, keep):
            continue
        try:
            info = os.stat(cached)
        except OSError:
            continue
        if os.path.isfile(cached):
            entries.append((info.st_mtime, info.st_size, cached))
    entries.sort(reverse=True)
    try:
        total = os.path.getsize(keep)
    except OSError:
        total = 0
    for position, (_mtime, size, cached) in enumerate(entries, start=1):
        total += size
        if position < _SLICE_CACHE_FILES and total <= _SLICE_CACHE_BYTES:
            continue
        try:
            os.remove(cached)
        except OSError:
            pass


def _same_file_path(left, right):
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _slice_cache_slot(index):
    """Where the next copy goes: a slot no key uses, else the longest unused.

    Copies reuse a few fixed names. A host that asks before writing each new
    file name then asks at most once per slot, not on every slice.
    """
    slots = [
        os.path.join(_SLICE_CACHE_DIR, "slice-%d.gcode" % number)
        for number in range(_SLICE_CACHE_FILES)
    ]
    used = {}
    for entry in index.values():
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str):
            continue
        try:
            at = float(entry.get("at") or 0)
        except (TypeError, ValueError):
            at = 0.0
        for slot in slots:
            if _same_file_path(path, slot):
                used[slot] = max(used.get(slot, at), at)
    for slot in slots:
        if slot not in used:
            return slot
    return min(slots, key=lambda slot: used[slot])


def _cache_slice_file(path):
    """A copy the plugin owns, for G-code the host is about to delete.

    The host's file is only read: a copy call would be judged as writing to
    the host's working folder. Keys whose copy sat in the reused slot are
    dropped first, so no key ever leads to another slice's G-code.
    """
    with _SLICE_CACHE_LOCK:
        try:
            os.makedirs(_SLICE_CACHE_DIR, exist_ok=True)
            with _SLICE_INDEX_LOCK:
                index = _load_slice_index()
                cached = _slice_cache_slot(index)
                kept = {
                    key: entry
                    for key, entry in index.items()
                    if not (
                        isinstance(entry, dict)
                        and isinstance(entry.get("path"), str)
                        and _same_file_path(entry["path"], cached)
                    )
                }
                if len(kept) != len(index):
                    write_json_atomic(_SLICE_INDEX_FILE, kept, mode=0o600)
            with open(path, "rb") as original, open(cached, "wb") as copied:
                shutil.copyfileobj(original, copied, 1024 * 1024)
        except OSError:
            return None
        _prune_slice_cache(cached)
        return cached


def _remember_slice_path(path, file_name=""):
    """Keep path and name under a key so the site can ask by key alone.

    The name matters on its own: a calculation labelled with a hash or a
    cache slot tells a person nothing.
    """
    stamp = "%s|%s" % (path, os.path.getmtime(path))
    key = hashlib.sha256(stamp.encode("utf-8")).hexdigest()
    file_name = file_name or os.path.basename(path)
    with _SLICE_INDEX_LOCK:
        known = _load_slice_index().get(key)
    if isinstance(known, dict) and slice_entry_for_key(key):
        # The host tells each of the plugin's capabilities about the same file,
        # and the same slice can be exported again under another name: the
        # latest name is the one the person knows it by.
        if known.get("name") != file_name:
            with _SLICE_INDEX_LOCK:
                index = _load_slice_index()
                entry = index.get(key)
                if isinstance(entry, dict):
                    entry["name"] = file_name
                    write_json_atomic(_SLICE_INDEX_FILE, index, mode=0o600)
        return key
    # The host owns this working file, including File exports' .pp copies.
    # Keep our own bounded copy without probing the OS temporary directory.
    path = _cache_slice_file(path)
    if not path:
        raise OSError("Could not retain the sliced file")
    with _SLICE_INDEX_LOCK:
        index = _load_slice_index()
        index[key] = {"path": path, "name": file_name, "at": time.time()}
        if len(index) > _SLICE_INDEX_LIMIT:
            for stale in list(index)[: len(index) - _SLICE_INDEX_LIMIT]:
                index.pop(stale, None)
        write_json_atomic(_SLICE_INDEX_FILE, index, mode=0o600)
    return key


def _load_slice_index():
    try:
        with open(_SLICE_INDEX_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def slice_entry_for_key(key):
    """The file a key stands for and its name, if it is still where it was."""
    with _SLICE_INDEX_LOCK:
        index = _load_slice_index()
    entry = index.get(key)
    if isinstance(entry, str):  # written by 0.0.7 before names were kept
        entry = {"path": entry, "name": os.path.basename(entry)}
    if not isinstance(entry, dict):
        return None
    path = entry.get("path")
    if not path or not os.path.exists(path):
        return None
    return {"path": path, "name": entry.get("name") or os.path.basename(path)}


def slice_path_for_key(key):
    entry = slice_entry_for_key(key)
    return entry["path"] if entry else None


_SENT_PRINTS_LIMIT = 16
_SENT_PRINT_SLICES = 6
_SENT_PRINT_MAX_AGE_S = 3 * 24 * 3600
# A printer that reports no layer count is matched to the newest slice only
# when the print was sent this soon after it.
_SENT_SLICE_FRESH_S = 2 * 3600
_SENT_PRINTS_LOCK = threading.Lock()


def _sent_prints_file():
    return os.path.join(os.path.dirname(_SLICE_INDEX_FILE), ".fh_sent_prints.json")


def _load_sent_prints():
    try:
        with open(_sent_prints_file(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _print_name_stem(value):
    """A job name as both OrcaSlicer and the printer spell it, without its file endings."""
    name = posixpath.basename(str(value or "").replace("\\", "/")).strip()
    lowered = name.lower()
    for ending in (".gcode.3mf", ".3mf", ".gcode"):
        if lowered.endswith(ending):
            return name[: -len(ending)]
    return name


def remember_sent_print(name, device_id, now=None):
    """Note which of the plugin's kept slices a print sent from this OrcaSlicer came from.

    The host names the project and the printer, not the plate, so the newest
    few slices are noted and the printer's own layer count picks one later.
    """
    name = _print_name_stem(name)[:500]
    with _SLICE_INDEX_LOCK:
        keys = list(_load_slice_index())[-_SENT_PRINT_SLICES:]
    if not name or not keys:
        return False
    record = {
        "name": name, "device_id": str(device_id or "")[:200],
        "slice_keys": keys, "at": time.time() if now is None else now,
    }
    with _SENT_PRINTS_LOCK:
        records = [
            item for item in _load_sent_prints()
            if (item.get("name"), item.get("device_id")) != (record["name"], record["device_id"])
        ]
        records.append(record)
        write_json_atomic(_sent_prints_file(), records[-_SENT_PRINTS_LIMIT:], mode=0o600)
    return True


def bambu_estimate_from_sent_print(config, report, now=None):
    """The filament of a job this OrcaSlicer sent, from the plugin's own copy of its G-code.

    For a job whose file cannot be read back from the printer. The job must
    carry the name the host sent to this printer, and it is the newest of the
    slices noted then with the layer count the printer reports: the host
    sends the slice it made last. Without such a slice the job is left
    uncounted rather than guessed.
    """
    total_layers = _bambu_int(report.get("total_layer_num"))
    names = {
        _print_name_stem(report.get(field))
        for field in ("subtask_name", "gcode_file") if report.get(field)
    } - {""}
    if not names or total_layers is None or total_layers <= 0:
        return None
    serial = _normalized_bambu_serial(config.get("serial"))
    now = time.time() if now is None else now
    with _SENT_PRINTS_LOCK:
        records = _load_sent_prints()
    for record in reversed(records):
        sent_at = record.get("at")
        if not isinstance(sent_at, (int, float)) or not 0 <= now - sent_at <= _SENT_PRINT_MAX_AGE_S:
            continue
        device = _normalized_bambu_serial(record.get("device_id"))
        if record.get("name") not in names or (device and serial and device != serial):
            continue
        for key in reversed(record.get("slice_keys") or []):
            path = slice_path_for_key(key) if isinstance(key, str) else None
            if not path:
                continue
            weights = _weights_from_gcode_path(path)
            if not weights:
                continue
            try:
                with open(path, "rb") as stream:
                    curves = _layer_weights_from_gcode_stream(stream, weights)
                    stream.seek(0)
                    digest = hashlib.sha256()
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(block)
            except OSError:
                continue
            if not curves or max(len(curve) for curve in curves.values()) != total_layers:
                continue
            return {
                "source": "orca_slice", "weights": weights, "layer_weights": curves,
                "layer_source_key": key, "sha256": digest.hexdigest(),
            }
        # The newest print sent under this name is the job; an older one is not.
        return None
    return None


# A printer that counts no filament itself (Elegoo, Prusa, an Anycubic whose
# firmware leaves the count out) is charged the slicer's figure for the job it
# prints, read from the plugin's own copy of that job's G-code. The figures of a
# few kept slices stay in memory.
_SLICE_PROFILES = {}
_SLICE_PROFILES_LIMIT = 8
_SLICE_PROFILES_LOCK = threading.Lock()


def _job_name_key(value):
    """A job name as both a printer and OrcaSlicer may spell it."""
    return "_".join(_print_name_stem(value).lower().split())


def _slice_length_profile(path):
    """What :func:`gcode_length_profile` finds in one kept slice, or None."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    cache_key = (path, info.st_mtime, info.st_size)
    with _SLICE_PROFILES_LOCK:
        if cache_key in _SLICE_PROFILES:
            return _SLICE_PROFILES[cache_key]
    profile = None
    if 0 < info.st_size <= _MAX_GCODE:
        try:
            with open(path, "rb") as stream:
                profile = gcode_length_profile(stream)
        except OSError:
            pass
    with _SLICE_PROFILES_LOCK:
        _SLICE_PROFILES[cache_key] = profile
        while len(_SLICE_PROFILES) > _SLICE_PROFILES_LIMIT:
            _SLICE_PROFILES.pop(next(iter(_SLICE_PROFILES)))
    return profile


def _one_slice_profile(keys, total_layers, tolerance):
    """The figures the slices behind ``keys`` agree on, or None."""
    found = []
    for key in keys:
        entry = slice_entry_for_key(key)
        profile = _slice_length_profile(entry["path"]) if entry else None
        if profile is None:
            continue
        if total_layers and abs(len(profile["lengths"]) - total_layers) > tolerance:
            continue
        found.append(profile)
    if not found:
        return None
    first = found[0]
    for other in found[1:]:
        # The same name sliced again with other settings: which one prints is unknown.
        if len(other["lengths"]) != len(first["lengths"]) or abs(
            other["total_mm"] - first["total_mm"]
        ) > max(1.0, first["total_mm"] * 0.001):
            return None
    return first


def _sent_slice_profile(keys, total_layers, sent_at):
    """The figures of the slice a sent print came from, newest slice first.

    The host sends the slice it made last: with the printer's layer count,
    the newest slice of that count; without one, the newest slice alone, and
    only if it was made shortly before the print was sent.
    """
    for key in reversed(keys):
        entry = slice_entry_for_key(key)
        profile = _slice_length_profile(entry["path"]) if entry else None
        if not total_layers:
            with _SLICE_INDEX_LOCK:
                kept = _load_slice_index().get(key)
            kept_at = kept.get("at") if isinstance(kept, dict) else None
            fresh = isinstance(kept_at, (int, float)) and 0 <= sent_at - kept_at <= _SENT_SLICE_FRESH_S
            return profile if fresh else None
        if profile is not None and len(profile["lengths"]) == total_layers:
            return profile
    return None


def slicer_job_estimate(job_name, total_layers=None, now=None):
    """The slicer's figures for a job this OrcaSlicer sliced, from the plugin's own copy.

    The job is found by the name the printer reports among the slices the
    plugin kept. When none is named so, the slices kept just before the host
    sent a print of that name are tried: the newest of them with the
    printer's layer count, or, from a printer that reports none, the newest
    one if it was fresh. Slices of one name that disagree are left alone
    rather than guessed between. Returns ``{"job", "layers", "lengths",
    "switches", "total_mm"}`` or None.
    """
    wanted = _job_name_key(job_name)
    if not wanted:
        return None
    with _SLICE_INDEX_LOCK:
        index = _load_slice_index()
    named = [
        key for key, item in reversed(list(index.items()))
        if isinstance(item, dict) and _job_name_key(item.get("name")) == wanted
    ]
    profile = None
    for tolerance in ((0, 1) if total_layers else (0,)):
        profile = _one_slice_profile(named, total_layers, tolerance)
        if profile is not None:
            break
    if profile is None:
        now = time.time() if now is None else now
        with _SENT_PRINTS_LOCK:
            records = _load_sent_prints()
        for record in reversed(records):
            sent_at = record.get("at")
            if (
                isinstance(sent_at, (int, float))
                and 0 <= now - sent_at <= _SENT_PRINT_MAX_AGE_S
                and _job_name_key(record.get("name")) == wanted
            ):
                keys = [key for key in record.get("slice_keys") or [] if isinstance(key, str)]
                profile = _sent_slice_profile(keys, total_layers, sent_at)
                break
    if profile is None:
        return None
    return dict(profile, job=job_name, layers=total_layers)


def hurry_usage_watchers():
    """Have the running usage watchers look now instead of at their next round."""
    for runtime in (
        BAMBU_BRIDGE_RUNTIME, FLASHFORGE_WATCH_RUNTIME, MOONRAKER_WATCH_RUNTIME,
        CREALITY_WATCH_RUNTIME, ANYCUBIC_WATCH_RUNTIME, PRUSALINK_WATCH_RUNTIME,
        *PROFILE_LAN_WATCH_RUNTIMES.values(),
    ):
        runtime._wake.set()


def note_host_print_event(event, ctx):
    """React to the host sending a print or a printer of its device list changing state.

    Called for a handful of host events only, possibly from a host thread:
    it writes one small file and sets flags, and never raises into the host.
    """
    try:
        if event == _GCODE_EXPORTED_EVENT:
            keep_exported_slice(ctx)
            return
        if event in _PRINT_SENT_EVENTS and _event_succeeded(event, ctx):
            remember_sent_print(getattr(ctx, "name", ""), getattr(ctx, "device_id", ""))
        hurry_usage_watchers()
    except Exception as exc:
        fh_log("host print event failed: %s" % failure_text(exc))


def _event_succeeded(event, ctx):
    """Whether an event that reports an outcome reports success."""
    if event not in (_UPLOAD_FINISHED_EVENT, _GCODE_EXPORTED_EVENT) or _EVENT_CODE_OK is None:
        return True
    return getattr(ctx, "code", _EVENT_CODE_OK) == _EVENT_CODE_OK


def slicer_estimate_wanted():
    """Whether a linked printer may be charged the slicer's estimate.

    Elegoo and Prusa count no filament, and an Anycubic may leave its count
    out; a Bambu job whose file cannot be read back from the printer falls
    back on the same copies.
    """
    return any(
        os.path.exists(path) for path in (
            ANYCUBIC_CONFIG_FILE, _prusalink_config_file(),
            SDCP_CONFIG_FILE, ELEGOO_MQTT_CONFIG_FILE, BAMBU_CONFIG_FILE,
        )
    )


def keep_exported_slice(ctx):
    """Keep a copy of the G-code OrcaSlicer just wrote, for printers that count no filament.

    The host says so on the slicing thread, for any process preset, so the
    figures of a job no longer wait for the slicing step to be chosen in the
    preset. The copy is named after the model. Returns the key the slice is
    kept under, or None.
    """
    if not _event_succeeded(_GCODE_EXPORTED_EVENT, ctx) or not slicer_estimate_wanted():
        return None
    path = str(getattr(ctx, "msg", "") or "").split("\n", 1)[0].strip()
    if not path.lower().endswith(".gcode") or not os.path.isfile(path):
        return None
    remember_orca_slice_folder(path)
    name = _print_name_stem(getattr(ctx, "name", "")) or "print"
    return _remember_slice_path(path, name + ".gcode")


_UNCOUNTED_PRINT_TEXT = {
    "no_spool_assigned": "usageNotDeductedNoSpool",
    "slot_without_spool": "usageNotDeductedSlot",
}


def notify_uncounted_prints(events):
    """Tell the person at OrcaSlicer that a finished print was not deducted, and why."""
    for event in events:
        skipped = event.get("skipped") if isinstance(event, dict) else None
        if not skipped:
            continue
        reason = skipped[0].get("reason") if isinstance(skipped[0], dict) else None
        try:
            push_native_notification(
                "WarningNotificationLevel",
                ui_text(_UNCOUNTED_PRINT_TEXT.get(reason, "usageNotDeducted")),
            )
        except Exception as exc:
            fh_log("uncounted print notice failed: %s" % failure_text(exc))


_SLICE_DELIVERY_TARGET_LOCK = threading.Lock()
_SLICE_DELIVERY_TARGET = None


def _set_slice_delivery_target(target):
    global _SLICE_DELIVERY_TARGET
    with _SLICE_DELIVERY_TARGET_LOCK:
        _SLICE_DELIVERY_TARGET = target


def _slice_delivery_target():
    with _SLICE_DELIVERY_TARGET_LOCK:
        return _SLICE_DELIVERY_TARGET


def _load_slice_report_outbox():
    try:
        with open(_SLICE_REPORT_OUTBOX_FILE, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def _queue_slice_report(identity):
    source_key = identity.get("source_key")
    if not isinstance(source_key, str) or not source_key:
        raise ValueError("slice report has no source key")
    with _SLICE_REPORT_OUTBOX_LOCK:
        pending = [
            item for item in _load_slice_report_outbox()
            if item.get("source_key") != source_key
        ]
        pending.append(dict(identity))
        pending = pending[-_SLICE_REPORT_OUTBOX_LIMIT:]
        write_json_atomic(_SLICE_REPORT_OUTBOX_FILE, pending, mode=0o600)
    return source_key


def _acknowledge_slice_reports(source_keys):
    acknowledged = {
        key for key in source_keys
        if isinstance(key, str) and 0 < len(key) <= 64
    }
    if not acknowledged:
        return 0
    with _SLICE_REPORT_OUTBOX_LOCK:
        pending = _load_slice_report_outbox()
        kept = [item for item in pending if item.get("source_key") not in acknowledged]
        if len(kept) != len(pending):
            write_json_atomic(_SLICE_REPORT_OUTBOX_FILE, kept, mode=0o600)
        return len(pending) - len(kept)


def _deliver_pending_slice_reports(target=None):
    target = target or _slice_delivery_target()
    if target is None:
        return False
    with _SLICE_REPORT_OUTBOX_LOCK:
        pending = _load_slice_report_outbox()[:25]
    if not pending:
        return False
    target._deliver(
        "slice-report-batch",
        requestId="slice-report-" + uuid.uuid4().hex,
        slices=pending,
    )
    return True


def _push_pending_slice_reports():
    """Offer the queued reports to the open page from the plugin's own worker.

    The slicing worker must never call into the window, but it may hand the
    work to another thread because it does not wait for it. A job that fails or
    finds no page leaves the queue untouched: the page also pulls it on load,
    sign-in and when it regains focus.
    """
    if _slice_delivery_target() is None or not background_threads_permitted():
        return False
    return BACKGROUND_WORKER.submit(_deliver_pending_slice_reports)


def report_slice(gcode_path, output_name="", host=""):
    """Queue one slice, then let the page know, without touching Orca's UI."""
    identity = _read_slice_identity(gcode_path)
    if identity is None:
        return False, ui_text("sliceUnreadable")
    identity["file_name"] = (
        os.path.basename(output_name or gcode_path) or "print.gcode"
    )[:300]
    identity["source_key"] = _remember_slice_path(gcode_path, identity["file_name"])
    identity["source_instance_id"] = plugin_source_instance_id()
    if host:
        identity["target_host"] = host[:50]
    _queue_slice_report(identity)
    _push_pending_slice_reports()
    return True, identity["file_name"]


# The name the host matches against a process preset's slicing_pipeline_plugin.
SLICE_CAPABILITY_NAME = "filamenthub-slice-reporter"
# Speed Dial identifies an action by its title, so this name never changes.
SYNC_ACTION_NAME = "FilamentHub Sync"
SLICE_SETTINGS_DEFAULTS = {"report_slices": True}
SLICE_SETTINGS_COPY_KEYS = (
    "sliceSettingsTitle", "sliceSettingsPurpose", "sliceSettingsStamp",
    "sliceSettingsLocal",
    "sliceSettingsRemote", "sliceSettingsPermission", "sliceSettingsEnable",
)
SLICE_SETTINGS_PAGE = SETTINGS_PAGE.split("</style>", 1)[0] + r"""</style>
<h3 data-copy="sliceSettingsTitle"></h3>
<p data-copy="sliceSettingsPurpose"></p>
<p class="note" data-copy="sliceSettingsStamp"></p>
<p class="note" data-copy="sliceSettingsLocal"></p>
<p class="note" data-copy="sliceSettingsRemote"></p>
<p class="note" data-copy="sliceSettingsPermission"></p>
<p><code id="slice-endpoint" style="overflow-wrap:anywhere"></code></p>
<label class="row" style="margin-top:16px"><input type="checkbox" id="report-slices"><span data-copy="sliceSettingsEnable"></span></label>
<script>
(function () {
  var copy = __COPY__;
  var checkbox = document.getElementById("report-slices");
  var settings = {};
  document.querySelectorAll("[data-copy]").forEach(function (node) {
    node.textContent = copy[node.getAttribute("data-copy")];
  });
  document.getElementById("slice-endpoint").textContent = __ENDPOINT__;
  checkbox.disabled = true;
  window.orca.onConfig(function (config) {
    settings = config && typeof config === "object" && !Array.isArray(config) ? config : {};
    checkbox.checked = settings.report_slices === true;
    checkbox.disabled = !!(window.orca.getContext() || {}).readOnly;
  });
  checkbox.addEventListener("change", function () {
    settings.report_slices = checkbox.checked;
    window.orca.saveConfig(settings);
  });
})();
</script>"""


def render_slice_settings_page():
    catalog = resolved_ui_catalog(refresh_ui_language())
    copy = {key: catalog.get(key, key) for key in SLICE_SETTINGS_COPY_KEYS}
    return SLICE_SETTINGS_PAGE.replace(
        "__COPY__", json.dumps(copy, ensure_ascii=False).replace("</", "<\\/")
    ).replace(
        "__ENDPOINT__", json.dumps(API_BASE + "/orcaslicer/slices").replace("</", "<\\/")
    )


def slice_reporting_enabled(capability):
    get_config = getattr(capability, "get_config", None)
    if not callable(get_config):
        return False
    try:
        settings = json.loads(get_config())
    except Exception as exc:
        fh_log("slice settings unreadable: %s" % failure_text(exc))
        return False
    # Reporting is on until the user turns it off; unreadable settings never send.
    return isinstance(settings, dict) and settings.get(
        "report_slices", SLICE_SETTINGS_DEFAULTS["report_slices"]
    ) is True


class _SliceReporterMixin(_PluginRuntimeLifecycleMixin):
    def get_name(self):
        return SLICE_CAPABILITY_NAME

    def has_config_ui(self):
        return True

    def get_config_ui(self):
        return render_slice_settings_page()

    def get_default_config(self):
        return dict(SLICE_SETTINGS_DEFAULTS)

    def execute(self, ctx):
        step = getattr(ctx, "step", None)
        step_enum = getattr(_SLICING, "Step", None)
        post = getattr(step_enum, "psGCodePostProcess", None)
        if post is None:
            post = getattr(_SLICING, "psGCodePostProcess", None)
        if step is not None and post is not None and step != post:
            return orca.ExecutionResult.skipped(ui_text("sliceWrongStep"))

        path = getattr(ctx, "gcode_path", "") or ""
        if not path or not os.path.exists(path):
            return orca.ExecutionResult.skipped(ui_text("sliceNotReady"))

        # The identity comments stay in the file whether or not the person
        # opted into reporting: the website needs them to recognise the material.
        # A failure here must never spoil an export the person asked for.
        try:
            identities = _slice_managed_identities(ctx)
            annotated = _append_fhub_slice_identities(path, identities)
        except Exception as exc:
            fh_log("slice identity annotation failed: %s" % exc)
            annotated = False
        if not annotated:
            return orca.ExecutionResult.skipped(ui_text("sliceUnreadable"))

        if not slice_reporting_enabled(self):
            if identities:
                return orca.ExecutionResult.success(ui_text(
                    "sliceIdentityStamped",
                    name=os.path.basename(getattr(ctx, "output_name", "") or path),
                ))
            return orca.ExecutionResult.skipped(ui_text("sliceReportingDisabled"))

        try:
            sent, reason = report_slice(
                path,
                getattr(ctx, "output_name", "") or "",
                getattr(ctx, "host", "") or "",
            )
        except Exception as exc:
            # A failed report must never spoil an export the person asked for.
            fh_log("slice report failed: %s" % exc)
            return orca.ExecutionResult.skipped(ui_text("sliceReportFailed"))
        if not sent:
            return orca.ExecutionResult.skipped(reason)
        return orca.ExecutionResult.success(ui_text("sliceQueued", name=reason))


if _SLICE_CAPABILITY_BASE is not None:
    class FilamentHubSliceReporter(_SliceReporterMixin, _SLICE_CAPABILITY_BASE):
        pass
else:
    FilamentHubSliceReporter = None


# --------------------------------------------------------------------------- #
# The capability
# --------------------------------------------------------------------------- #

# Messages the FilamentHub page sends on every load, focus or poll.
_ROUTINE_HOST_MESSAGES = frozenset({
    "plugin-capabilities-request",
    "request-slice-reports",
    "auth-state",
    "auth-token",
    "host-ready",
})

class FilamentHubCatalog(
    _PluginRuntimeLifecycleMixin,
    orca.script.ScriptPluginCapabilityBase,
):
    win = None

    def get_name(self):
        return "FilamentHub Catalog"

    def _open(self):
        # Idempotent: repeated Run keeps the existing host-managed window.
        if self.win is not None and self.win.is_open():
            return False
        prime_background_runtime(explicit=True)
        self._session_sync_started = False
        self._local_window = None
        self._local_dialog_session = ""
        self._local_dialog_context = None
        self._direct_bridge_session = secrets.token_urlsafe(32)
        self.win = orca.host.ui.create_window(
            title="FilamentHub", html=render_direct_page(self._direct_bridge_session),
            width=1080,
            height=760,
            on_message=self.on_message,
            on_close=self.on_close,
        )
        _set_slice_delivery_target(self)
        return True

    def _report_local_dialog_state(self, open_, outcome=None):
        context = self._local_dialog_context or {}
        provider = context.get("provider")
        if provider not in {"bambu", "moonraker"}:
            return
        payload = {"provider": provider, "open": bool(open_)}
        if provider == "bambu":
            payload.update(
                physicalPrinterId=context.get("physicalPrinterId"),
                materialSystemId=context.get("materialSystemId"),
            )
        if not open_ and outcome in {"saved", "cancelled", "removed"}:
            payload["outcome"] = outcome
        self._deliver("local-printer-setup-state", **payload)
        if provider == "bambu" and not open_ and outcome == "cancelled" and context.get("pairingCode"):
            # Closing the window is the most common end of a Bambu setup; the
            # site keeps an earlier failure reason over this one.
            BACKGROUND_WORKER.submit(
                report_printer_bridge_setup_attempt,
                context["pairingCode"], "bambu", "orca_plugin_lan", "dialog", "cancelled",
            )

    def _request_fresh_pairing_code(self, physical_printer_id, material_system_id):
        """Ask the open site page for a new pairing code; None when it cannot give one.

        Only the page the person is connecting from may issue it: the main
        window must be open and the local setup window must belong to this
        printer. Nothing is issued in the background.
        """
        context = getattr(self, "_local_dialog_context", None) or {}
        if (
            self.win is None
            or getattr(self, "_local_window", None) is None
            or context.get("provider") != "bambu"
            or context.get("physicalPrinterId") != physical_printer_id
            or context.get("materialSystemId") != material_system_id
        ):
            fh_log("bambu_pairing_renew_skipped: reason=no_setup_page")
            return None
        request_id = secrets.token_urlsafe(16)
        waiter = {
            "event": threading.Event(),
            "code": None,
            "physicalPrinterId": physical_printer_id,
            "materialSystemId": material_system_id,
        }
        with _PAIRING_RENEWAL_LOCK:
            renewals = self.__dict__.setdefault("_pairing_renewals", {})
            renewals[request_id] = waiter
        try:
            delivered = self._deliver(
                "bambu-pairing-code-needed",
                requestId=request_id,
                physicalPrinterId=physical_printer_id,
                materialSystemId=material_system_id,
            )
            if delivered is False:
                fh_log("bambu_pairing_renew_skipped: reason=page_closed")
                return None
            if not waiter["event"].wait(PAIRING_RENEW_TIMEOUT_SECONDS):
                fh_log("bambu_pairing_renew_skipped: reason=no_answer")
                return None
        finally:
            with _PAIRING_RENEWAL_LOCK:
                self.__dict__.get("_pairing_renewals", {}).pop(request_id, None)
        if not waiter["code"]:
            fh_log("bambu_pairing_renew_skipped: reason=page_declined")
            return None
        context = getattr(self, "_local_dialog_context", None)
        if isinstance(context, dict) and context.get("physicalPrinterId") == physical_printer_id:
            # A later "window closed" report must name the code that is alive.
            context["pairingCode"] = waiter["code"]
        return waiter["code"]

    def _accept_fresh_pairing_code(self, msg):
        request_id = msg.get("requestId")
        if not isinstance(request_id, str):
            return
        with _PAIRING_RENEWAL_LOCK:
            waiter = self.__dict__.get("_pairing_renewals", {}).get(request_id)
            if waiter is None or waiter["event"].is_set():
                return
            if (
                msg.get("physicalPrinterId") != waiter["physicalPrinterId"]
                or msg.get("materialSystemId") != waiter["materialSystemId"]
            ):
                return
            code = msg.get("pairingCode")
            if isinstance(code, str) and 8 <= len(code) <= 32:
                waiter["code"] = code
            waiter["event"].set()

    def _cancel_pairing_renewals(self):
        with _PAIRING_RENEWAL_LOCK:
            for waiter in self.__dict__.get("_pairing_renewals", {}).values():
                waiter["event"].set()

    def _on_local_dialog_close(self):
        if self._local_window is None:
            return
        self._cancel_pairing_renewals()
        self._local_window = None
        self._local_dialog_session = ""
        self._report_local_dialog_state(False, "cancelled")
        self._local_dialog_context = None

    def _close_local_dialog(self, outcome="cancelled"):
        window = self._local_window
        if window is None:
            return
        self._report_local_dialog_state(False, outcome)
        self._local_window = None
        self._local_dialog_session = ""
        self._local_dialog_context = None
        try:
            window.close()
        except Exception:
            pass

    def _on_local_dialog_message(self, msg):
        """Bind messages from the native setup window to that window instance.

        Older Orca hosts can serialize the page message differently and may not
        preserve the extra session field reliably.  The callback itself is
        already registered only on the separately-created local dialog, so it
        is the stronger binding boundary.  Keep the direct page's bridge
        session checks unchanged.
        """
        fh_log("Local setup host callback entered: %s" % type(msg).__name__)
        if isinstance(msg, str):
            try:
                msg = json.loads(msg)
            except (TypeError, ValueError):
                fh_log("Local setup host callback rejected non-JSON string")
                return
        if not isinstance(msg, dict):
            fh_log("Local setup host callback rejected non-object payload")
            return
        fh_log(
            "Local setup host callback payload: type=%s source=%s has_bridge=%s has_local=%s"
            % (
                str(msg.get("type") or "")[:80],
                str(msg.get("source") or "")[:80],
                bool(msg.get("bridgeSession")),
                bool(msg.get("localDialogSession")),
            )
        )
        bound = dict(msg)
        bound.pop("bridgeSession", None)
        bound["localDialogSession"] = self._local_dialog_session
        self.on_message(bound)

    def _open_local_dialog(self, action):
        """Open one host-owned credential dialog without any local listener."""
        if not isinstance(action, dict):
            return False
        action_type = action.get("type")
        provider = "bambu" if action_type == "configure-bambu" else "moonraker"
        if action_type not in {"configure-bambu", "printer-setup-manual"}:
            return False
        if provider == "bambu":
            action = {
                key: action.get(key)
                for key in (
                    "type",
                    "physicalPrinterId",
                    "materialSystemId",
                    "printerName",
                    "pairingCode",
                    "connectionRef",
                    # Typed on the page already: not asked for twice.
                    "host",
                )
            }
        else:
            action = {
                key: action.get(key)
                for key in ("type", "requestId", "host", "connectionRef", "copy")
            }
        address = action.get("host")
        if not isinstance(address, str) or len(address) > MAX_TYPED_ADDRESS_LENGTH:
            action["host"] = ""
        current = self._local_window
        if current is not None:
            try:
                if current.is_open():
                    return False
            except Exception:
                pass
        self._local_dialog_session = secrets.token_urlsafe(32)
        self._local_dialog_context = {
            "provider": provider,
            "physicalPrinterId": action.get("physicalPrinterId"),
            "materialSystemId": action.get("materialSystemId"),
            "pairingCode": action.get("pairingCode") if provider == "bambu" else None,
        }
        self._local_window = orca.host.ui.create_window(
            title="FilamentHub",
            html=render_local_dialog(action, self._local_dialog_session),
            width=640,
            height=720 if provider == "bambu" else 460,
            on_message=(
                self._on_local_dialog_message
                if provider == "bambu"
                else self.on_message
            ),
            on_close=self._on_local_dialog_close,
        )
        self._report_local_dialog_state(True)
        return True

    def _host_profiles(self, scope, *, log_errors=True):
        profiles = {}
        for kind in PROFILE_KINDS:
            if sync_scope_includes(scope, kind):
                if log_errors:
                    items, complete = scan_user_profiles_checked(kind)
                else:
                    items, complete = scan_user_profiles_checked(kind, log_errors=False)
                profiles[kind] = {"items": items, "complete": complete}
        return profiles

    def _snapshot_speed_dial_presets(self):
        """Copy host state on the UI thread. No plugin I/O or thread creation."""
        refresh_ui_language()
        refresh_user_preset_folder()
        return (
            self._known_filament_preset_names(),
            _snapshot_printer_observations(),
            _snapshot_local_moonraker_connections(),
            _snapshot_user_filament_sources(),
            _snapshot_loaded_managed_presets(log_errors=False),
            self._host_profiles("all", log_errors=False),
        )

    def _prepare_sync(self, token, scope, announce, operation_id, trigger, *, snapshot=None):
        """Read sync inputs on the UI thread, or use a snapshot taken there.

        Returns the positional arguments of _do_sync.
        """
        if snapshot is None:
            include_filaments = sync_scope_includes(scope, "filament")
            include_printers = sync_scope_includes(scope, "machine")
            known = self._known_filament_preset_names() if include_filaments else set()
            if include_filaments:
                refresh_user_preset_folder()
            observations = observe_printer_presets() if include_printers else []
            moonraker_connections = (
                observe_local_moonraker_connections(observations)
                if include_printers else []
            )
            active_filaments = scan_active_user_filaments() if include_filaments else []
            loaded_presets = _snapshot_loaded_managed_presets() if include_filaments else None
            host_profiles = self._host_profiles(scope)
        else:
            known, printer_data, moonraker_data, sources, loaded_presets, host_profiles = snapshot
            observations = _resolve_printer_observations(printer_data)
            moonraker_connections = _resolve_local_moonraker_connections(observations, *moonraker_data)
            active_filaments = _read_saved_filament_sources(sources)
        source_instance_id = plugin_source_instance_id()
        return (
            token,
            known,
            announce,
            active_filaments,
            host_profiles,
            observations,
            source_instance_id,
            moonraker_connections,
            loaded_presets,
            scope,
            operation_id,
            trigger,
        )

    def _start_sync(self, scope="all", announce=True, operation_id="", trigger="manual"):
        if scope not in SYNC_SCOPES:
            return False
        saved = load_saved_auth() or {}
        token = saved.get("accessToken") or ""
        if not token:
            # An automatic run without a capability simply waits for the page
            # to hand one over after sign-in; only an explicit Sync explains it.
            if operation_id or trigger == "manual":
                self._deliver_sync_result(
                    ui_text("syncSignIn"),
                    operation_id=operation_id,
                    scope=scope,
                    status="warning",
                )
            return False
        operation_id = operation_id or ("sync-" + secrets.token_hex(8))
        denied_before = worker_denial_count()
        args = self._prepare_sync(token, scope, announce, operation_id, trigger)
        if (
            not BACKGROUND_WORKER.submit(self._do_sync, *args)
            and worker_denial_count() > denied_before
        ):
            self._report_background_denied(operation_id, scope)
            return False
        return True

    def _start_background_sync(self, scope, trigger, *, snapshot=None, submit=None):
        """Start a sync that answers through native notifications, not the page.

        Unlike _start_sync it carries no operation id, so _do_sync treats it as
        an automatic run and never posts to the page. Worker callers must pass
        a snapshot captured on the UI thread.
        """
        token = (load_saved_auth() or {}).get("accessToken") or ""
        if not token or scope not in SYNC_SCOPES:
            return False
        if snapshot is None:
            args = self._prepare_sync(token, scope, False, "", trigger)
        else:
            args = self._prepare_sync(token, scope, False, "", trigger, snapshot=snapshot)
        return (submit or BACKGROUND_WORKER.submit)(self._do_sync, *args)

    def _saved_preset_scope(self, name):
        """Sync scope of the collection holding a just-saved preset, else None.

        The PresetSaved context carries no preset type, so the name is looked
        up in every user-visible collection; a name found in none or in more
        than one is not guessed.
        """
        if not name:
            return None
        try:
            bundle = orca.host.preset_bundle()
            found = set()
            for scope, attribute in (
                ("filament", "filaments"),
                ("process", "prints"),
                ("machine", "printers"),
            ):
                collection = getattr(bundle, attribute)
                for index in range(collection.size()):
                    if collection.preset(index).name == name:
                        found.add(scope)
                        break
        except Exception:
            return None
        return next(iter(found)) if len(found) == 1 else None

    def _on_preset_saved(self, ctx):
        """Sync a preset OrcaSlicer just saved. Runs on the UI thread."""
        try:
            refresh_ui_language()
            if not plugin_setting("auto_sync"):
                return
            if not (load_saved_auth() or {}).get("accessToken"):
                return
            if _THREADS_REFUSED:
                push_background_denied_notice_once()
                return
            scope = self._saved_preset_scope(str(getattr(ctx, "name", "") or ""))
            # A machine sync also reads Moonraker/Happy Hare over the LAN
            # (sync_happy_hare_topologies), which no preset save may start.
            if scope not in PRESET_SAVED_SYNC_SCOPES:
                return
            token = (load_saved_auth() or {}).get("accessToken") or ""
            sequence = _next_preset_saved_sequence(scope)
            args = self._prepare_sync(token, scope, False, "", "preset-saved")
            denied_before = worker_denial_count()
            if (
                not BACKGROUND_WORKER.submit(
                    self._do_preset_saved_sync, scope, sequence, *args
                )
                and worker_denial_count() > denied_before
            ):
                push_background_denied_notice_once()
        except Exception as exc:
            fh_log("preset-saved sync not started: %s" % failure_text(exc))

    def _do_preset_saved_sync(self, scope, sequence, *sync_args):
        # The worker is serial and must not sleep to debounce: a job queued
        # behind a running sync drops itself once a newer save of the same
        # kind queued its own snapshot.
        if not _preset_saved_sequence_is_latest(scope, sequence):
            return
        self._do_sync(*sync_args)

    def on_lifecycle_event(self, event, ctx):
        if event != _PRESET_SAVED_EVENT:
            if event in _NOTED_HOST_EVENTS:
                note_host_print_event(event, ctx)
            return
        self._on_preset_saved(ctx)

    def _auto_sync(self, announce=False, scope="all", trigger="auto"):
        if _THREADS_REFUSED:
            return False
        return self._start_sync(
            scope=scope,
            announce=announce,
            trigger=trigger,
        )

    def execute(self):
        self._open()
        return orca.ExecutionResult.success(ui_text("catalogOpened"))

    def on_close(self):
        self._cancel_pairing_renewals()
        self._close_local_dialog()
        if _slice_delivery_target() is self:
            _set_slice_delivery_target(None)
        self.win = None

    def on_unload(self):
        self.on_close()
        stop_plugin_runtime()

    def _known_filament_preset_names(self):
        # Names of every filament preset OrcaSlicer currently has (system + user).
        # Read on the UI thread; used to validate an imported preset's parent.
        names = set()
        try:
            filaments = orca.host.preset_bundle().filaments
            for i in range(filaments.size()):
                names.add(filaments.preset(i).name)
        except Exception:
            pass
        return names

    def _slice_hook_state(self):
        """Whether the process preset in use asks the host to run our step.

        Host reads only happen on the UI thread, so this is gathered in
        on_message and handed to the worker that answers the site.
        """
        try:
            preset = orca.host.preset_bundle().current_process_preset()
            enabled = preset.config_value("slicing_pipeline_plugin")
            name = preset.name
        except Exception:
            return None
        if isinstance(enabled, str):
            enabled = [part for part in re.split(r"[;,]", enabled) if part]
        elif not isinstance(enabled, (list, tuple)):
            enabled = []
        return {
            "enabled": SLICE_CAPABILITY_NAME in [str(item).strip() for item in enabled],
            "preset": str(name or "")[:120],
        }

    def _deliver(self, message_type, **data):
        payload = {"source": "filamenthub-host", "type": message_type}
        payload.update(data)
        return post_window(self.win, payload)

    def _announce_workstation_key(self):
        """Tell the page whether this machine already holds a background key.

        The page owns the site session: it issues a key when none is stored and
        revokes the stored one when the user signs out.
        """
        try:
            self._deliver(
                "workstation-key-state",
                keyId=load_workstation_key_id() if load_workstation_key() else None,
                name=workstation_key_name(),
            )
        except Exception as exc:
            fh_log("workstation key state not delivered: %s" % failure_text(exc))

    def _deliver_local(self, message_type, **data):
        payload = {"source": "filamenthub-host", "type": message_type}
        payload.update(data)
        return post_window(self._local_window, payload)

    def _deliver_sync_result(self, text, draft_count=0, operation_id="", scope="all",
                             status="success", contours=None, notify=True,
                             connection_review=False):
        draft_count = max(0, int(draft_count or 0))
        payload = {
            "text": text,
            "draftCount": draft_count,
            "operationId": operation_id,
            "scope": scope,
            "status": status,
            "contours": list(contours or []),
            "notify": bool(notify),
            "connectionReview": bool(connection_review),
        }
        self._deliver("sync-result", **payload)

    def _deliver_notice(self, text, status="info"):
        payload = {"text": text, "status": status}
        self._deliver("plugin-notice", **payload)

    def _deliver_printer_bundle_result(
        self,
        request_id,
        text,
        status="success",
        physical_printer_id=0,
        installed=False,
    ):
        payload = {
            "requestId": request_id,
            "text": text,
            "status": status,
            "physicalPrinterId": int(physical_printer_id or 0),
            "installed": bool(installed),
        }
        self._deliver("printer-bundle-result", **payload)

    def _deliver_printer_bundle_status(self, request_id, installed_printer_ids):
        payload = {
            "requestId": request_id,
            "status": "success",
            "installedPrinterIds": sorted(set(installed_printer_ids)),
        }
        self._deliver("printer-bundle-status-result", **payload)

    def _deliver_printer_recovery(self, message_type, request_id, status="success", **data):
        payload = {"requestId": request_id, "status": status}
        payload.update(data)
        self._deliver(message_type, **payload)

    def _deliver_recovery(self, items):
        self._deliver("recover-list", items=items)

    def _deliver_slice_result(self, result):
        self._deliver("parsed-slice", result=result)

    def _deliver_happy_hare_result(self, request_id, result):
        self._deliver(
            "happy-hare-result",
            requestId=request_id,
            result=result,
        )

    def _deliver_bambu_material_result(self, request_id, result):
        self._deliver(
            "bambu-material-result",
            requestId=request_id,
            result=result,
        )

    def _begin_immediate_material_request(self, provider, request_id, fingerprint):
        """Bound and deduplicate device commands within this open host session."""
        if not hasattr(self, "_material_request_lock"):
            self._material_request_lock = threading.Lock()
            self._material_requests = {}
        now = time.monotonic()
        key = (provider, request_id)
        cached_result = None
        replay_mismatch = False
        with self._material_request_lock:
            self._material_requests = {
                item_key: item for item_key, item in self._material_requests.items()
                if item["expires"] > now
            }
            existing = self._material_requests.get(key)
            if existing is not None:
                if existing.get("fingerprint") != fingerprint:
                    replay_mismatch = True
                else:
                    cached_result = existing.get("result")
            else:
                self._material_requests[key] = {
                    "expires": now + 300.0,
                    "fingerprint": fingerprint,
                    "result": None,
                }
        if existing is not None:
            if replay_mismatch:
                cached_result = {
                    "ok": False,
                    "code": "replay_mismatch",
                    "operation": fingerprint[0],
                    "physicalPrinterId": fingerprint[1],
                    "materialSystemId": fingerprint[2],
                    "applied": False,
                    "observationUploaded": False,
                }
            if cached_result is not None:
                if provider == "bambu":
                    self._deliver_bambu_material_result(request_id, cached_result)
                else:
                    self._deliver_happy_hare_result(request_id, cached_result)
            return False
        return True

    def _finish_immediate_material_request(self, provider, request_id, result):
        if hasattr(self, "_material_request_lock"):
            with self._material_request_lock:
                entry = self._material_requests.get((provider, request_id))
                if entry is not None:
                    entry["result"] = dict(result)
        if provider == "bambu":
            self._deliver_bambu_material_result(request_id, result)
        else:
            self._deliver_happy_hare_result(request_id, result)

    def _setup_discovery(
        self,
        context,
        observations=(),
        refresh=False,
        scan_network=True,
    ):
        cached = getattr(self, "_printer_discovery", {})
        now = time.monotonic()
        same_account = cached.get("account_scope") == context["account_scope"]
        if same_account and now < cached.get("expires", 0) and (
            not scan_network
            or not refresh
            or now - cached.get("scanned", 0) < 5
        ):
            return cached
        # Opening the wizard is not the person pressing "Search".
        if scan_network and (refresh or not lan_search_refused_lately()):
            network, complete = discover_lan_printers()
        else:
            network, complete = [], False
        known_bambu = [item for item in load_bambu_config()["printers"] if _saved_bambu_is_ours(item, context)]
        bound = {item["connection_ref"]: item for item in context["bindings"]
                 if item.get("status") == "bound"}
        # Another member's card for the same machine: shown as already there.
        workshop = {
            item["token"]: item["physical_printer_id"]
            for item in context.get("workshop_identities") or ()
            if isinstance(item, dict) and item.get("kind") == "bambu_serial"
            and isinstance(item.get("token"), str) and isinstance(item.get("physical_printer_id"), int)
        }
        items = {}
        for candidate in network:
            item = dict(candidate)
            identity = item.get("serial") or item.get("print_host") or item["host"]
            ref = "lan-" + _printer_evidence_token(context["discovery_key"], "discovery", item["provider"] + "\0" + identity)
            item.update(connection_ref=ref, account_scope=context["account_scope"])
            item["physical_printer_id"] = (bound.get(ref) or {}).get("physical_printer_id")
            if item["provider"] == "bambu":
                matches = [known for known in known_bambu if _normalized_bambu_serial(known.get("serial")) == item.get("serial")]
                if len(matches) == 1:
                    item["physical_printer_id"] = matches[0]["physical_printer_id"]
                elif item["physical_printer_id"] is None:
                    shared = _shared_identity(
                        "bambu_serial", _normalized_bambu_serial(item.get("serial")),
                        context.get("shared_discovery_key") or "",
                    )
                    item["physical_printer_id"] = workshop.get(shared["token"]) if shared else None
            items[ref] = item
        # Saved access remains useful while the device is quiet. Never call it found.
        for known in known_bambu:
            if any(item.get("physical_printer_id") == known["physical_printer_id"] for item in items.values()):
                continue
            ref = "lan-" + _printer_evidence_token(context["discovery_key"], "discovery", "bambu\0" + known["serial"])
            items[ref] = {"provider": "bambu", "connection_ref": ref, "host": known["host"],
                          "serial": known["serial"], "label": "Bambu Lab", "source": "saved",
                          "physical_printer_id": known["physical_printer_id"], "account_scope": context["account_scope"]}
        for observation in observations:
            model = str(observation.get("printer_model") or "")
            if not model.lower().startswith("bambu") and observation.get("host_type") != "bambu":
                continue
            host = _bambu_host_hint(observation.get("print_host"))
            if not host or any(item.get("host") == host for item in items.values()):
                continue
            ref = observation.get("connection_ref") or "lan-" + _printer_evidence_token(context["discovery_key"], "discovery", "bambu\0" + host)
            items[ref] = {"provider": "bambu", "connection_ref": ref, "host": host,
                          "label": str(observation.get("preset_name") or model or "Bambu Lab")[:200],
                          "printer_model": model[:200], "source": "profile",
                          "physical_printer_id": (bound.get(ref) or {}).get("physical_printer_id"),
                          "account_scope": context["account_scope"]}
        cached = {
            "account_scope": context["account_scope"],
            "scanned": now if scan_network else 0,
            "expires": now + 300,
            "items": list(items.values())[:_DISCOVERY_LIMIT],
            "complete": complete,
            "attempted": scan_network,
        }
        self._printer_discovery = cached
        return cached

    def _do_prepare_bambu(self, binding, observations, token):
        refresh = binding.get("refresh") is True
        context = {}
        # Explicit Search local network is a host-local operation. Do not make
        # it wait for, or depend on, the remote setup context endpoint.
        if token and not refresh:
            try:
                context = printer_setup_context(token)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                # The selected Orca profile is still a useful local-only hint
                # when an old account token cannot resolve the exact binding.
                context = {}
        candidates = []
        discovery_attempted = refresh
        discovery_complete = True
        if refresh:
            try:
                network, discovery_complete = discover_lan_printers()
            except (OSError, PluginLifecycleStopped):
                network, discovery_complete = [], False
            candidates = [dict(item) for item in network if item.get("provider") == "bambu"]
        if context:
            discovery = self._setup_discovery(
                context,
                observations,
                refresh=False,
                scan_network=False,
            )
            if not refresh:
                discovery_attempted = discovery.get("attempted") is True
                discovery_complete = discovery.get("complete", True)
                candidates = [dict(item) for item in discovery["items"] if item["provider"] == "bambu"
                              and item.get("physical_printer_id") in {None, binding["physicalPrinterId"]}]
            selected_ref = binding.get("connectionRef")
            candidates.sort(key=lambda item: (item["connection_ref"] != selected_ref,
                            item.get("physical_printer_id") != binding["physicalPrinterId"], item["source"] != "network"))
        seen = {item["host"].lower() for item in candidates}
        candidates.extend(dict(item, source="profile") for item in bambu_host_candidates(
            observations, context, binding["physicalPrinterId"],
        ) if item["host"].lower() not in seen)
        # Only the host-owned local dialog receives addresses/serials. The web gets opaque refs.
        local, local_status = load_bambu_config_diagnostic()
        saved = _owned_bambu_connection(
            local, context, binding["physicalPrinterId"], binding["materialSystemId"]
        )
        needs_repair = saved is not None and (
            not saved.get("bridge_token") or _normalize_bridge_recovery_code(binding["pairingCode"]) is not None
        )
        if needs_repair:
            fh_log("bambu_bridge_repair_required")
            candidates = [{"host": saved["host"], "serial": saved["serial"],
                           "source": "saved", "repair": True}] + [
                item for item in candidates if item.get("host") != saved["host"]
            ]
        self._deliver_native_setup(
            "bambu-setup-candidates",
            requestId=binding.get("requestId", ""),
            physicalPrinterId=binding["physicalPrinterId"],
            materialSystemId=binding["materialSystemId"],
            pairingCode=binding["pairingCode"],
            candidates=[{key: item.get(key, "") for key in ("host", "label", "serial", "source", "connection_ref", "repair")}
                        for item in candidates[:_DISCOVERY_LIMIT]],
            discoveryComplete=discovery_complete,
            discoveryAttempted=discovery_attempted,
            hasSavedConnection=saved is not None,
            needsRepair=needs_repair,
            materialWriteEnabled=(
                _bambu_material_write_enabled(saved) if saved is not None
                else False if context else None
            ),
            materialWriteSerial=saved.get("serial") if saved is not None else None,
            localConfigStatus=local_status,
        )

    def _deliver_native_setup(self, message_type, **payload):
        if message_type == "printer-setup-auth-required":
            action = dict(payload)
            action["type"] = "printer-setup-manual"
            self._open_local_dialog(action)
            return
        if message_type in {"bambu-setup-candidates", "bambu-setup-result"}:
            # Local addresses and serials must never fall back to the remote
            # page if the credential dialog closed while a worker was running.
            return self._deliver_local(message_type, **payload)
        self._deliver(message_type, **payload)

    def _do_check_slices(self, wanted, hook):
        alive = [key for key in wanted if slice_path_for_key(key)]
        self._deliver("slices-alive", keys=alive, hook=hook)

    def _do_configure_bambu(
        self,
        physical_printer_id,
        material_system_id,
        host,
        access_code,
        serial,
        pairing_code,
        request_id="",
        token="",
        material_write_enabled=None,
    ):
        recovering = _normalize_bridge_recovery_code(pairing_code) is not None

        def finish(key, status, stage=""):
            if request_id:
                self._deliver_native_setup(
                    "bambu-setup-result", requestId=request_id,
                    physicalPrinterId=physical_printer_id, materialSystemId=material_system_id,
                    ok=status == "success", code=key,
                )
            else:
                self._deliver_notice(ui_text(key), status)
            if not recovering and status == "error" and key != "bambuSiteUnreachable":
                # After the result is shown: the user must not wait for this.
                try:
                    report_printer_bridge_setup_attempt(
                        pairing_code, "bambu", "orca_plugin_lan",
                        stage or _SETUP_REPORT_STAGES.get(key, "unknown"), key,
                    )
                except (OSError, TypeError, ValueError):
                    fh_log("printer setup attempt report failed")

        if material_write_enabled is not None and type(material_write_enabled) is not bool:
            finish("bambuInvalid", "error")
            return
        bridge_token = ""
        previous_local = None
        try:
            with _BAMBU_CONFIG_LOCK:
                local, local_status = load_bambu_config_diagnostic()
                if local_status in {"corrupt", "unreadable"}:
                    finish("bambuLocalConfigCorrupt", "error")
                    return
                if local_status == "missing":
                    # Commit the source identity before consuming a pairing code.
                    save_bambu_config(local)
            previous_local = json.loads(json.dumps(local))
            saved_binding = next(
                (
                    item for item in local["printers"]
                    if item.get("physical_printer_id") == physical_printer_id
                ),
                None,
            )
            repairing = not access_code or (recovering and saved_binding is not None)
            if repairing:
                if saved_binding is None:
                    finish("bambuCodeRequired", "error")
                    return
                try:
                    context = printer_setup_context(token) if token else {}
                except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                    finish("bambuRepairUnavailable", "error")
                    return
                saved = _owned_bambu_connection(
                    local, context, physical_printer_id, material_system_id
                )
                if (saved is None or (saved.get("bridge_token") and not recovering)
                        or host != saved["host"]
                        or _normalized_bambu_serial(serial) != _normalized_bambu_serial(saved["serial"])):
                    finish("bambuRepairUnavailable", "error")
                    return
                host, access_code, serial = saved["host"], saved["access_code"], saved["serial"]
            # An empty serial is the normal case: the wildcard report topic
            # carries it, so the address and the access code are enough.
            serial = _normalized_bambu_serial(serial)
            pending = {
                "physical_printer_id": physical_printer_id,
                "material_system_id": material_system_id,
                "host": host,
                "access_code": access_code,
                "serial": serial,
            }
            fh_log("Bambu setup: reading local MQTT snapshot")
            try:
                _resolved_bambu_address(host)
                discovered_serial, report = read_bambu_lan_snapshot(pending)
            except (OSError, ValueError) as exc:
                stage, key = bambu_setup_failure(exc, bool(serial))
                if key == "bambuLanAuthRejected":
                    fh_log("bambu_lan_auth_rejected")
                fh_log("bambu_setup_failed: stage=%s code=%s error=%s" % (stage, key, failure_text(exc)))
                finish(key, "error", stage)
                return
            connected_serial = _normalized_bambu_serial(discovered_serial)
            if not connected_serial:
                fh_log("Bambu setup: MQTT response did not contain a serial")
                finish("bambuSerialRequired", "error")
                return
            if serial and connected_serial != serial:
                finish("bambuInvalid", "error", "report")
                return
            selected_material_write = _bambu_material_write_choice(
                saved_binding, connected_serial, material_write_enabled
            )
            pending["material_write_enabled"] = selected_material_write
            fh_log("Bambu setup: local MQTT snapshot received")
            _assert_bambu_binding_available(
                local,
                physical_printer_id,
                connected_serial,
            )
            # Pairing rotates the server credential immediately. Reserve one
            # durable compensation slot before consuming the one-time code so
            # a later network failure can never evict an older pending token.
            if not recovering and not can_queue_fresh_bambu_revoke():
                finish("bambuPairingFailed", "error")
                return
            def pair(code):
                return http_post_json(
                    "/printer-bridge/pair",
                    "",
                    {
                        "pairing_code": code,
                        "provider": "bambu",
                        "transport": "orca_plugin_lan",
                        "source_instance_id": local["source_instance_id"],
                        "plugin_version": PLUGIN_VERSION,
                        "capabilities": _bambu_connection_capabilities(pending, report),
                    },
                )

            if recovering:
                expected_source = (
                    _bridge_binding_source(saved_binding, local["source_instance_id"]) if saved_binding else None
                )
                paired = _recover_orca_bridge(
                    pairing_code, "bambu", physical_printer_id, material_system_id, expected_source,
                )
                if paired is None:
                    finish("bambuPairingFailed", "error")
                    return
            else:
                pair_status, pair_body = pair(pairing_code)
                fh_log("Bambu setup: pairing request returned HTTP %s" % pair_status)
                renewed = False
                if pair_status == 401:
                    # 401 means the code ran out or was already spent
                    # (pair_printer_bridge). The printer check took the person
                    # minutes; ask the open page for a new code and try once more,
                    # so they do not have to start over.
                    fh_log("bambu_pairing_rejected: attempt=1")
                    fresh_code = self._request_fresh_pairing_code(
                        physical_printer_id, material_system_id
                    )
                    if fresh_code:
                        renewed = True
                        pairing_code = fresh_code
                        pair_status, pair_body = pair(pairing_code)
                        fh_log("Bambu setup: renewed pairing returned HTTP %s" % pair_status)
                        if pair_status == 401:
                            fh_log("bambu_pairing_rejected: attempt=2")
                if pair_status != 200:
                    # 0 means the site was not reached.
                    finish(
                        ("bambuPairingRenewFailed" if renewed else "bambuPairingExpired")
                        if pair_status == 401
                        else "bambuSiteUnreachable" if pair_status == 0
                        else "bambuPairingFailed",
                        "error",
                    )
                    return
                paired = json.loads(pair_body.decode("utf-8"))
            bridge_token = paired.get("bridge_token") if isinstance(paired, dict) else ""
            if not isinstance(bridge_token, str) or not bridge_token.startswith("fhpb_"):
                finish("bambuPairingFailed", "error")
                return
            if (paired.get("physical_printer_id") != physical_printer_id
                    or paired.get("material_system_id") != material_system_id):
                # Reject the newly issued credential without replacing or
                # removing a previous local connection for this printer.
                rejected_token, bridge_token = bridge_token, ""
                if not recovering:
                    revoke_fresh_bridge_token(rejected_token)
                finish("bambuPairingFailed", "error")
                return
            device_identity = _bambu_device_identity(
                paired.get("printer_discovery_key"),
                connected_serial,
            )
            if repairing and device_identity != saved_binding.get("device_identity"):
                if not recovering:
                    revoke_fresh_bridge_token(bridge_token)
                finish("bambuRepairUnavailable", "error")
                return
            snapshot_reply = None
            if recovering and saved_binding is None:
                proposed = {
                    **pending,
                    "serial": connected_serial,
                    "device_identity": device_identity,
                    "bridge_source_instance_id": paired["source_instance_id"],
                }
                snapshot_reply = _post_orca_first_bridge_snapshot(
                    bridge_token, build_bambu_bridge_snapshot(proposed, local["source_instance_id"], report),
                    recovering=True,
                )
                status, body, _ = snapshot_reply
                if not _orca_recovery_snapshot_confirmed(status, body):
                    key = "bambuSiteUnreachable" if status == 0 else "bambuPairingFailed"
                    finish(key, "error", "snapshot")
                    return
            configured = configure_bambu_bridge(
                physical_printer_id,
                material_system_id,
                host,
                access_code,
                connected_serial,
                bridge_token,
                device_identity,
                material_write_enabled=selected_material_write,
                bridge_source_instance_id=paired.get("source_instance_id") if recovering else None,
                expected_binding=saved_binding,
                expected_source_instance_id=local["source_instance_id"],
            )
            stored = next(
                (
                    item
                    for item in configured["printers"]
                    if item["physical_printer_id"] == physical_printer_id
                ),
                None,
            )
            if stored is None:
                raise ValueError("Bambu bridge was not persisted")
            if snapshot_reply is None:
                snapshot = build_bambu_bridge_snapshot(stored, configured["source_instance_id"], report)
                snapshot_reply = _post_orca_first_bridge_snapshot(
                    bridge_token, snapshot, recovering=recovering,
                )
            snapshot_status, body, _ = snapshot_reply
            if recovering:
                if snapshot_status == 401 or _bridge_report_code(snapshot_status, body) == "linked":
                    invalidate_interrupted_bambu_binding(
                        physical_printer_id, bridge_token, previous_local, restore_hardware=True,
                    )
                    finish("bambuRepairRequired" if snapshot_status == 401 else "bambuPairingFailed",
                           "error", "snapshot")
                    return
            elif snapshot_status in {401, 409}:
                if snapshot_status == 401:
                    invalidate_bambu_bridge_token(physical_printer_id, bridge_token)
                else:
                    revoke_fresh_bridge_token(bridge_token)
                    invalidate_interrupted_bambu_binding(
                        physical_printer_id, bridge_token, previous_local
                    )
                finish("bambuRepairRequired" if snapshot_status == 401 else "bambuPairingFailed", "error", "snapshot")
                return
            if snapshot_status != 200:
                # The durable local binding is valid and the background
                # reader will retry.  Do not claim that data was received;
                # the site distinguishes a paired bridge from last_seen_at.
                fh_log("Initial Bambu bridge upload failed: HTTP %s" % snapshot_status)
        except (
            OSError,
            TypeError,
            ValueError,
            UnicodeDecodeError,
            PluginLifecycleStopped,
        ) as exc:
            fh_log("Bambu setup failed: %s" % failure_text(exc))
            # Pairing consumes the one-time code.  If local persistence fails
            # afterwards, revoke the fresh server credential so the site never
            # remains green while no local reader can possibly use it.
            if bridge_token and not recovering:
                try:
                    revoke_fresh_bridge_token(bridge_token)
                except (OSError, TypeError, ValueError):
                    pass
                if previous_local is not None:
                    try:
                        invalidate_interrupted_bambu_binding(
                            physical_printer_id,
                            bridge_token,
                            previous_local,
                        )
                    except (OSError, ValueError):
                        fh_log("bambu_local_config_repair_deferred")
            finish("bambuInvalid", "error")
            return
        wake_bambu_bridge_runtime()
        finish("bambuSaved", "success")

    def _do_remove_bambu(self, physical_printer_id):
        local, local_status = load_bambu_config_diagnostic()
        if local_status in {"corrupt", "unreadable"}:
            self._deliver_notice(ui_text("bambuLocalConfigCorrupt"), "error")
            return
        configured = next(
            (
                item
                for item in local["printers"]
                if item["physical_printer_id"] == physical_printer_id
            ),
            None,
        )
        bridge_token = configured.get("bridge_token") if configured else ""
        revoke_status = 204
        if bridge_token:
            # User-selected removal obeys the active lifecycle, unlike the
            # compensation path for a just-issued token after plugin unload.
            revoke_status = http_delete_bridge("/printer-bridge/connection", bridge_token)
            if revoke_status not in {204, 401}:
                queue_fresh_bambu_revoke(bridge_token)
        try:
            removed = remove_bambu_bridge(physical_printer_id, expected_binding=configured)
        except (OSError, ValueError):
            self._deliver_notice(ui_text("bambuRemoveFailed"), "error")
            return
        if configured is not None and not removed:
            self._deliver_notice(ui_text("bambuRemoveFailed"), "error")
            return
        wake_bambu_bridge_runtime()
        self._deliver_notice(
            ui_text("bambuRemoved" if revoke_status in {204, 401} else "bambuRemovedServerPending"),
            "success" if revoke_status in {204, 401} else "warning",
        )

    def _do_bambu_material_action(
        self,
        request_id,
        operation,
        physical_printer_id,
        material_system_id,
        token,
        host_profiles,
        expected_desired=None,
    ):
        def finish(**result):
            result.setdefault("operation", operation)
            result.setdefault("physicalPrinterId", physical_printer_id)
            result.setdefault("materialSystemId", material_system_id)
            self._deliver_bambu_material_result(request_id, result)

        if not token:
            finish(ok=False, code="auth")
            return
        local, binding = _bambu_local_binding(
            physical_printer_id, material_system_id
        )
        if binding is None:
            finish(ok=False, code="connection_not_found")
            return
        if operation == "apply" and not _bambu_material_write_enabled(binding):
            finish(ok=False, code="material_write_disabled", applied=False)
            return
        inventory, inventory_error = _plugin_material_server_inventory(
            token, source_instance_id=local["source_instance_id"]
        )
        if inventory_error or inventory is None:
            finish(ok=False, code=inventory_error or "server")
            return
        device = next(
            (
                item
                for item in inventory["printers"]
                if item.get("id") == physical_printer_id
            ),
            None,
        )
        if device is None:
            finish(ok=False, code="connection_not_found")
            return
        assignments = _bambu_server_assignments(device, material_system_id)
        if assignments is None:
            finish(ok=False, code="material_system_not_found")
            return
        current_expected = _bambu_assignment_snapshot(assignments)
        if operation == "apply" and expected_desired != current_expected:
            finish(ok=False, code="stale_preview", desiredAssignments=current_expected)
            return
        try:
            serial, report = read_bambu_lan_snapshot(binding)
        except (OSError, PermissionError, TimeoutError, ValueError):
            finish(ok=False, code="unreachable")
            return
        if binding.get("serial") and serial != binding.get("serial"):
            finish(ok=False, code="printer_changed")
            return
        changes, unresolved, targets = _bambu_material_preview(
            report, assignments, host_profiles
        )
        if not _bambu_material_feed_ready(report, targets):
            finish(ok=False, code="printer_state_incomplete", applied=False)
            return
        print_state = _BAMBU_STATES.get(
            str(report.get("gcode_state") or "").strip().upper(), "unknown"
        )
        common = {
            "printState": print_state,
            "changes": changes,
            "unresolved": unresolved,
            "desiredAssignments": current_expected,
        }
        if operation == "preview":
            finish(ok=True, **common)
            return
        if not changes:
            finish(ok=True, applied=True, remainingChanges=[], **common)
            return
        selected_targets = {
            item["slot"]: targets[item["slot"]]
            for item in changes
            if item["slot"] in targets
        }
        try:
            applied = apply_bambu_material_targets(binding, selected_targets)
        except (OSError, PermissionError, TimeoutError, ValueError):
            finish(ok=False, code="unreachable", **common)
            return
        final_report = applied.get("report") if isinstance(applied, dict) else None
        if isinstance(final_report, dict):
            snapshot = build_bambu_bridge_snapshot(
                binding,
                local["source_instance_id"],
                final_report,
            )
            status, _, _ = http_post_bridge_json(
                "/printer-bridge/snapshot", binding["bridge_token"], snapshot
            )
            if status == 401:
                invalidate_bambu_bridge_token(
                    physical_printer_id, binding.get("bridge_token")
                )
            elif status != 200:
                fh_log("Bambu post-apply snapshot upload failed: HTTP %s" % status)
        if not applied.get("ok"):
            finish(ok=False, code=applied.get("code") or "verification_failed", **common)
            return
        final_changes, final_unresolved, _ = _bambu_material_preview(
            final_report, assignments, host_profiles
        )
        finish(
            ok=True,
            applied=True,
            changes=changes,
            unresolved=final_unresolved,
            desiredAssignments=current_expected,
            remainingChanges=final_changes,
            printState=_BAMBU_STATES.get(
                str(final_report.get("gcode_state") or "").strip().upper(),
                "unknown",
            ),
        )
        wake_bambu_bridge_runtime()

    def _do_bambu_material_immediate(
        self,
        request_id,
        operation,
        physical_printer_id,
        material_system_id,
        token,
        host_profiles,
        commit,
        deadline,
    ):
        def finish(**result):
            result.setdefault("operation", operation)
            result.setdefault("physicalPrinterId", physical_printer_id)
            result.setdefault("materialSystemId", material_system_id)
            self._finish_immediate_material_request(
                "bambu", request_id, result
            )

        if not token:
            finish(ok=False, code="auth", applied=False, observationUploaded=False)
            return
        local, binding = _bambu_local_binding(
            physical_printer_id, material_system_id
        )
        if binding is None:
            finish(ok=False, code="connection_not_found", applied=False,
                   observationUploaded=False)
            return
        if operation == "assign" and not _bambu_material_write_enabled(binding):
            finish(ok=False, code="material_write_disabled", applied=False,
                   observationUploaded=False)
            return

        if operation == "refresh":
            try:
                serial, report = read_bambu_lan_snapshot(binding)
                current, source_instance_id = _prepare_bambu_observation(
                    binding, serial
                )
                snapshot = build_bambu_bridge_snapshot(
                    current, source_instance_id, report
                )
            except (OSError, PermissionError, TimeoutError, TypeError, ValueError):
                finish(ok=False, code="unreachable", applied=False,
                       observationUploaded=False)
                return
            status, _, _ = http_post_bridge_json(
                "/printer-bridge/snapshot", current["bridge_token"], snapshot
            )
            if status == 401:
                invalidate_bambu_bridge_token(
                    physical_printer_id, current.get("bridge_token")
                )
            finish(
                ok=status == 200,
                code=None if status == 200 else "snapshot_failed",
                applied=False,
                observationUploaded=status == 200,
            )
            return

        if time.monotonic() > deadline:
            finish(ok=False, code="expired", applied=False,
                   observationUploaded=False)
            return
        _device, _system, _slot, context_error = _material_commit_context(
            token,
            local["source_instance_id"],
            "bambu",
            physical_printer_id,
            material_system_id,
            commit,
        )
        if context_error:
            finish(ok=False, code=context_error, applied=False,
                   observationUploaded=False)
            return
        if commit.get("desired") is None:
            finish(ok=False, code="physical_clear_unsupported", applied=False,
                   observationUploaded=False)
            return
        if (
            commit["desired"].get("presetId") is None
            or commit["desired"].get("spoolId") is None
        ):
            finish(ok=False, code="assignment_incomplete", applied=False,
                   observationUploaded=False)
            return
        target, target_error = _bambu_committed_spool_target(
            binding, commit, host_profiles
        )
        if target_error:
            finish(ok=False, code=target_error, applied=False,
                   observationUploaded=False)
            return
        if time.monotonic() > deadline:
            finish(ok=False, code="expired", applied=False,
                   observationUploaded=False)
            return
        # Re-read the server commit immediately before the first device read.
        _device, _system, _slot, context_error = _material_commit_context(
            token,
            local["source_instance_id"],
            "bambu",
            physical_printer_id,
            material_system_id,
            commit,
        )
        if context_error:
            finish(ok=False, code=context_error, applied=False,
                   observationUploaded=False)
            return
        if time.monotonic() >= deadline:
            finish(ok=False, code="expired", applied=False,
                   observationUploaded=False)
            return
        try:
            applied = apply_bambu_material_targets(
                binding,
                {commit["providerIndex"]: target},
                absolute_deadline=deadline,
            )
        except (OSError, PermissionError, TimeoutError, TypeError, ValueError):
            finish(ok=False, code="unreachable", applied=False,
                   observationUploaded=False)
            return
        report = applied.get("report") if isinstance(applied, dict) else None
        upload_status = 0
        if isinstance(report, dict):
            try:
                snapshot = build_bambu_bridge_snapshot(
                    binding, local["source_instance_id"], report
                )
                upload_status, _, _ = http_post_bridge_json(
                    "/printer-bridge/snapshot", binding["bridge_token"], snapshot
                )
            except (KeyError, TypeError, ValueError):
                upload_status = 0
            if upload_status == 401:
                invalidate_bambu_bridge_token(
                    physical_printer_id, binding.get("bridge_token")
                )
        write_ok = bool(isinstance(applied, dict) and applied.get("ok"))
        if not write_ok:
            finish(
                ok=False,
                code=(applied.get("code") if isinstance(applied, dict) else None)
                or "verification_failed",
                applied=False,
                observationUploaded=upload_status == 200,
            )
            return
        if upload_status != 200:
            finish(ok=False, code="snapshot_failed", applied=True,
                   observationUploaded=False)
            return
        finish(ok=True, code=None, applied=True, observationUploaded=True)
        wake_bambu_bridge_runtime()

    # on_message runs on the UI thread — offload network + disk work to a worker.
    def _do_parse_slice(self, key, token, file_name=""):
        entry = slice_entry_for_key(key)
        path = entry["path"] if entry else ""
        if not path:
            self._deliver_slice_result({"sourceKey": key, "error": "gone"})
            return
        if not token:
            self._deliver_slice_result({"sourceKey": key, "error": "auth"})
            return
        if not _SLICE_PARSE_LOCK.acquire(False):
            self._deliver_slice_result({"sourceKey": key, "error": "busy"})
            return
        # The list is what a person is looking at, so the name they see there
        # wins; the remembered one covers slices seen before names were kept.
        name = file_name or entry["name"]
        generation = BACKGROUND_WORKER.current_job_generation()

        def run():
            try:
                BACKGROUND_WORKER.run_in_generation(
                    generation, self._parse_slice, key, token, path, name
                )
            finally:
                _SLICE_PARSE_LOCK.release()

        # Walking every move of a long print takes a minute or more. The single
        # worker also runs sync, so the read gets its own thread; it still
        # carries the worker's lifecycle generation and stops when the plugin
        # is unloaded.
        reader = threading.Thread(target=run, name="filamenthub-slice-parse", daemon=True)
        if not start_audited_thread(reader, "slice parser"):
            _SLICE_PARSE_LOCK.release()
            self._deliver_slice_result({"sourceKey": key, "error": "read"})

    def _parse_slice(self, key, token, path, name):
        """Cut the slice down to what the site reads, send only that, deliver the answer."""

        def finish(**result):
            self._deliver_slice_result(dict(result, sourceKey=key))

        def report(fraction):
            self._deliver("parse-slice-progress", sourceKey=key, fraction=round(fraction, 3))

        try:
            try:
                fields, parts = build_slice_excerpt(path, name, report)
            except SliceExcerptError as exc:
                fh_log("slice excerpt refused for %s: %s" % (os.path.basename(path), exc.code))
                finish(error="read", code=exc.code)
                return
            except OSError as exc:
                fh_log("slice read failed for %s: %s" % (os.path.basename(path), exc))
                finish(error="read" if os.path.exists(path) else "gone")
                return
            status, body = http_post_slice_excerpt(token, fields, parts)
            if status != 200:
                fh_log("slice parse HTTP %s for %s" % (status, os.path.basename(path)))
                code = _http_error_shape(body)
                finish(
                    error="http",
                    status=status,
                    code=code if re.fullmatch(r"ERR_[A-Z0-9_]{1,90}", code) else "",
                )
                return
            try:
                jobs = json.loads(body.decode("utf-8"))["jobs"]
            except (ValueError, UnicodeDecodeError, KeyError, TypeError):
                jobs = None
            if not (
                isinstance(jobs, list)
                and jobs
                and all(isinstance(job, dict) for job in jobs)
            ):
                finish(error="body")
                return
            # `parsed` stays for a page that predates plates.
            finish(jobs=jobs, parsed=jobs[0])
        except PluginLifecycleStopped:
            return
        except Exception as exc:
            fh_log("slice parse failed for %s: %s" % (os.path.basename(path), exc))
            finish(error="read")

    def _do_happy_hare_action(
        self,
        request_id,
        operation,
        physical_printer_id,
        material_system_id,
        token,
        local_connections,
        expected_desired=None,
    ):
        def finish(**result):
            result.setdefault("operation", operation)
            result.setdefault("physicalPrinterId", physical_printer_id)
            result.setdefault("materialSystemId", material_system_id)
            self._deliver_happy_hare_result(request_id, result)

        if not token:
            finish(ok=False, code="auth")
            return
        try:
            extra = verified_local_setup_connections(token)
        except (ValueError, OSError):
            finish(ok=False, code="server")
            return
        local_connections = list(local_connections) + extra
        connection, snapshot, device, error = resolve_happy_hare_connection(
            token,
            local_connections,
            physical_printer_id,
        )
        if error or connection is None or snapshot is None or device is None:
            finish(ok=False, code=error or "connection_not_found")
            return
        snapshot_status, _snapshot_result = upload_happy_hare_snapshot(
            token, physical_printer_id, snapshot
        )
        if snapshot_status != 200:
            finish(
                ok=False,
                code=(
                    "auth" if snapshot_status == 401
                    else "access" if snapshot_status == 403
                    else "server"
                ),
                status=snapshot_status,
            )
            return
        if "inventory_key_digest" in device and (
            not snapshot.get("inventory_key_digest")
            or snapshot["inventory_key_digest"] != device["inventory_key_digest"]
        ):
            finish(ok=False, code="inventory_not_connected")
            return
        desired = _desired_happy_hare_spools(device, material_system_id)
        if desired is None:
            finish(ok=False, code="material_system_not_found")
            return
        preview_status, reconciliation = request_happy_hare_reconciliation(
            token,
            "preview",
            physical_printer_id,
            material_system_id,
            connection,
            snapshot,
        )
        if preview_status != 200:
            finish(
                ok=False,
                code=(
                    "auth" if preview_status == 401
                    else "access" if preview_status == 403
                    else "server"
                ),
                status=preview_status,
            )
            return
        changes = reconciliation.get("changes") or []
        import_changes = reconciliation.get("importChanges") or []
        common = {
            "gateCount": snapshot["gate_count"],
            "printerHostname": snapshot.get("printer_hostname") or None,
            "spoolmanSupport": snapshot.get("spoolman_support") or None,
            "printState": snapshot.get("print_state") or None,
            "changes": changes,
            "importChanges": import_changes,
            "unresolved": reconciliation.get("unresolved") or [],
            "desiredAssignments": reconciliation.get("desiredAssignments") or [],
        }
        desired = {
            item["gate"]: item.get("spool_id")
            for item in common["desiredAssignments"]
        }
        if operation == "preview":
            finish(ok=True, **common)
            return
        current_expected = reconciliation.get("desiredAssignments") or []
        if expected_desired != current_expected:
            finish(ok=False, code="stale_preview", **common)
            return
        if operation == "adopt":
            needs_refresh = any(
                item.get("source") == "last_known" for item in import_changes
            )
            if needs_refresh and snapshot.get("spoolman_support") != "pull":
                finish(ok=False, code="pull_required", **common)
                return
            if needs_refresh and snapshot.get("print_state") in {"printing", "paused"}:
                finish(ok=False, code="printer_busy", **common)
                return
            adopt_status, adopted = request_happy_hare_reconciliation(
                token,
                "adopt",
                physical_printer_id,
                material_system_id,
                connection,
                snapshot,
                expected_desired=current_expected,
            )
            if adopt_status != 200:
                finish(
                    ok=False,
                    code=(
                        "auth" if adopt_status == 401
                        else "access" if adopt_status == 403
                        else "stale_preview" if adopt_status == 409
                        else "server"
                    ),
                    status=adopt_status,
                    **common,
                )
                return
            if not needs_refresh:
                finish(
                    ok=True,
                    adopted=True,
                    adoptedGates=adopted.get("adoptedGates") or 0,
                    **common,
                )
                return
            for item in import_changes:
                desired[item["gate"]] = item.get("proposedSpoolId")
            common["adopted"] = True
            common["adoptedGates"] = adopted.get("adoptedGates") or 0
        elif snapshot.get("spoolman_support") != "pull":
            finish(ok=False, code="pull_required", **common)
            return
        elif not snapshot.get("spool_ids_known"):
            finish(ok=False, code="spool_ids_unavailable", **common)
            return
        if snapshot.get("print_state") in {"printing", "paused"}:
            finish(ok=False, code="printer_busy", **common)
            return
        if operation == "apply" and not changes:
            finish(ok=True, applied=False, remainingChanges=[], **common)
            return

        # The browser can select only this allowlisted operation. In pull mode
        # Happy Hare rebuilds the map from the FilamentHub-backed Spoolman API;
        # no web-supplied G-code or LAN credential crosses this boundary.
        command_status, _command_result, _command_error = _moonraker_json(
            connection,
            "/printer/gcode/script",
            {"script": "MMU_SPOOLMAN REFRESH=1"},
        )
        if command_status != 200:
            finish(ok=False, code="command_failed", status=command_status, **common)
            return
        refreshed = None
        remaining = changes
        for delay in (0.5, 1.0, 2.0, 3.0):
            time.sleep(delay)
            try:
                candidate = read_happy_hare_snapshot(connection)
            except (RuntimeError, ValueError):
                continue
            refreshed = candidate
            remaining = (
                _happy_hare_assignment_changes(
                    candidate["actual_spool_ids"], desired
                )
                if candidate.get("spool_ids_known")
                else changes
            )
            if not remaining:
                break
        if refreshed is None:
            finish(ok=False, code="verification_failed", **common)
            return
        upload_happy_hare_snapshot(token, physical_printer_id, refreshed)
        final_common = dict(common)
        for key in (
            "gateCount",
            "printerHostname",
            "spoolmanSupport",
            "printState",
            "changes",
        ):
            final_common.pop(key, None)
        finish(
            ok=not remaining,
            code=None if not remaining else "not_applied",
            applied=True,
            remainingChanges=remaining,
            gateCount=refreshed["gate_count"],
            printerHostname=refreshed.get("printer_hostname") or None,
            spoolmanSupport=refreshed.get("spoolman_support") or None,
            printState=refreshed.get("print_state") or None,
            changes=changes,
            **final_common,
        )

    def _do_happy_hare_material_immediate(
        self,
        request_id,
        operation,
        physical_printer_id,
        material_system_id,
        token,
        local_connections,
        commit,
        deadline,
    ):
        def finish(**result):
            result.setdefault("operation", operation)
            result.setdefault("physicalPrinterId", physical_printer_id)
            result.setdefault("materialSystemId", material_system_id)
            self._finish_immediate_material_request(
                "happy-hare", request_id, result
            )

        if not token:
            finish(ok=False, code="auth", applied=False, observationUploaded=False)
            return
        try:
            extra = verified_local_setup_connections(token)
        except (ValueError, OSError):
            finish(ok=False, code="server", applied=False, observationUploaded=False)
            return
        local_connections = list(local_connections) + extra
        source_instance_id = plugin_source_instance_id()
        inventory, inventory_error = _plugin_material_server_inventory(
            token, source_instance_id=source_instance_id
        )
        if inventory_error or inventory is None:
            finish(ok=False, code=inventory_error or "server", applied=False,
                   observationUploaded=False)
            return
        device = next(
            (item for item in inventory["printers"]
             if item.get("id") == physical_printer_id),
            None,
        )
        if device is None:
            finish(ok=False, code="connection_not_found", applied=False,
                   observationUploaded=False)
            return
        requested_system = next(
            (
                item for item in device.get("material_systems") or []
                if isinstance(item, dict)
                and item.get("id") == material_system_id
                and item.get("provider") == "happy_hare"
            ),
            None,
        )
        if requested_system is None:
            finish(ok=False, code="material_system_not_found", applied=False,
                   observationUploaded=False)
            return
        if operation == "assign":
            if time.monotonic() > deadline:
                finish(ok=False, code="expired", applied=False,
                       observationUploaded=False)
                return
            device, _system, _slot, context_error = _material_commit_context(
                token,
                source_instance_id,
                "happy_hare",
                physical_printer_id,
                material_system_id,
                commit,
            )
            if context_error:
                finish(ok=False, code=context_error, applied=False,
                       observationUploaded=False)
                return
            if commit.get("desired") is None:
                finish(ok=False, code="physical_clear_unsupported", applied=False,
                       observationUploaded=False)
                return
            if (
                commit["desired"].get("presetId") is None
                or commit["desired"].get("spoolId") is None
            ):
                finish(ok=False, code="assignment_incomplete", applied=False,
                       observationUploaded=False)
                return
            inventory = {
                "source_instance_id": source_instance_id,
                "printers": [device],
            }

        connection, snapshot, device, error = resolve_happy_hare_connection(
            token,
            local_connections,
            physical_printer_id,
            inventory=inventory,
        )
        if error or connection is None or snapshot is None or device is None:
            finish(ok=False, code=error or "connection_not_found", applied=False,
                   observationUploaded=False)
            return
        if "inventory_key_digest" in device and (
            not snapshot.get("inventory_key_digest")
            or snapshot["inventory_key_digest"] != device["inventory_key_digest"]
        ):
            finish(ok=False, code="inventory_not_connected", applied=False,
                   observationUploaded=False)
            return

        if operation == "refresh":
            status, _result = upload_happy_hare_snapshot(
                token, physical_printer_id, snapshot
            )
            finish(
                ok=status == 200,
                code=None if status == 200 else (
                    "auth" if status == 401
                    else "access" if status == 403
                    else "snapshot_failed"
                ),
                applied=False,
                observationUploaded=status == 200,
            )
            return

        if snapshot.get("spoolman_support") != "pull":
            finish(ok=False, code="pull_required", applied=False,
                   observationUploaded=False)
            return
        if not snapshot.get("spool_ids_known"):
            finish(ok=False, code="spool_ids_unavailable", applied=False,
                   observationUploaded=False)
            return
        if snapshot.get("print_state") in {"printing", "paused"}:
            finish(ok=False, code="printer_busy", applied=False,
                   observationUploaded=False)
            return
        desired = _desired_happy_hare_spools(device, material_system_id)
        if desired is None:
            finish(ok=False, code="material_system_not_found", applied=False,
                   observationUploaded=False)
            return
        provider_index = commit.get("providerIndex")
        if (
            provider_index not in desired
            or provider_index >= snapshot.get("gate_count", 0)
        ):
            finish(ok=False, code="slot_not_found", applied=False,
                   observationUploaded=False)
            return
        changes = _happy_hare_assignment_changes(
            snapshot["actual_spool_ids"], desired
        )
        if not changes:
            _current, _system, _slot, context_error = _material_commit_context(
                token,
                source_instance_id,
                "happy_hare",
                physical_printer_id,
                material_system_id,
                commit,
            )
            if context_error:
                finish(ok=False, code=context_error, applied=False,
                       observationUploaded=False)
                return
            status, _result = upload_happy_hare_snapshot(
                token, physical_printer_id, snapshot
            )
            finish(
                ok=status == 200,
                code=None if status == 200 else "snapshot_failed",
                applied=status == 200,
                observationUploaded=status == 200,
            )
            return
        if time.monotonic() > deadline:
            finish(ok=False, code="expired", applied=False,
                   observationUploaded=False)
            return
        # The command pulls the newest server map. The repeated exact commit
        # check prevents an old browser request from initiating that pull.
        current_device, _system, _slot, context_error = _material_commit_context(
            token,
            source_instance_id,
            "happy_hare",
            physical_printer_id,
            material_system_id,
            commit,
        )
        if context_error:
            finish(ok=False, code=context_error, applied=False,
                   observationUploaded=False)
            return
        desired = _desired_happy_hare_spools(
            current_device, material_system_id
        )
        if desired is None:
            finish(ok=False, code="material_system_not_found", applied=False,
                   observationUploaded=False)
            return
        if time.monotonic() >= deadline:
            finish(ok=False, code="expired", applied=False,
                   observationUploaded=False)
            return
        command_status, _command_result, _command_error = _moonraker_json(
            connection,
            "/printer/gcode/script",
            {"script": "MMU_SPOOLMAN REFRESH=1"},
        )
        if command_status != 200:
            finish(ok=False, code="command_failed", applied=False,
                   observationUploaded=False)
            return
        refreshed = None
        remaining = changes
        for delay in (0.5, 1.0, 2.0, 3.0):
            time.sleep(delay)
            try:
                candidate = read_happy_hare_snapshot(connection)
            except (RuntimeError, ValueError):
                continue
            refreshed = candidate
            remaining = (
                _happy_hare_assignment_changes(
                    candidate["actual_spool_ids"], desired
                )
                if candidate.get("spool_ids_known")
                else changes
            )
            if not remaining:
                break
        if refreshed is None:
            finish(ok=False, code="verification_failed", applied=False,
                   observationUploaded=False)
            return
        status, _result = upload_happy_hare_snapshot(
            token, physical_printer_id, refreshed
        )
        physically_applied = not remaining
        if status != 200:
            finish(ok=False, code="snapshot_failed", applied=physically_applied,
                   observationUploaded=False)
            return
        finish(
            ok=physically_applied,
            code=None if physically_applied else "not_applied",
            applied=physically_applied,
            observationUploaded=True,
        )

    def _klipper_profile_connections(self, context, local, profiles=None):
        """Moonraker found behind an Orca profile of another connection type (worker thread).

        ``profiles`` comes from a user-started list: each address not already
        known is asked once whether it is Moonraker. Without it, the answer of
        the last list (ten minutes) serves the probe and activation that follow.
        Accepted connections continue as manual ones: activation keeps them in
        the local connection store, like an address typed in by hand.
        """
        cached = getattr(self, "_klipper_profiles", {})
        if cached.get("account_scope") != context["account_scope"] or cached.get("expires", 0) <= time.monotonic():
            cached = {"items": {}}

        def base(item):
            try:
                return _moonraker_base_url(item.get("print_host"))
            except ValueError:
                return None

        known = {base(item) for item in local}
        if profiles is None:
            return [dict(item) for item in cached["items"].values() if base(item) not in known]
        previous = {base(item): item["connection_ref"] for item in cached["items"].values()}
        items = {}
        answers = []
        for profile in profiles:
            endpoint = base(profile)
            if not endpoint or endpoint in known:
                continue
            if len(answers) >= KLIPPER_PROFILE_PROBE_LIMIT:
                break
            known.add(endpoint)
            connection = {
                "print_host": profile["print_host"], "api_key": profile.get("api_key") or "",
                "label": profile.get("label") or "Moonraker", "source": "profile",
                "klipper_profile": True,
            }
            answer = _moonraker_answer(connection)
            answers.append(answer)
            if answer not in {"moonraker", "moonraker_auth"}:
                continue
            connection["connection_ref"] = previous.get(endpoint) or "local-" + uuid.uuid4().hex
            items[connection["connection_ref"]] = connection
        self._klipper_profiles = {
            "account_scope": context["account_scope"],
            "expires": time.monotonic() + 600, "items": items,
        }
        if answers:
            fh_log("printer setup Klipper profiles: asked=%d found=%d answers=%s" % (
                len(answers), len(items), ",".join(sorted(set(answers)))))
        return [dict(item) for item in items.values()]

    def _do_printer_setup(self, msg, token, local_connections, observations=()):
        request_id = msg["requestId"]

        def finish(**result):
            self._deliver("printer-setup-result", requestId=request_id, result=result)

        try:
            context = printer_setup_context(token)
            local = list({item["connection_ref"]: item for item in
                          list(local_connections) + local_setup_connections(context)}.values())
            operation = msg.get("operation")
            local.extend(self._klipper_profile_connections(
                context, local, msg.get("klipper_profiles") if operation == "list" else None,
            ))
            discovery = None
            if operation == "list":
                discovery = (self._setup_discovery(context, observations, refresh=True)
                             if msg.get("discovery") is True else {"items": [], "complete": True})
            else:
                cached = getattr(self, "_printer_discovery", {})
                if cached.get("account_scope") == context["account_scope"] and cached.get("expires", 0) > time.monotonic():
                    discovery = cached
            if discovery:
                endpoints = {_connection_endpoint_token(context["discovery_key"], item.get("print_host"), "moonraker")
                             for item in local}
                for item in discovery["items"]:
                    if item["provider"] == "moonraker" and _connection_endpoint_token(
                        context["discovery_key"], item.get("print_host"), "moonraker",
                    ) not in endpoints:
                        local.append(item)
            if operation == "list":
                names = msg.get("labels") or {}
                bound = {item["connection_ref"]: item for item in context["bindings"]
                         if item.get("status") == "bound"}
                detached = {item["connection_ref"] for item in context["bindings"]
                            if item.get("status") == "detached"}
                candidates = [{
                    "connectionRef": item["connection_ref"],
                    "label": str(item.get("label") or names.get(item["connection_ref"]) or "Moonraker")[:200],
                    "physicalPrinterId": (bound.get(item["connection_ref"]) or {}).get("physical_printer_id"),
                    "provider": "moonraker", "source": item.get("source") or ("saved" if item.get("account_scope") else "profile"),
                } for item in local if item["connection_ref"] not in detached]
                candidates.extend({"connectionRef": item["connection_ref"], "label": item["label"],
                    "physicalPrinterId": item.get("physical_printer_id"), "provider": item["provider"],
                    "source": item["source"], "printerModel": item.get("printer_model", ""),
                } for item in discovery["items"] if item["provider"] != "moonraker" and item["connection_ref"] not in detached)
                # Like Creality, which card a Prusa printer is linked to is
                # known only after asking the printer for its serial number.
                candidates.extend({
                    "connectionRef": item["connection_ref"], "label": item["label"] or "Prusa",
                    "physicalPrinterId": None, "provider": "prusalink", "source": "profile",
                } for item in prusalink_printers(msg.get("prusalink") or [], plugin_source_instance_id()))
                flashforge = _flashforge_offered(msg.get("flashforge"))
                if flashforge:
                    linked = {item["serial"]: item["physical_printer_id"]
                              for item in _load_flashforge_bindings()}
                    candidates.extend({
                        "connectionRef": item["connection_ref"], "label": item["label"] or "Flashforge",
                        "physicalPrinterId": linked.get(item["serial"]),
                        "provider": "flashforge", "source": "profile",
                    } for item in flashforge_printers(flashforge, plugin_source_instance_id()))
                candidates.extend(creality_setup_candidates(msg.get("creality")))
                candidates.extend(profile_lan_setup_candidates(msg.get("profile_lan")))
                candidates.extend(anycubic_setup_candidates(msg.get("anycubic") or []))
                fh_log("printer setup list: candidates=%d moonraker=%d discovery_complete=%s" % (
                    len(candidates), sum(item["provider"] == "moonraker" for item in candidates),
                    discovery["complete"]))
                finish(ok=True, candidates=candidates[:256], discoveryComplete=discovery["complete"])
                return
            pending = {
                key: value for key, value in getattr(self, "_printer_setup_pending", {}).items()
                if value["expires"] > time.monotonic()
            }
            self._printer_setup_pending = pending
            if operation == "probe":
                if msg.get("type") == "printer-setup-local":
                    host = _moonraker_base_url(msg.get("host"))
                    api_key = msg.get("apiKey", "")
                    if not isinstance(api_key, str) or len(api_key) > 1024 or "\n" in api_key or "\r" in api_key:
                        raise ValueError("invalid")
                    # A repeat of the same locally-entered endpoint reuses its saved ref.
                    found = [item for item in local_setup_connections(context)
                             if _moonraker_base_url(item["print_host"]) == host]
                    requested_ref = msg.get("connectionRef")
                    if requested_ref:
                        found = [item for item in local if item["connection_ref"] == requested_ref
                                 and _moonraker_base_url(item["print_host"]) == host]
                        if len(found) != 1:
                            raise ValueError("connection_not_found")
                    connection = {
                        "connection_ref": found[0]["connection_ref"] if found else "local-" + uuid.uuid4().hex,
                        "print_host": host, "api_key": api_key, "label": "Moonraker",
                    }
                    origin = "local_manual"
                else:
                    typed = msg.get("host") if not msg.get("connectionRef") else None
                    if typed:
                        connection = _typed_moonraker_connection(typed, local)
                        if connection is None:
                            self._deliver_native_setup("printer-setup-auth-required", requestId=request_id,
                                connectionRef="", host=_moonraker_base_url(typed), copy=msg.get("copy") or {})
                            return
                    else:
                        matches = [item for item in local if item["connection_ref"] == msg.get("connectionRef")]
                        if len(matches) != 1:
                            raise ValueError("connection_not_found")
                        connection = matches[0]
                    origin = ("local_manual" if connection.get("account_scope") or connection.get("klipper_profile")
                              or connection.get("typed") else "orca_profile")
                try:
                    evidence, snapshot = probe_printer_setup(context, connection, origin)
                except ValueError as exc:
                    if str(exc) == "printer_auth" and msg.get("type") != "printer-setup-local":
                        if discovery:
                            discovery["expires"] = time.monotonic() + 600
                        # A printer known only by its typed address has no
                        # reference the window could send back.
                        self._deliver_native_setup("printer-setup-auth-required", requestId=request_id,
                            connectionRef="" if connection.get("typed") else connection["connection_ref"],
                            host=connection["print_host"], copy=msg.get("copy") or {})
                        return
                    raise
                if len(pending) >= 16:
                    pending.pop(next(iter(pending)))
                probe_id = uuid.uuid4().hex
                pending[probe_id] = {
                    "account_scope": context["account_scope"], "connection": connection,
                    "evidence": evidence, "expires": time.monotonic() + 600,
                }
                finish(ok=True, probeId=probe_id, connection=evidence,
                       provider="happy_hare" if snapshot and "gate_count" in snapshot else "manual",
                       gateCount=snapshot["gate_count"] if snapshot and "gate_count" in snapshot else None,
                       printerHostname=snapshot.get("printer_hostname") if snapshot else None,
                       spoolmanSupport=snapshot.get("spoolman_support") if snapshot else None,
                       inventoryLinked=setup_inventory_linked(context, connection["connection_ref"], snapshot))
                return
            if operation != "activate":
                raise ValueError("invalid")
            saved = pending.get(msg.get("probeId"))
            if not saved or saved["account_scope"] != context["account_scope"]:
                raise ValueError("expired")
            printer_id = msg.get("physicalPrinterId")
            if isinstance(printer_id, bool) or not isinstance(printer_id, int) or printer_id < 1:
                raise ValueError("invalid")
            evidence = saved["evidence"]
            if not any(item.get("connection_ref") == evidence["connection_ref"]
                       and item.get("physical_printer_id") == printer_id and item.get("status") == "bound"
                       for item in context["bindings"]):
                raise ValueError("connection_not_found")
            connection = saved["connection"]
            if evidence["origin"] == "orca_profile":
                matches = [item for item in local_connections if item["connection_ref"] == evidence["connection_ref"]]
                if len(matches) != 1:
                    raise ValueError("connection_not_found")
                connection = matches[0]
            current, snapshot = probe_printer_setup(context, connection, evidence["origin"])
            if current != evidence:
                raise ValueError("identity_changed")
            if evidence["origin"] == "local_manual":
                save_local_setup_connection(context, connection, printer_id, evidence)
            if snapshot is not None:
                status, _result = upload_printer_material_snapshot(token, printer_id, snapshot)
                if status != 200:
                    raise ValueError("snapshot_failed")
            # Keep a bounded retry token until expiry: response loss is not a new setup.
            finish(ok=True, physicalPrinterId=printer_id, observed=snapshot is not None,
                   inventoryLinked=setup_inventory_linked(context, evidence["connection_ref"], snapshot))
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            # Exceptions can carry addresses, headers or response bodies. Never relay them.
            code = str(exc)
            if code not in {
                "auth", "setup_context", "printer_auth", "unreachable", "expired",
                HOST_PERMISSION_PENDING,
                "connection_not_found", "identity_changed", "identity_unavailable", "snapshot_failed",
            }:
                code = "setup_failed"
            fh_log("printer setup failed: type=%s operation=%s code=%s error=%s" % (
                msg.get("type"), msg.get("operation"), code, type(exc).__name__))
            finish(ok=False, code=code)

    def on_message(self, msg):
        prime_background_runtime()
        refresh_prusalink_connections()
        refresh_flashforge_connections()
        refresh_creality_connections()
        refresh_anycubic_connections()
        refresh_profile_lan_connections()
        denied_before = worker_denial_count()
        try:
            self._handle_message(msg)
        finally:
            if worker_denial_count() > denied_before:
                self._report_background_denied()
            else:
                resume_deferred_background_threads()

    def _report_background_denied(self, operation_id="", scope="all"):
        """Tell the open page that the host refused the plugin's background thread."""
        count = worker_denial_count()
        if getattr(self, "_denial_reported", 0) == count:
            return
        self._denial_reported = count
        text = ui_text("backgroundDenied")
        if operation_id:
            self._deliver_sync_result(
                text, operation_id=operation_id, scope=scope, status="warning"
            )
        else:
            self._deliver_notice(text, "warning")

    def _handle_message(self, msg):
        original_type = type(msg).__name__
        if isinstance(msg, str):
            try:
                msg = json.loads(msg)
            except (TypeError, ValueError):
                fh_log("Plugin host message rejected: invalid JSON (%s)" % original_type)
                return
        if not isinstance(msg, dict):
            fh_log("Plugin host message rejected: non-object (%s)" % original_type)
            return
        received = (
            str(msg.get("type") or "")[:80],
            str(msg.get("source") or "")[:80],
            bool(msg.get("bridgeSession")),
            bool(msg.get("localDialogSession")),
        )
        line = (
            "Plugin host message received: type=%s source=%s has_bridge=%s has_local=%s"
            % received
        )
        if received[0] in _ROUTINE_HOST_MESSAGES:
            # The page asks these on every load and focus; the first of each
            # kind per start is enough to show the bridge works.
            fh_log_change(("host-message",) + received, True, line)
        else:
            fh_log(line)
        if msg.get("source") != "filamenthub-plugin":
            fh_log("Plugin host message ignored: source mismatch")
            return
        msg_type = msg.get("type")
        direct_session = str(getattr(self, "_direct_bridge_session", ""))
        direct_message = bool(direct_session) and secrets.compare_digest(
            str(msg.get("bridgeSession") or ""),
            direct_session,
        )
        local_message = secrets.compare_digest(
            str(msg.get("localDialogSession") or ""),
            str(getattr(self, "_local_dialog_session", "")),
        ) and bool(getattr(self, "_local_dialog_session", ""))
        if not direct_message and not local_message:
            fh_log("Plugin host message ignored: bridge binding mismatch")
            return
        local_only = {
            "printer-setup-local",
            "prepare-bambu-local",
            "configure-bambu-local",
            "remove-bambu-local",
            "local-dialog-close",
        }
        if local_message and msg_type not in local_only:
            return
        if direct_message and msg_type in local_only:
            # A remote page may request a local dialog, but can never submit the
            # credentials collected by that separately bound host window.
            return
        if direct_message and msg_type in {"configure-bambu", "printer-setup-manual"}:
            self._open_local_dialog(msg)
            return
        if direct_message and msg_type == "bambu-pairing-code":
            # The page's answer to bambu-pairing-code-needed; a worker waits for it.
            self._accept_fresh_pairing_code(msg)
            return
        if local_message and msg_type in {"prepare-bambu-local", "configure-bambu-local"}:
            fh_log("Bambu setup message received: %s" % msg_type)
        if local_message and msg_type == "local-dialog-close":
            self._close_local_dialog(str(msg.get("outcome") or "cancelled"))
            return
        if msg_type == "recover-moonraker-usage-link":
            request_id = msg.get("requestId")
            ids = _positive_ids(msg)
            provider = msg.get("provider")
            code = _normalize_bridge_recovery_code(msg.get("recoveryCode"))
            if not (
                isinstance(request_id, str) and 0 < len(request_id) <= 100
                and ids and isinstance(provider, str) and provider in MOONRAKER_USAGE_PROVIDERS and code
            ):
                return
            token = (load_saved_auth() or {}).get("accessToken") or ""
            if not token:
                self._deliver("moonraker-usage-recovery-result", requestId=request_id,
                              result={"ok": False, "code": "auth"})
                return
            connections = observe_local_moonraker_connections(observe_printer_presets())

            def recover():
                try:
                    manual = verified_local_setup_connections(token)
                    result = recover_moonraker_usage_link(
                        code, provider, ids[0], ids[1], token, connections + manual,
                    )
                except PluginLifecycleStopped:
                    raise
                except (OSError, ValueError):
                    result = {"ok": False, "code": "connection_not_found"}
                self._deliver("moonraker-usage-recovery-result", requestId=request_id, result=result)

            if BACKGROUND_WORKER.submit(recover) is False:
                self._deliver("moonraker-usage-recovery-result", requestId=request_id,
                              result={"ok": False, "code": "unavailable"})
            return
        if msg_type == "host-ready":
            # The session sync waits for the capability the signed-in page mints
            # right after this: a saved one is usually already expired.
            self._deliver("transport", push=True)
        elif msg_type == "request-slice-reports":
            _deliver_pending_slice_reports(self)
        elif msg_type == "slice-report-result":
            request_id = msg.get("requestId")
            source_keys = msg.get("sourceKeys")
            if not (
                isinstance(request_id, str)
                and request_id.startswith("slice-report-")
                and len(request_id) <= 100
                and isinstance(source_keys, list)
                and len(source_keys) <= 25
            ):
                return
            if msg.get("ok") is True:
                removed = _acknowledge_slice_reports(source_keys)
                fh_log("slice reports delivered through page: %d" % removed)
                if removed:
                    _deliver_pending_slice_reports(self)
            else:
                fh_log("slice report page delivery failed; queued reports kept")
        elif msg_type == "import-preset":
            self._import_preset_signed_out(msg)
        elif msg_type == "plugin-capabilities-request":
            self._deliver(
                "plugin-capabilities",
                pluginVersion=PLUGIN_VERSION,
                capabilities=list(PLUGIN_CAPABILITIES),
                developerMode=plugin_setting("developer_mode"),
                appearance=plugin_setting("appearance"),
            )
        elif msg_type in {"printer-setup", "printer-setup-local"}:
            request_id = msg.get("requestId")
            if not isinstance(request_id, str) or not 0 < len(request_id) <= 100:
                return
            observations = observe_printer_presets()
            local = observe_local_moonraker_connections(observations)
            msg = dict(msg)
            msg["labels"] = {item.get("connection_ref"): item.get("preset_name") for item in observations}
            msg["prusalink"] = (
                _profile_connections(_snapshot_local_prusalink_connections())
                if msg.get("operation") == "list" else []
            )
            msg["flashforge"] = (
                _profile_connections(_snapshot_local_flashforge_connections())
                if msg.get("operation") == "list" else []
            )
            msg["creality"] = (
                _profile_connections(_snapshot_local_creality_connections())
                if msg.get("operation") == "list" else []
            )
            msg["anycubic"] = (
                _profile_connections(_snapshot_local_anycubic_connections())
                if msg.get("operation") == "list" else []
            )
            msg["klipper_profiles"] = (
                _snapshot_klipper_profile_hosts()
                if msg.get("operation") == "list" and msg_type == "printer-setup" else []
            )
            msg["profile_lan"] = {
                provider: _profile_connections(items)
                for provider, items in _snapshot_profile_lan_connections().items()
            } if msg.get("operation") == "list" else {}
            token = (load_saved_auth() or {}).get("accessToken") or ""
            BACKGROUND_WORKER.submit(self._do_printer_setup, msg, token, local, observations)
        elif msg_type in PRUSALINK_MESSAGES and direct_message:
            handle_prusalink_message(self, msg)
        elif msg_type in FLASHFORGE_MESSAGES and direct_message:
            handle_flashforge_message(self, msg)
        elif msg_type in CREALITY_MESSAGES and direct_message:
            handle_creality_message(self, msg)
        elif msg_type in PROFILE_LAN_MESSAGES and direct_message:
            handle_profile_lan_message(self, msg)
        elif msg_type in ANYCUBIC_MESSAGES and direct_message:
            handle_anycubic_message(self, msg)
        elif msg_type == "read-diagnostics" and plugin_setting("developer_mode"):
            BACKGROUND_WORKER.submit(
                lambda: self._deliver("diagnostics", text=diagnostic_report_text())
            )
        elif msg_type == "printer-recovery-state":
            request_id = msg.get("requestId")
            owner_user_id = msg.get("ownerUserId")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and not isinstance(owner_user_id, bool)
                and isinstance(owner_user_id, int)
                and owner_user_id > 0
            ):
                return
            refresh_user_preset_folder()
            original_observations = observe_recovery_originals()
            BACKGROUND_WORKER.submit(
                self._do_printer_recovery_state,
                request_id,
                owner_user_id,
                original_observations,
            )
        elif msg_type == "apply-printer-recovery":
            request_id = msg.get("requestId")
            bundle = msg.get("bundle")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and isinstance(bundle, dict)
            ):
                return
            refresh_user_preset_folder()
            BACKGROUND_WORKER.submit(
                self._do_apply_printer_recovery,
                request_id,
                bundle,
            )
        elif msg_type == "remove-printer-recovery":
            request_id = msg.get("requestId")
            artifact_keys = msg.get("artifactKeys")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and isinstance(artifact_keys, list)
                and 0 < len(artifact_keys) <= MAX_TRACKED_RECOVERY_ARTIFACTS
                and all(
                    isinstance(value, str) and 0 < len(value) <= 64
                    for value in artifact_keys
                )
            ):
                return
            refresh_user_preset_folder()
            BACKGROUND_WORKER.submit(
                self._do_remove_printer_recovery,
                request_id,
                list(dict.fromkeys(artifact_keys)),
            )
        elif msg_type == "install-printer-bundle":
            request_id = msg.get("requestId")
            physical_printer_id = msg.get("physicalPrinterId")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and not isinstance(physical_printer_id, bool)
                and isinstance(physical_printer_id, int)
                and physical_printer_id > 0
            ):
                return
            token = msg.get("token") or ""
            if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH:
                return
            if not token:
                token = (load_saved_auth() or {}).get("accessToken") or ""
            refresh_user_preset_folder()
            BACKGROUND_WORKER.submit(
                self._do_install_printer_bundle,
                request_id,
                physical_printer_id,
                token,
            )
        elif msg_type == "remove-printer-bundle":
            request_id = msg.get("requestId")
            physical_printer_id = msg.get("physicalPrinterId")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and not isinstance(physical_printer_id, bool)
                and isinstance(physical_printer_id, int)
                and physical_printer_id > 0
            ):
                return
            refresh_user_preset_folder()
            BACKGROUND_WORKER.submit(
                self._do_remove_printer_bundle,
                request_id,
                physical_printer_id,
            )
        elif msg_type == "printer-bundle-status":
            request_id = msg.get("requestId")
            physical_printer_ids = msg.get("physicalPrinterIds")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and isinstance(physical_printer_ids, list)
                and len(physical_printer_ids) <= MAX_TRACKED_PRINTER_BUNDLES
                and all(
                    not isinstance(value, bool)
                    and isinstance(value, int)
                    and value > 0
                    for value in physical_printer_ids
                )
            ):
                return
            token = msg.get("token") or ""
            if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH:
                return
            if not token:
                token = (load_saved_auth() or {}).get("accessToken") or ""
            refresh_user_preset_folder()
            BACKGROUND_WORKER.submit(
                self._do_printer_bundle_status,
                request_id,
                list(dict.fromkeys(physical_printer_ids)),
                token,
            )
        elif msg_type == "prepare-bambu-local":
            physical_printer_id = msg.get("physicalPrinterId")
            material_system_id = msg.get("materialSystemId")
            pairing_code = msg.get("pairingCode")
            if not isinstance(pairing_code, str):
                pairing_code = ""
            if not (
                type(physical_printer_id) is int
                and physical_printer_id > 0
                and type(material_system_id) is int
                and material_system_id > 0
            ):
                return
            observations = observe_printer_presets()
            token = (load_saved_auth() or {}).get("accessToken") or ""
            submitted = BACKGROUND_WORKER.submit(
                self._do_prepare_bambu,
                {
                    "physicalPrinterId": physical_printer_id,
                    "materialSystemId": material_system_id,
                    "pairingCode": pairing_code,
                    "connectionRef": str(msg.get("connectionRef") or "")[:120],
                    "requestId": str(msg.get("requestId") or "")[:120],
                    "refresh": msg.get("refresh") is True,
                },
                observations,
                token,
            )
            if submitted is False:
                fh_log("Bambu setup search worker unavailable")
                self._deliver_native_setup(
                    "bambu-setup-candidates",
                    requestId=str(msg.get("requestId") or "")[:120],
                    physicalPrinterId=physical_printer_id,
                    materialSystemId=material_system_id,
                    pairingCode=pairing_code,
                    candidates=[],
                    discoveryComplete=False,
                    discoveryAttempted=msg.get("refresh") is True,
                    hasSavedConnection=False,
                    needsRepair=False,
                    materialWriteEnabled=None,
                    materialWriteSerial=None,
                )
        elif msg_type == "configure-bambu-local":
            physical_printer_id = msg.get("physicalPrinterId")
            material_system_id = msg.get("materialSystemId")
            host = msg.get("host")
            access_code = msg.get("accessCode")
            serial = msg.get("serial") or ""
            material_write_enabled = msg.get("materialWriteEnabled")
            pairing_code = msg.get("pairingCode")
            if not isinstance(pairing_code, str):
                pairing_code = ""
            if not (
                isinstance(physical_printer_id, int)
                and isinstance(material_system_id, int)
                and isinstance(host, str)
                and isinstance(access_code, str)
                and isinstance(serial, str)
            ):
                return
            request_id = str(msg.get("requestId") or "")[:120]
            if material_write_enabled is not None and type(material_write_enabled) is not bool:
                self._deliver_native_setup(
                    "bambu-setup-result", requestId=request_id,
                    physicalPrinterId=physical_printer_id, materialSystemId=material_system_id,
                    ok=False, code="bambuInvalid",
                )
                return
            if not _valid_bridge_setup_code(pairing_code):
                self._deliver_native_setup(
                    "bambu-setup-result", requestId=request_id,
                    physicalPrinterId=physical_printer_id, materialSystemId=material_system_id,
                    ok=False, code="bambuPairingFailed",
                )
                return
            submitted = BACKGROUND_WORKER.submit(
                self._do_configure_bambu,
                physical_printer_id,
                material_system_id,
                host,
                access_code,
                serial,
                pairing_code,
                request_id,
                (load_saved_auth() or {}).get("accessToken") or "",
                material_write_enabled,
            )
            if submitted is False:
                fh_log("Bambu setup worker unavailable")
                self._deliver_native_setup(
                    "bambu-setup-result",
                    requestId=request_id,
                    physicalPrinterId=physical_printer_id,
                    materialSystemId=material_system_id,
                    ok=False,
                    code="bambuSetupUnavailable",
                )
        elif msg_type == "remove-bambu-local":
            physical_printer_id = msg.get("physicalPrinterId")
            if not isinstance(physical_printer_id, int) or physical_printer_id <= 0:
                return
            BACKGROUND_WORKER.submit(self._do_remove_bambu, physical_printer_id)
        elif msg_type in {
            "bambu-material-assign",
            "bambu-material-refresh",
            "happy-hare-material-assign",
            "happy-hare-material-refresh",
        }:
            request_id = msg.get("requestId")
            physical_printer_id = msg.get("physicalPrinterId")
            material_system_id = msg.get("materialSystemId")
            operation = "assign" if msg_type.endswith("-assign") else "refresh"
            provider = "bambu" if msg_type.startswith("bambu-") else "happy-hare"
            # bridgeSession is the tab binding every direct page command carries;
            # it was already verified above.
            allowed_keys = {
                "source", "type", "requestId", "physicalPrinterId",
                "materialSystemId", "bridgeSession",
            }
            if operation == "assign":
                allowed_keys.add("commit")
            if not (
                set(msg).issubset(allowed_keys)
                and isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and type(physical_printer_id) is int
                and physical_printer_id > 0
                and type(material_system_id) is int
                and material_system_id > 0
                and (
                    operation == "refresh"
                    or _valid_immediate_material_commit(msg.get("commit"))
                )
            ):
                return
            commit_fingerprint = (
                json.dumps(msg.get("commit"), sort_keys=True, separators=(",", ":"))
                if operation == "assign" else ""
            )
            fingerprint = (
                operation,
                physical_printer_id,
                material_system_id,
                commit_fingerprint,
            )
            if not self._begin_immediate_material_request(
                provider, request_id, fingerprint
            ):
                return
            token = (load_saved_auth() or {}).get("accessToken") or ""
            deadline = time.monotonic() + 20.0
            if provider == "bambu":
                host_profiles = scan_managed_host_filaments() if operation == "assign" else {}
                BACKGROUND_WORKER.submit(
                    self._do_bambu_material_immediate,
                    request_id,
                    operation,
                    physical_printer_id,
                    material_system_id,
                    token,
                    host_profiles,
                    msg.get("commit"),
                    deadline,
                )
            else:
                observations = observe_printer_presets()
                local_connections = observe_local_moonraker_connections(observations)
                BACKGROUND_WORKER.submit(
                    self._do_happy_hare_material_immediate,
                    request_id,
                    operation,
                    physical_printer_id,
                    material_system_id,
                    token,
                    local_connections,
                    msg.get("commit"),
                    deadline,
                )
        elif msg_type in {"bambu-material-preview", "bambu-material-apply"}:
            request_id = msg.get("requestId")
            physical_printer_id = msg.get("physicalPrinterId")
            material_system_id = msg.get("materialSystemId")
            expected_desired = msg.get("expectedDesiredAssignments")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and type(physical_printer_id) is int
                and physical_printer_id > 0
                and type(material_system_id) is int
                and material_system_id > 0
            ):
                return
            if msg_type == "bambu-material-apply":
                if not isinstance(expected_desired, list) or len(expected_desired) > 256:
                    return
                for item in expected_desired:
                    if not (
                        isinstance(item, dict)
                        and type(item.get("slot")) is int
                        and 0 <= item["slot"] <= 1023
                        and (
                            item.get("preset_id") is None
                            or type(item.get("preset_id")) is int
                            and item["preset_id"] > 0
                        )
                        and (
                            item.get("spool_id") is None
                            or type(item.get("spool_id")) is int
                            and item["spool_id"] > 0
                        )
                        and (
                            item.get("source_ts") is None
                            or isinstance(item.get("source_ts"), str)
                            and len(item["source_ts"]) <= 64
                        )
                    ):
                        return
            token = (load_saved_auth() or {}).get("accessToken") or ""
            host_profiles = scan_managed_host_filaments()
            BACKGROUND_WORKER.submit(
                self._do_bambu_material_action,
                request_id,
                "apply" if msg_type == "bambu-material-apply" else "preview",
                physical_printer_id,
                material_system_id,
                token,
                host_profiles,
                expected_desired,
            )
        elif msg_type == "check-slices":
            # The list on the site outlives the files behind it; answer which of
            # those slices can still be turned into a calculation.
            keys = msg.get("keys")
            if not isinstance(keys, list):
                return
            wanted = [k for k in keys if isinstance(k, str) and k][:50]
            hook = self._slice_hook_state()  # host read on the UI thread
            BACKGROUND_WORKER.submit(self._do_check_slices, wanted, hook)
        elif msg_type == "parse-slice":
            # The page cannot open a file on disk, so it asks by key and this
            # side sends the G-code straight to FilamentHub's own parser.
            key = msg.get("sourceKey")
            if not isinstance(key, str) or not key:
                return
            shown = msg.get("fileName")
            shown = os.path.basename(shown)[:300] if isinstance(shown, str) else ""
            token = (load_saved_auth() or {}).get("accessToken") or ""
            BACKGROUND_WORKER.submit(self._do_parse_slice, key, token, shown)
        elif msg_type == "sync":
            scope = msg.get("scope") or "all"
            operation_id = msg.get("operationId") or ""
            if not (
                scope in SYNC_SCOPES
                and isinstance(operation_id, str)
                and len(operation_id) <= 100
            ):
                return
            self._start_sync(
                scope=scope,
                announce=True,
                operation_id=operation_id,
                trigger="manual",
            )
            refresh_prusalink_bindings_after_sync()
            refresh_flashforge_bindings_after_sync()
            refresh_creality_bindings_after_sync()
            refresh_profile_lan_bindings_after_sync()
            refresh_anycubic_bindings_after_sync()
        elif msg_type in {
            "happy-hare-preview",
            "happy-hare-apply",
            "happy-hare-adopt",
        }:
            request_id = msg.get("requestId")
            physical_printer_id = msg.get("physicalPrinterId")
            material_system_id = msg.get("materialSystemId")
            expected_desired = msg.get("expectedDesiredAssignments")
            if not (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 100
                and type(physical_printer_id) is int
                and physical_printer_id > 0
                and type(material_system_id) is int
                and material_system_id > 0
            ):
                return
            if msg_type != "happy-hare-preview":
                if not isinstance(expected_desired, list) or len(expected_desired) > 256:
                    return
                for item in expected_desired:
                    if not (
                        isinstance(item, dict)
                        and type(item.get("gate")) is int
                        and item["gate"] >= 0
                        and (
                            item.get("spool_id") is None
                            or type(item.get("spool_id")) is int
                            and item["spool_id"] > 0
                        )
                    ):
                        return
            token = (load_saved_auth() or {}).get("accessToken") or ""
            observations = observe_printer_presets()
            local_connections = observe_local_moonraker_connections(observations)
            BACKGROUND_WORKER.submit(
                self._do_happy_hare_action,
                request_id,
                (
                    "apply" if msg_type == "happy-hare-apply"
                    else "adopt" if msg_type == "happy-hare-adopt"
                    else "preview"
                ),
                physical_printer_id,
                material_system_id,
                token,
                local_connections,
                expected_desired,
            )
        elif msg_type == "auth-token":
            # Login starts one visible session reconciliation. Token refreshes
            # update the credential but do not enqueue the same work again.
            access = msg.get("accessToken") or ""
            if isinstance(access, str) and 0 < len(access) <= MAX_TOKEN_LENGTH:
                save_auth(access)
                self._announce_workstation_key()
                wake_bambu_bridge_runtime(person_acted=False)
                if plugin_setting("auto_sync") and not getattr(
                    self, "_session_sync_started", False
                ):
                    self._session_sync_started = self._auto_sync(
                        announce=True,
                        scope="all",
                        trigger="session-auth",
                    )
        elif msg_type == "profile-changed" and plugin_setting("auto_sync"):
            # This event belongs to the filament library. Printer and process
            # profiles have their own explicit entry points.
            self._auto_sync(
                announce=True,
                scope="filament",
                trigger="profile-change",
            )
        elif msg_type == "open-oauth":
            self._start_external_oauth(
                msg.get("provider"),
                msg.get("path"),
                msg.get("requestId"),
            )
        elif msg_type == "open-external":
            self._open_site_path(msg.get("path"))
        elif msg_type == "open-external-url" and direct_message:
            url = msg.get("url")
            if not _valid_external_browser_url(url) or not open_in_system_browser(url):
                self._deliver("external-url-open-failed")
        elif msg_type == "workstation-key":
            key_id = msg.get("keyId")
            if not save_workstation_key(msg.get("key"), key_id):
                fh_log("workstation key from the page was malformed")
        elif msg_type == "auth-logout":
            clear_auth()
            clear_workstation_key()
            self._session_sync_started = False
        elif msg_type == "recover":
            token = (load_saved_auth() or {}).get("accessToken") or ""
            BACKGROUND_WORKER.submit(self._do_recover_scan, token)
        elif msg_type == "recover-import":
            token = (load_saved_auth() or {}).get("accessToken") or ""
            BACKGROUND_WORKER.submit(self._do_recover_import, token, msg.get("names"))

    def _do_recover_scan(self, token):
        # Disk-only scan across every account + version backup; hand the list to
        # the embed to show its checkbox picker. Marks already-imported.
        candidates = scan_recovery_presets()
        imported = load_imported_draft_ids()
        self._deliver_recovery(
            [
                {
                    "key": c["key"],
                    "kind": c["kind"],
                    "name": c["name"],
                    "account": c["account"],
                    "source": c["source"],
                    "imported": (
                        _draft_id(c["key"]) in imported
                        or (
                            c["kind"] == "filament"
                            and _draft_id(c["name"]) in imported
                        )
                    ),
                }
                for c in candidates
            ]
        )

    def _do_recover_import(self, token, keys):
        # Push only the checked presets. Filaments remain drafts; machine/process
        # files reuse the normal delta contract. A connection-only machine is
        # recovered as physical-printer evidence rather than a duplicate profile.
        if not token:
            self._deliver_notice(ui_text("sessionExpired"), "warning")
            return
        if not isinstance(keys, list) or not keys:
            self._deliver_notice(ui_text("recoveryNone"), "warning")
            return
        wanted = {str(key) for key in keys}
        candidates = disambiguate_recovery_candidates(
            [c for c in scan_recovery_presets() if c["key"] in wanted]
        )
        imported = load_imported_draft_ids()
        recovered_keys = set()
        # A machine file identical to its parent and without a connection has
        # nothing to send, so it counts neither as recovered nor as failed.
        attempted_keys = set()

        filament_candidates = [c for c in candidates if c["kind"] == "filament"]
        attempted_keys.update(candidate["key"] for candidate in filament_candidates)
        sent_filaments = set(
            push_filament_drafts(
                token, filament_candidates, authoritative=False, recover_missing=True
            )
        )
        for candidate in filament_candidates:
            if candidate.get("_draft_sync_id") in sent_filaments:
                recovered_keys.add(candidate["key"])

        observations = []
        observation_keys = {}
        for kind in ("machine", "process"):
            kind_candidates = [c for c in candidates if c["kind"] == kind]
            sync_items = []
            keys_by_name = {}
            for candidate in kind_candidates:
                item = recovery_profile_sync_item(candidate)
                if item is None:
                    if kind == "machine":
                        observation = recovery_connection_observation(candidate)
                        if observation is not None:
                            observations.append(observation)
                            observation_keys.setdefault(candidate["name"], []).append(
                                candidate["key"]
                            )
                            attempted_keys.add(candidate["key"])
                    continue
                sync_items.append(item)
                keys_by_name.setdefault(candidate["name"], []).append(candidate["key"])
                attempted_keys.add(candidate["key"])
            if sync_items:
                sent, failed = push_user_profiles(
                    kind, token, sync_items, {}, authoritative=False
                )
                if failed == 0 and sent == len(sync_items):
                    for item in sync_items:
                        recovered_keys.update(keys_by_name.get(item["name"], []))

        if observations:
            sync_preferences = _sync_preferences(token)
            status, _result = send_printer_observations(
                token,
                _observations_for_sync(
                    observations,
                    share_endpoints=sync_preferences["sync_printer_endpoints"],
                    discovery_key=sync_preferences.get("printer_discovery_key", ""),
                ),
                plugin_source_instance_id(),
                snapshot_complete=False,
            )
            if status == 200:
                for observation in observations:
                    recovered_keys.update(
                        observation_keys.get(observation["preset_name"], [])
                    )

        for key in recovered_keys:
            imported[_draft_id(key)] = 1
        for candidate in filament_candidates:
            stable_id = candidate.get("_draft_sync_id")
            if stable_id in sent_filaments:
                imported[stable_id] = 1
        if recovered_keys:
            save_imported_draft_ids(imported)
        if sent_filaments:
            self._deliver_sync_result(
                ui_text("recoveryDone", count=len(sent_filaments)),
                scope="filament",
                notify=False,
            )
        recovered = len(recovered_keys)
        attempted = len(attempted_keys)
        if attempted and not recovered:
            self._deliver_notice(ui_text("recoveryFailed"), "error")
        elif recovered < attempted:
            self._deliver_notice(
                ui_text("recoveryPartial", count=recovered, total=attempted), "warning"
            )
        else:
            self._deliver_notice(ui_text("recoveryDone", count=recovered), "success")

    def _do_printer_recovery_state(
        self, request_id, owner_user_id, original_observations
    ):
        try:
            local_state = current_printer_recovery_state(
                owner_user_id, original_observations
            )
        except (OSError, ValueError) as exc:
            fh_log("printer recovery inventory failed: %s" % exc)
            self._deliver_printer_recovery(
                "printer-recovery-state-result",
                request_id,
                status="error",
                message=ui_text("printerBundleInvalid"),
            )
            return
        self._deliver_printer_recovery(
            "printer-recovery-state-result",
            request_id,
            localState=local_state,
        )

    def _do_apply_printer_recovery(self, request_id, bundle):
        try:
            _scope, artifacts, counts = install_printer_recovery(bundle)
        except (OSError, ValueError) as exc:
            fh_log("printer recovery install failed: %s" % exc)
            self._deliver_printer_recovery(
                "printer-recovery-action-result",
                request_id,
                status="error",
                message=ui_text("printerBundleInvalid"),
                results=[],
            )
            return
        wrote_profiles = counts["machine"] + counts["process"] > 0
        reload_requested = (
            reload_managed_local_bundle_if_available() if wrote_profiles else False
        )
        result_state = (
            "reload_requested" if reload_requested else "written_restart_required"
        )
        self._deliver_printer_recovery(
            "printer-recovery-action-result",
            request_id,
            message=(
                ui_text(
                    "printerBundleLoaded" if reload_requested
                    else "printerBundleInstalled",
                    machines=counts["machine"],
                    processes=counts["process"],
                )
                if wrote_profiles else ""
            ),
            results=[
                {
                    "kind": item["kind"],
                    "profileId": item["profile_id"],
                    "name": item["name"],
                    "state": "unchanged" if item["unchanged"] else result_state,
                }
                for item in artifacts
            ],
        )

    def _do_remove_printer_recovery(self, request_id, artifact_keys):
        try:
            outcome = remove_printer_recovery_artifacts(artifact_keys)
        except OSError as exc:
            fh_log("printer recovery removal failed: %s" % exc)
            self._deliver_printer_recovery(
                "printer-recovery-action-result",
                request_id,
                status="error",
                message=ui_text("printerBundleInvalid"),
                results=[],
            )
            return
        reload_requested = reload_managed_local_bundle_if_available()
        removed_state = (
            "removal_reload_requested"
            if reload_requested
            else "removed_restart_required"
        )
        results = [dict(item, state=removed_state) for item in outcome["removed"]]
        results.extend(dict(item, state="error") for item in outcome["failed"])
        self._deliver_printer_recovery(
            "printer-recovery-action-result",
            request_id,
            status="warning" if outcome["failed"] else "success",
            message=ui_text("summaryRemoved", count=len(outcome["removed"])),
            results=results,
        )

    def _do_install_printer_bundle(self, request_id, physical_printer_id, token):
        if not token:
            self._deliver_printer_bundle_result(
                request_id, ui_text("importSignIn"), "error"
            )
            return
        status, body = http_get(
            "/physical-printers/%d/orcaslicer-bundle" % int(physical_printer_id),
            token=token,
        )
        if status == 401:
            clear_auth()
            self._deliver_printer_bundle_result(
                request_id, ui_text("sessionExpired"), "error"
            )
            return
        if status != 200:
            self._deliver_printer_bundle_result(
                request_id,
                ui_text("printerBundleFailed", status=status),
                "error",
            )
            return
        try:
            bundle = json.loads(body.decode("utf-8"))
            counts = install_printer_bundle(bundle, physical_printer_id)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            fh_log("printer bundle install failed: %s" % exc)
            self._deliver_printer_bundle_result(
                request_id, ui_text("printerBundleInvalid"), "error"
            )
            return
        # A completed host reload is the only case where the restart notice is
        # dropped; a missing API or a rejected reload still needs a restart.
        reloaded = reload_managed_local_bundle_if_available()
        self._deliver_printer_bundle_result(
            request_id,
            ui_text(
                "printerBundleLoaded" if reloaded else "printerBundleInstalled",
                machines=counts["machine"],
                processes=counts["process"],
            ),
            physical_printer_id=physical_printer_id,
            installed=True,
        )

    def _do_remove_printer_bundle(self, request_id, physical_printer_id):
        try:
            counts = remove_installed_printer_bundle(physical_printer_id)
        except OSError as exc:
            fh_log("printer bundle removal failed: %s" % exc)
            self._deliver_printer_bundle_result(
                request_id,
                ui_text("printerBundleInvalid"),
                "error",
                physical_printer_id=physical_printer_id,
                installed=True,
            )
            return
        reload_managed_local_bundle_if_available()
        self._deliver_printer_bundle_result(
            request_id,
            ui_text("summaryRemoved", count=counts["machine"] + counts["process"]),
            physical_printer_id=physical_printer_id,
            installed=False,
        )

    def _do_printer_bundle_status(
        self, request_id, physical_printer_ids, token
    ):
        installed = installed_printer_bundle_ids(physical_printer_ids)
        # Compatibility status is deliberately local-only. Reconstructing old
        # per-printer ownership by fetching every server bundle caused an N×GET
        # fan-out merely by opening the page and failed noisily when export was
        # disabled. The Recovery Center scans durable local markers instead.
        self._deliver_printer_bundle_status(request_id, installed)

    def _start_external_oauth(self, provider, path, request_id=None):
        """Open a server-created OAuth handoff without accepting an arbitrary URL."""
        if provider not in ("google", "yandex") or not isinstance(path, str):
            return
        parsed = urllib.parse.urlsplit(path)
        expected_path = "/oauth/plugin-start/%s" % provider
        if (
            parsed.scheme
            or parsed.netloc
            or parsed.fragment
            or parsed.path != expected_path
            or not parsed.query
        ):
            return
        try:
            query = urllib.parse.parse_qs(parsed.query, strict_parsing=True)
        except ValueError:
            return
        flow_id = query.get("flow", [])
        if (
            set(query) != {"flow"}
            or len(flow_id) != 1
            or re.fullmatch(r"[A-Za-z0-9_-]{24,160}", flow_id[0]) is None
        ):
            return
        request_id = request_id if isinstance(request_id, str) and len(request_id) <= 100 else ""
        opened = open_site_path(path)
        self._deliver("oauth-browser-opened", opened=opened, requestId=request_id)

    def _open_site_path(self, path):
        # A wiki page links to other parts of the site. Inside this panel there is
        # nowhere for a second tab to go, so the link opens in the real browser.
        open_site_path(path)

    def _log_managed_preset_state(self, folder, remote_ids, loaded_preset_ids, failed_ids):
        """Record desired, on-disk and host-loaded counts as three separate facts.

        They routinely disagree: a profile written during this session only
        reaches Orca after a restart, and one Orca refused to parse never
        arrives at all. Reporting the file count as "synced" hides both.
        """
        on_disk = set(scan_local_fh_presets(folder))
        if failed_ids:
            fh_log("sync failed presets: %s" % sorted(set(failed_ids)))
        if loaded_preset_ids is None:
            fh_log(
                "sync state: desired=%d files=%d loaded=unknown"
                % (len(remote_ids), len(on_disk))
            )
            return
        loaded = on_disk & loaded_preset_ids
        pending_restart = sorted(on_disk - loaded_preset_ids)
        fh_log(
            "sync state: desired=%d files=%d loaded=%d pending_restart=%s"
            % (len(remote_ids), len(on_disk), len(loaded), pending_restart)
        )

    # --- two-way sync (plugin-side) ------------------------------------------ #
    def _import_preset_signed_out(self, msg):
        """Put one published preset into Orca without a FilamentHub account.

        Runs on the UI thread, which alone may read the host's preset list; the
        download and the write go to the serial worker, so they never interleave
        with a sync. The preset lands in the FilamentHub group like a synced one
        and is remembered so the first signed-in sync adds it to the library
        instead of removing it.
        """
        request_id = msg.get("requestId")
        preset_id = msg.get("presetId")
        if not (
            isinstance(request_id, str) and 0 < len(request_id) <= 100
            and isinstance(preset_id, int) and not isinstance(preset_id, bool)
            and preset_id > 0
        ):
            return
        known = self._known_filament_preset_names()
        refresh_user_preset_folder()

        def run():
            result = {"ok": False, "code": "failed"}
            try:
                confirm_user_preset_folder()
                ensure_bundle_metadata()
                folder = user_filament_dir()
                ensure_directory(folder)
                record = self._pull_one(preset_id, None, known, folder, None)
                if record is None:
                    status, _ = http_get(
                        "/presets/%d/export/orcaslicer.info" % preset_id
                    )
                    result["code"] = (
                        "not_found" if status == 404
                        else "offline" if status == 0 else "failed"
                    )
                else:
                    state = load_sync_state()
                    state[str(preset_id)] = record
                    save_sync_state(state)
                    remember_signed_out_import(preset_id)
                    reloaded = reload_managed_local_bundle_if_available()
                    result = {
                        "ok": True,
                        "name": record.get("name") or "",
                        "restartRequired": not reloaded,
                    }
                    fh_log("signed-out import %d written" % preset_id)
            except PluginLifecycleStopped:
                raise
            except Exception as exc:
                fh_log("signed-out import %d failed: %s" % (preset_id, failure_text(exc)))
            self._deliver("preset-import-result", requestId=request_id,
                          presetId=preset_id, result=result)

        if BACKGROUND_WORKER.submit(run) is False:
            self._deliver("preset-import-result", requestId=request_id,
                          presetId=preset_id, result={"ok": False, "code": "unavailable"})

    def _pull_one(self, pid, token, known_presets, folder, remote):
        # Download a FilamentHub preset and write it locally under the FilamentHub
        # group. Returns the sync-state record to store, or None on failure.
        version_id = (remote or {}).get("selected_version_id")
        export_path = "/presets/%d/export/orcaslicer.json" % pid
        if isinstance(version_id, int):
            export_path += "?version_id=%d" % version_id
        status, body = http_get(export_path, token=token)
        if status != 200:
            fh_log("pull %d FAILED: export HTTP %s" % (pid, status))
            return None
        try:
            profile = validate_filament_profile(json.loads(body.decode("utf-8")))
        except (TypeError, ValueError) as exc:
            fh_log("pull %d FAILED: bad export payload: %r" % (pid, exc))
            return None
        ensure_parent_exists(profile, known_presets)
        ensure_filament_colour(profile)
        profile["bundle_id"] = "%s%d" % (BUNDLE_PREFIX, pid)
        source_name = profile.get("name") or ("FilamentHub preset %d" % pid)
        name = filament_display_name(profile, source_name)
        profile_path = preset_file_path(folder, name, pid)
        name = apply_managed_filename_identity(profile, profile_path)
        base = profile_path[:-len(".json")]
        # Re-check after the local adjustments: an already working file must never
        # be replaced by a profile Orca would refuse to load.
        try:
            validate_filament_profile(profile)
        except ValueError as exc:
            fh_log("pull %d FAILED: profile Orca would reject: %r" % (pid, exc))
            return None
        try:
            with side_effect_transaction():
                write_managed_info(base, pid, token, version_id)
                write_json_atomic(profile_path, profile)
                remove_stale_preset_files(folder, pid, profile_path)
        except OSError as exc:
            fh_log("pull %d FAILED: write error at %s: %r" % (pid, profile_path, exc))
            return None
        record = {"updated_at": (remote or {}).get("updated_at") or "",
                  "version_id": version_id,
                  "hash": preset_content_hash(profile), "name": name,
                  "export_format": MANAGED_EXPORT_FORMAT}
        export_revision = remote_export_revision(remote)
        if export_revision is not None:
            record["export_revision"] = export_revision
        return record

    def _push_one(self, pid, token, local_entry, remote):
        # Send a locally-edited preset back to FilamentHub. The backend updates the
        # user's own preset or forks a non-owned one into a new user preset.
        profile = local_entry["profile"]
        local_name = profile.get("name") or ("FilamentHub preset %d" % pid)
        remote_name = (remote or {}).get("name") or ""
        normalized_remote_name = safe_filename(remote_name) if remote_name else ""
        automatic_local_names = set()
        if normalized_remote_name:
            automatic_display_name = safe_filename(
                filament_display_name(profile, normalized_remote_name)
            )
            legacy_display_name = safe_filename(
                _legacy_material_display_name(profile, normalized_remote_name)
            )
            automatic_local_names.update({
                normalized_remote_name,
                "%s (FH-%d)" % (normalized_remote_name, pid),
                automatic_display_name,
                "%s (FH-%d)" % (automatic_display_name, pid),
                legacy_display_name,
                "%s (FH-%d)" % (legacy_display_name, pid),
            })
        upload_name = (
            remote_name
            if local_name in automatic_local_names
            else filament_source_name(profile, local_name)
        )
        upload_profile = restore_remote_parent_for_upload(profile, pid, token)
        if upload_profile is None:
            fh_log("push %d deferred: canonical parent could not be verified" % pid)
            return None
        upload_profile["name"] = upload_name
        upload_profile["filament_settings_id"] = [upload_name]
        item = {
            "fhub_id": pid,
            "base_version_id": (
                local_entry.get("version_id")
                or (remote or {}).get("selected_version_id")
            ),
            "name": upload_name[:200],
            "orcaslicer_settings": upload_profile,
            "source": "orcaslicer",
        }
        info_path = local_entry["path"][:-len(".json")] + ".info"
        try:
            with open(info_path, "r", encoding="utf-8") as fh:
                item["info_content"] = fh.read()
        except OSError:
            pass
        status, response_body = http_post_json(
            "/orcaslicer/filaments/import", token, {"profiles": [item]}
        )
        if status != 200:
            fh_log("push %d FAILED: import HTTP %s" % (pid, status))
            return None
        try:
            response_items = (
                json.loads(response_body.decode("utf-8")) or {}
            ).get("results") or []
            response_item = response_items[0] if response_items else {}
        except (AttributeError, UnicodeDecodeError, ValueError):
            response_item = {}
        server_id = response_item.get("fhub_id")
        if not isinstance(server_id, int):
            server_id = pid
        server_version_id = response_item.get("version_id")
        if not isinstance(server_version_id, int):
            server_version_id = item.get("base_version_id")

        result_path = local_entry["path"]
        result_hash = local_entry["hash"]
        if server_id != pid:
            # Editing a foreign shared preset creates a personal fork. Move the
            # saved bytes to the new managed identity and quarantine the old
            # marker pair so the source can be downloaded again independently.
            fork_profile = dict(profile)
            fork_profile["bundle_id"] = "%s%d" % (BUNDLE_PREFIX, server_id)
            fork_profile["fhub_id"] = str(server_id)
            fork_profile["fhub_source"] = "filamenthub"
            fork_path = preset_file_path(
                os.path.dirname(local_entry["path"]),
                fork_profile.get("name") or upload_name,
                server_id,
            )
            apply_managed_filename_identity(fork_profile, fork_path)
            try:
                with side_effect_transaction():
                    write_managed_info(
                        fork_path[:-len(".json")], server_id, token, server_version_id
                    )
                    write_json_atomic(fork_path, fork_profile)
                    old_artifact = {
                        "json_path": local_entry["path"],
                        "info_path": local_entry["path"][:-len(".json")] + ".info",
                    }
                    if not _quarantine_managed_preset_artifact(
                        old_artifact, "forked-from-%d" % pid
                    ):
                        fh_log("push %d fork kept both marker pairs for recovery" % pid)
                        return None
            except OSError as exc:
                fh_log("push %d fork identity write FAILED: %r" % (pid, exc))
                return None
            result_path = fork_path
            result_hash = preset_content_hash(fork_profile)
        elif isinstance(server_version_id, int):
            try:
                write_managed_info(
                    local_entry["path"][:-len(".json")],
                    pid,
                    token,
                    server_version_id,
                )
            except OSError as exc:
                fh_log("push %d version marker write FAILED: %r" % (pid, exc))
                return None

        return {
            "updated_at": (remote or {}).get("updated_at") or "",
            "version_id": server_version_id,
            "hash": result_hash,
            "name": profile.get("name") or "",
            "preset_id": server_id,
            "path": result_path,
        }

    def _do_sync(self, token, known_presets, announce=True, active_filaments=None,
                 host_profiles=None, observations=None, source_instance_id="",
                 moonraker_connections=None, loaded_presets=None, scope="all",
                 operation_id="", trigger="manual"):
        manual = trigger == "manual" or bool(operation_id)
        if not token or scope not in SYNC_SCOPES:
            if manual:
                self._deliver_sync_result(
                    ui_text("syncSignIn"), operation_id=operation_id,
                    scope=scope, status="warning",
                )
            return

        preferences = _sync_preferences(token)
        if not preferences["available"]:
            if preferences.get("status") == 401:
                # A rejected capability is not a sync failure: the signed-in page
                # mints a new one, and its arrival starts the session sync again.
                clear_auth_if_current(token)
                self._session_sync_started = False
                message_key = "sessionExpired"
            else:
                message_key = "syncUnreachable"
            if manual:
                self._deliver_sync_result(
                    ui_text(message_key), operation_id=operation_id,
                    scope=scope, status="warning",
                )
            if trigger == "speed-dial":
                push_native_notification(
                    "WarningNotificationLevel", ui_text(message_key)
                )
            return

        state = load_sync_state()
        contours = []
        overall_status = "success"
        new_draft_count = 0
        restart_required = False
        changed = False
        connection_review = False
        # "kind:detail" keys of the attention-worthy conditions found in this run.
        warning_keys = set()
        filament_report = None
        filament_report_results = None
        filament_report_requested = False

        def add_contour(kind, parts, status="success"):
            nonlocal overall_status
            summary = ", ".join(parts) if parts else ui_text("summaryNothing")
            contours.append({"kind": kind, "status": status, "summary": summary})
            if status == "error":
                overall_status = "error"
            elif status == "warning" and overall_status == "success":
                overall_status = "warning"

        if sync_scope_includes(scope, "filament"):
            filament_parts = []
            filament_status = "success"
            pulled = updated = pushed = skipped = failed = renamed = removed = conflicts = 0
            unsent = 0
            failed_ids = []
            remote_names = {}
            remote_ids = set()
            changed_file_ids = set()
            confirm_user_preset_folder()
            folder = user_filament_dir()
            allow_pull = preferences["allow_filament_presets_export"]
            allow_push = preferences["allow_filament_presets_import"]
            if allow_pull:
                ensure_bundle_metadata()
                try:
                    ensure_directory(folder)
                except OSError:
                    pass
                # Before the library is read: what sync does not find there it
                # removes from the FilamentHub group.
                protected_imports = adopt_signed_out_imports(token)
                if source_instance_id and operation_id:
                    filament_report_requested = True
                    filament_report = begin_filament_sync_report(
                        token, source_instance_id
                    )
                remote_status, remote_body = http_get("/auth/my-presets", token=token)
                if remote_status == 401:
                    clear_auth_if_current(token)
                    self._session_sync_started = False
                    filament_parts.append(ui_text("sessionExpired"))
                    filament_status = "warning"
                    warning_keys.add("filament:session")
                    remote_items = None
                elif remote_status != 200:
                    fh_log("my-presets HTTP %s" % remote_status)
                    filament_parts.append(ui_text("summaryListFailed"))
                    if remote_status == 0:
                        filament_status = "warning"
                        warning_keys.add("filament:preset-list")
                    else:
                        filament_status = "error"
                    remote_items = None
                else:
                    try:
                        remote_items = (
                            json.loads(remote_body.decode("utf-8")) or {}
                        ).get("items") or []
                    except (AttributeError, UnicodeDecodeError, ValueError):
                        fh_log("my-presets response could not be read")
                        remote_items = None
                        filament_parts.append(ui_text("summaryListFailed"))
                        filament_status = "error"

                if remote_items is not None:
                    remote_names = {
                        item.get("id"): str(item.get("name") or "").strip()
                        for item in remote_items
                        if isinstance(item, dict) and isinstance(item.get("id"), int)
                    }
                    local = scan_local_fh_presets(folder)
                    loaded_preset_ids = _resolve_loaded_managed_preset_ids(loaded_presets, local)
                    previous_managed_ids = set(local)
                    previous_managed_ids.update(
                        int(key) for key in state
                        if isinstance(key, str) and key.isdigit()
                    )
                    fh_log(
                        "sync start: plugin %s scope=%s trigger=%s remote=%d local=%d"
                        % (PLUGIN_VERSION, scope, trigger, len(remote_items), len(local))
                    )
                    for remote in remote_items:
                        preset_id = remote.get("id")
                        if not isinstance(preset_id, int):
                            continue
                        remote_ids.add(preset_id)
                        record = state.get(str(preset_id)) or {}
                        local_entry = local.get(preset_id)
                        remote_updated = remote.get("updated_at") or ""
                        if local_entry is None:
                            result = self._pull_one(
                                preset_id, token, known_presets, folder, remote
                            )
                            if result:
                                state[str(preset_id)] = result
                                pulled += 1
                                changed_file_ids.add(preset_id)
                            else:
                                failed += 1
                                failed_ids.append(preset_id)
                            continue
                        try:
                            migrated_name = migrate_managed_filament_display_name(
                                folder, preset_id, local_entry, remote
                            )
                        except (OSError, ValueError) as exc:
                            fh_log(
                                "preset %d display-name migration failed: %s"
                                % (preset_id, type(exc).__name__)
                            )
                            migrated_name = False
                        if migrated_name:
                            renamed += 1
                            changed_file_ids.add(preset_id)
                            if record:
                                record = dict(record)
                                record["hash"] = local_entry["hash"]
                                record["name"] = migrated_name
                                state[str(preset_id)] = record
                        if orca_transport_violations(local_entry["profile"]):
                            result = self._pull_one(
                                preset_id, token, known_presets, folder, remote
                            )
                            if result:
                                state[str(preset_id)] = result
                                updated += 1
                                changed_file_ids.add(preset_id)
                            else:
                                failed += 1
                                failed_ids.append(preset_id)
                            continue
                        if not record:
                            recovered = recover_sync_record(
                                preset_id, token, known_presets, local_entry,
                                remote,
                            )
                            if recovered is None:
                                skipped += 1
                                continue
                            if recovered is False:
                                if not allow_push:
                                    unsent += 1
                                    continue
                                result = self._push_one(
                                    preset_id, token, local_entry, remote
                                )
                                if result:
                                    pushed_id = result.get("preset_id") or preset_id
                                    state_record = {
                                        key: value for key, value in result.items()
                                        if key not in {"preset_id", "path"}
                                    }
                                    state[str(pushed_id)] = state_record
                                    if pushed_id != preset_id:
                                        remote_ids.add(pushed_id)
                                        changed_file_ids.add(pushed_id)
                                        restored = self._pull_one(
                                            preset_id, token, known_presets, folder, remote
                                        )
                                        if restored:
                                            state[str(preset_id)] = restored
                                            changed_file_ids.add(preset_id)
                                            pulled += 1
                                        else:
                                            state.pop(str(preset_id), None)
                                            failed += 1
                                            failed_ids.append(preset_id)
                                    else:
                                        remove_stale_preset_files(
                                            folder, preset_id, local_entry["path"]
                                        )
                                    pushed += 1
                                else:
                                    failed += 1
                                    failed_ids.append(preset_id)
                                continue
                            record = recovered
                            state[str(preset_id)] = record
                        local_changed = local_entry["hash"] != (
                            record.get("hash") or ""
                        )
                        remote_version_id = remote.get("selected_version_id")
                        if isinstance(remote_version_id, int):
                            remote_newer = remote_version_id != record.get("version_id")
                        else:
                            remote_newer = remote_updated > (
                                record.get("updated_at") or ""
                            )
                        remote_revision = remote_export_revision(remote)
                        export_revision_stale = (
                            remote_revision is not None
                            and remote_revision != record.get("export_revision")
                        )
                        if local_changed and remote_newer:
                            conflicts += 1
                            filament_status = "warning"
                            warning_keys.add("filament:conflict:%d" % preset_id)
                            fh_log(
                                "preset %d conflict: local and FilamentHub changed since the last sync"
                                % preset_id
                            )
                            continue
                        if local_changed:
                            if not allow_push:
                                unsent += 1
                                continue
                            result = self._push_one(
                                preset_id, token, local_entry, remote
                            )
                            if result:
                                pushed_id = result.get("preset_id") or preset_id
                                state_record = {
                                    key: value for key, value in result.items()
                                    if key not in {"preset_id", "path"}
                                }
                                if pushed_id == preset_id and record.get("export_format"):
                                    # Orca saved an edit of a file this format
                                    # already wrote; it needs no second download.
                                    state_record["export_format"] = record["export_format"]
                                if pushed_id == preset_id and "export_revision" in record:
                                    # The edited file still holds what the old
                                    # export wrote; the server's revision is
                                    # compared against that on the next sync.
                                    state_record["export_revision"] = record["export_revision"]
                                state[str(pushed_id)] = state_record
                                if pushed_id != preset_id:
                                    remote_ids.add(pushed_id)
                                    changed_file_ids.add(pushed_id)
                                    restored = self._pull_one(
                                        preset_id, token, known_presets, folder, remote
                                    )
                                    if restored:
                                        state[str(preset_id)] = restored
                                        changed_file_ids.add(preset_id)
                                        pulled += 1
                                    else:
                                        state.pop(str(preset_id), None)
                                        failed += 1
                                        failed_ids.append(preset_id)
                                else:
                                    remove_stale_preset_files(
                                        folder, preset_id, local_entry["path"]
                                    )
                                pushed += 1
                            else:
                                failed += 1
                                failed_ids.append(preset_id)
                        elif (
                            remote_newer
                            or record.get("export_format") != MANAGED_EXPORT_FORMAT
                            or export_revision_stale
                        ):
                            result = self._pull_one(
                                preset_id, token, known_presets, folder, remote
                            )
                            if result:
                                state[str(preset_id)] = result
                                updated += 1
                                changed_file_ids.add(preset_id)
                            else:
                                failed += 1
                                failed_ids.append(preset_id)
                        else:
                            name = local_entry["profile"].get("name") or (
                                "FilamentHub preset %d" % preset_id
                            )
                            canonical = preset_file_path(folder, name, preset_id)
                            if os.path.normcase(os.path.abspath(canonical)) != os.path.normcase(
                                os.path.abspath(local_entry["path"])
                            ):
                                if rename_managed_preset_artifact(
                                    local_entry["path"],
                                    canonical,
                                    managed_info_bytes(
                                        preset_id,
                                        local_entry.get("version_id")
                                        or record.get("version_id"),
                                    ),
                                ):
                                    local_entry["path"] = canonical
                                    renamed += 1
                                    changed_file_ids.add(preset_id)
                            remove_stale_preset_files(
                                folder, preset_id, local_entry["path"]
                            )
                            skipped += 1

                    removed, removed_ids = quarantine_unwanted_managed_preset_files(
                        folder, remote_ids, protected_imports
                    )
                    for key in list(state):
                        if key.isdigit() and int(key) not in remote_ids:
                            state.pop(key, None)
                    file_changes = bool(pulled or updated or removed or renamed)
                    bundle_reloaded = (
                        reload_managed_local_bundle_if_available()
                        if file_changes else False
                    )
                    if bundle_reloaded:
                        # This worker cannot read the live host collection.
                        # The next UI-thread sync snapshot may confirm loading;
                        # neither reload success nor file presence proves it.
                        loaded_preset_ids = None
                        filament_parts.append(ui_text("summaryReloadUnconfirmed"))
                    self._log_managed_preset_state(
                        folder, remote_ids, loaded_preset_ids, failed_ids
                    )
                    restart_required = file_changes and not bundle_reloaded
                    if filament_report is not None:
                        on_disk_ids = set(scan_local_fh_presets(folder))
                        failed_id_set = set(failed_ids)
                        report_results = []
                        for preset_id in sorted(remote_ids):
                            error_code = None
                            if preset_id in failed_id_set:
                                observed_state = "error"
                                error_code = "local_write_or_validation_failed"
                            elif preset_id not in on_disk_ids:
                                observed_state = "error"
                                error_code = "managed_file_missing"
                            elif preset_id in changed_file_ids and not bundle_reloaded:
                                observed_state = "pending_restart"
                            elif loaded_preset_ids is None:
                                observed_state = "on_disk"
                            elif preset_id in loaded_preset_ids:
                                observed_state = "loaded"
                            else:
                                observed_state = "error"
                                error_code = "host_did_not_load"
                            item = {
                                "preset_id": preset_id,
                                "preset_type": "filament",
                                "operation": "download",
                                "state": observed_state,
                            }
                            if error_code:
                                item["error_code"] = error_code
                            report_results.append(item)

                        confirmed_removed_ids = (
                            previous_managed_ids | set(removed_ids)
                        ) - remote_ids - on_disk_ids
                        report_results.extend(
                            {
                                "preset_id": preset_id,
                                "preset_type": "filament",
                                "operation": "delete",
                                "state": "removed",
                            }
                            for preset_id in sorted(confirmed_removed_ids)
                        )
                        filament_report_results = report_results
            elif not allow_push:
                filament_parts.append(ui_text("summaryDisabled"))

            if (
                active_filaments
                and allow_push
                and preferences["auto_import_local_presets"]
            ):
                imported = load_imported_draft_ids()
                sent_ids = push_filament_drafts(token, active_filaments)
                if sent_ids:
                    new_draft_count = len(sent_ids)
                    for draft_id in sent_ids:
                        imported[draft_id] = 1
                    save_imported_draft_ids(imported)
                    filament_parts.append(
                        ui_text("summaryDrafts", count=len(sent_ids))
                    )
            if pulled:
                filament_parts.append(ui_text("summaryNew", count=pulled))
            if updated:
                filament_parts.append(ui_text("summaryUpdated", count=updated))
            if pushed:
                filament_parts.append(ui_text("summarySent", count=pushed))
            if removed:
                filament_parts.append(ui_text("summaryRemoved", count=removed))
            if renamed:
                filament_parts.append(ui_text("summaryRenamed", count=renamed))
            if conflicts:
                filament_parts.append(ui_text("summaryConflict", count=conflicts))
            if unsent:
                filament_parts.append(ui_text("summaryUnsentDisabled", count=unsent))
            if skipped:
                filament_parts.append(ui_text("summaryCurrent", count=skipped))
            if failed:
                failed_names = [
                    remote_names.get(preset_id) or "FH-%d" % preset_id
                    for preset_id in dict.fromkeys(failed_ids)
                ]
                shown = ", ".join(failed_names[:3])
                if len(failed_names) > 3:
                    filament_parts.append(ui_text(
                        "summaryFailedNamesMore",
                        names=shown,
                        count=len(failed_names) - 3,
                    ))
                else:
                    filament_parts.append(ui_text("summaryFailedNames", names=shown))
                filament_status = "error"
            changed = changed or bool(
                pulled or updated or pushed or removed or renamed or new_draft_count
            )
            add_contour("filament", filament_parts, filament_status)

        for kind in ("machine", "process"):
            if not sync_scope_includes(scope, kind):
                continue
            permission_key = (
                "allow_printer_profiles_import"
                if kind == "machine"
                else "allow_print_profiles_import"
            )
            if not preferences[permission_key]:
                add_contour(kind, [ui_text("summaryDisabled")])
                continue
            scan = (host_profiles or {}).get(kind) or {}
            items = scan.get("items") or []
            complete = bool(scan.get("complete"))
            sent, failed = push_user_profiles(
                kind, token, items, state, authoritative=complete
            )
            changed = changed or bool(sent)
            parts = []
            if sent:
                parts.append(ui_text("summarySent", count=sent))
            if failed:
                parts.append(ui_text("summaryFailed", count=failed))
            status = "error" if failed else "success"
            if not complete:
                parts.append(ui_text("summaryScanIncomplete"))
                warning_keys.add("%s:scan" % kind)
                if status == "success":
                    status = "warning"
            add_contour(kind, parts, status)

        if sync_scope_includes(scope, "machine") and preferences[
            "allow_printer_profiles_import"
        ]:
            observation_status, _observation_result = send_printer_observations(
                token,
                _observations_for_sync(
                    observations,
                    share_endpoints=preferences["sync_printer_endpoints"],
                    discovery_key=preferences.get("printer_discovery_key", ""),
                    local_connections=moonraker_connections,
                ),
                source_instance_id,
            )
            if observation_status not in (None, 200):
                overall_status = "error"
                for item in contours:
                    if item["kind"] == "machine":
                        item["status"] = "error"
                        item["summary"] = "%s, %s" % (
                            item["summary"],
                            ui_text("summaryObservationFailed"),
                        )
                        break
            elif _observation_result.get("pending"):
                # Connections waiting for the person's confirmation are a to-do,
                # not a failed sync: the page offers the way there, calmly.
                connection_review = True
                for item in contours:
                    if item["kind"] == "machine":
                        item["summary"] += ", " + ui_text(
                            "summaryConnectionReview",
                            count=int(_observation_result.get("pending") or 0),
                        )
                        break
            sync_happy_hare_topologies(token, moonraker_connections)

        if sync_scope_includes(scope, "machine"):
            try:
                manual_connections = verified_local_setup_connections(token)
                sync_happy_hare_topologies(token, manual_connections)
            except (ValueError, OSError):
                fh_log("Local printer connection sync unavailable")

        # An automatic run reports a lasting condition once; repeating the same
        # warning at every start teaches people to stop reading it.
        announced = {
            key for key in state.get(ANNOUNCED_WARNINGS_KEY) or []
            if isinstance(key, str)
        }
        new_warning = bool(warning_keys - announced)
        state[ANNOUNCED_WARNINGS_KEY] = sorted(
            {
                key for key in announced
                if not sync_scope_includes(scope, key.split(":", 1)[0])
            }
            | warning_keys
        )
        save_sync_state(state)
        if filament_report_requested:
            report_ok = False
            if filament_report is not None and filament_report_results is not None:
                report_ok = complete_filament_sync_report(
                    token,
                    source_instance_id,
                    filament_report[0],
                    filament_report[1],
                    filament_report_results,
                )
            if not report_ok:
                overall_status = mark_sync_report_failed(contours, overall_status)
        labels = {
            "filament": ui_text("profileFilament"),
            "machine": ui_text("profileMachine"),
            "process": ui_text("profileProcess"),
        }
        title_key = {
            "success": "syncCompleteTitle",
            "warning": "syncAttentionTitle",
            "error": "syncPartialTitle",
        }[overall_status]
        text = ui_text(title_key) + "\n" + "\n".join(
            "%s: %s" % (labels[item["kind"]], item["summary"])
            for item in contours
        )
        if restart_required:
            text += "\n" + ui_text("dropdownRestart")
        fh_log(
            "sync done: scope=%s trigger=%s status=%s"
            % (scope, trigger, overall_status)
        )
        if trigger in NATIVE_NOTIFY_TRIGGERS:
            notice = native_sync_notice(
                trigger, overall_status, new_warning, restart_required
            )
            if notice is not None:
                push_native_notification(*notice)
        if announce or operation_id:
            # An explicit Sync always reports. An automatic run speaks only about
            # a change, a failure or a warning it has not shown before.
            self._deliver_sync_result(
                text,
                new_draft_count,
                operation_id=operation_id,
                scope=scope,
                status=overall_status,
                contours=contours,
                notify=(
                    manual
                    or overall_status == "error"
                    or new_warning
                    or (changed and plugin_setting("sync_success_notice"))
                ),
                connection_review=connection_review,
            )


_PAGES = getattr(orca, "pages", None)
_PAGE_CAPABILITY_BASE = getattr(_PAGES, "PagesPluginCapabilityBase", None)


class _PageWindowProxy:
    """Adapt the host Pages push API to the window helper contract."""

    def __init__(self, page):
        self._page = page

    def is_open(self):
        return self._page is not None

    def post(self, payload):
        self._page.post_message(payload)


if _PAGE_CAPABILITY_BASE is not None:
    class FilamentHubPage(_PluginRuntimeLifecycleMixin, _PAGE_CAPABILITY_BASE):
        def __init__(self):
            super().__init__()
            self._catalog = FilamentHubCatalog()
            self._catalog.win = _PageWindowProxy(self)
            self._catalog._session_sync_started = False
            self._catalog._direct_bridge_session = ""
            self._catalog._local_window = None
            self._catalog._local_dialog_session = ""
            self._catalog._local_dialog_context = None

        def get_name(self):
            return "FilamentHub"

        def get_icon(self):
            return ensure_icon()

        def on_load(self):
            apply_plugin_settings(read_capability_settings(self), apply_server=True)
            super().on_load()
            _set_slice_delivery_target(self._catalog)

        def has_config_ui(self):
            return True

        def get_config_ui(self):
            return render_settings_page()

        def get_default_config(self):
            return dict(PLUGIN_SETTINGS_DEFAULTS)

        def get_ui(self):
            apply_plugin_settings(read_capability_settings(self))
            prime_background_runtime(explicit=True)
            self._catalog._direct_bridge_session = secrets.token_urlsafe(32)
            return render_direct_page(self._catalog._direct_bridge_session)

        def on_message(self, message):
            if isinstance(message, str):
                try:
                    message = json.loads(message)
                except ValueError:
                    return
            apply_plugin_settings(read_capability_settings(self))
            self._catalog.on_message(message)

        def on_lifecycle_event(self, event, ctx):
            if event != _PRESET_SAVED_EVENT:
                if event in _NOTED_HOST_EVENTS:
                    note_host_print_event(event, ctx)
                return
            try:
                apply_plugin_settings(read_capability_settings(self))
                self._catalog._on_preset_saved(ctx)
            except Exception as exc:
                fh_log("preset-saved handler failed: %s" % failure_text(exc))

        def on_unload(self):
            self._catalog.on_close()
            if _slice_delivery_target() is self._catalog:
                _set_slice_delivery_target(None)
            stop_plugin_runtime()

    class FilamentHubSyncAction(orca.script.ScriptPluginCapabilityBase):
        """Speed Dial entry point. The host lists every script capability there,
        titled by get_name(), so the name is fixed and not localized."""

        def get_name(self):
            return SYNC_ACTION_NAME

        def __init__(self):
            super().__init__()
            self._snapshot_lock = threading.Lock()
            self._snapshot_waiters = set()
            self._cancel_generation = 0

        def on_cancelled(self):
            with self._snapshot_lock:
                self._cancel_generation += 1
                for waiter in self._snapshot_waiters:
                    waiter.set()

        def on_unload(self):
            self.on_cancelled()

        def execute(self):
            with self._snapshot_lock:
                generation = self._cancel_generation
            with _PLUGIN_RUNTIME_LOCK:
                epoch = _PLUGIN_RUNTIME_EPOCH
            catalog = _slice_delivery_target()
            if catalog is None:
                return orca.ExecutionResult.skipped(ui_text("syncUnavailable"))
            if not (load_saved_auth() or {}).get("accessToken"):
                return orca.ExecutionResult.skipped(ui_text("syncSignIn"))
            if threading.current_thread() is not threading.main_thread():
                return self._open_sync_status(catalog, generation, epoch)
            failure = self._queue_sync(catalog)
            if failure:
                return orca.ExecutionResult.skipped(ui_text(failure))
            return orca.ExecutionResult.success(ui_text("syncStarted"))

        @staticmethod
        def _queue_sync(catalog, *, snapshot=None, submit=None):
            if snapshot is None:
                refresh_ui_language()
            prime_background_runtime(explicit=True)
            denied_before = worker_denial_count()
            if snapshot is None:
                started = catalog._start_background_sync("all", "speed-dial")
            else:
                started = catalog._start_background_sync(
                    "all", "speed-dial", snapshot=snapshot, submit=submit,
                )
            if not started:
                if worker_denial_count() > denied_before:
                    return "backgroundDenied"
                return "syncUnavailable"
            resume_deferred_background_threads()
            return None

        def _open_sync_status(self, catalog, generation, epoch):
            """Copy presets on the UI thread; do all I/O in this audited Script call."""
            from html import escape

            ready = threading.Event()
            with self._snapshot_lock:
                if generation != self._cancel_generation:
                    return orca.ExecutionResult.skipped(ui_text("syncUnavailable"))
                self._snapshot_waiters.add(ready)
            snapshot = None
            capture_error = None

            def current():
                with self._snapshot_lock:
                    if generation != self._cancel_generation:
                        return False
                with _PLUGIN_RUNTIME_LOCK:
                    active = _PLUGIN_RUNTIME_ACTIVE and _PLUGIN_RUNTIME_EPOCH == epoch
                return active and _slice_delivery_target() is catalog

            def submit(function, *args):
                # Linearize the enqueue after preparation against cancellation
                # and unload. The host's audit scope still belongs to this worker.
                with self._snapshot_lock, _PLUGIN_RUNTIME_LOCK:
                    if (
                        generation != self._cancel_generation
                        or not _PLUGIN_RUNTIME_ACTIVE
                        or _PLUGIN_RUNTIME_EPOCH != epoch
                        or _slice_delivery_target() is not catalog
                    ):
                        return False
                    return BACKGROUND_WORKER.submit(function, *args)

            def on_message(message):
                nonlocal snapshot, capture_error
                if ready.is_set() or message != {"type": "sync-ready"}:
                    return
                try:
                    if current():
                        snapshot = catalog._snapshot_speed_dial_presets()
                except Exception as exc:
                    capture_error = type(exc).__name__
                finally:
                    ready.set()

            html = """<!doctype html><meta charset="utf-8">
<style>body{font:message-box;margin:24px;color:var(--orca-text,CanvasText);
background:var(--orca-bg,Canvas)}</style>
<p id="status" role="status" data-unavailable="%s">%s</p>
<script>
var statusLine = document.getElementById('status');
var deadline = Date.now() + 30000;
var listening = false;
var timer = setInterval(function () {
  if (Date.now() >= deadline) {
    clearInterval(timer);
    statusLine.textContent = statusLine.dataset.unavailable;
    return;
  }
  if (listening || !window.orca) return;
  window.orca.onMessage(function (message) {
    clearInterval(timer);
    statusLine.textContent = message.text;
  });
  listening = true;
  window.orca.postMessage({type:'sync-ready'});
}, 100);
</script>""" % (escape(ui_text("syncUnavailable")), escape(ui_text("syncTitle")))
            try:
                window = orca.host.ui.create_window(
                    title=self.get_name(), html=html, width=420, height=160,
                    on_message=on_message, on_close=ready.set,
                )
                # Event.wait releases the GIL, so the UI callback and the host's
                # cancellation hook can both run while the Script worker waits.
                ready.wait(30)
            except (AttributeError, RuntimeError):
                return orca.ExecutionResult.skipped(ui_text("syncUnavailable"))
            finally:
                ready.set()
                with self._snapshot_lock:
                    self._snapshot_waiters.discard(ready)

            if capture_error:
                fh_log("Speed Dial preset snapshot failed: %s" % capture_error)
            failure = "syncUnavailable"
            if snapshot is not None and current():
                if not (load_saved_auth() or {}).get("accessToken"):
                    failure = "syncSignIn"
                else:
                    try:
                        failure = self._queue_sync(catalog, snapshot=snapshot, submit=submit)
                    except (OSError, RuntimeError) as exc:
                        fh_log("Speed Dial sync preparation failed: %s" % failure_text(exc))
            if failure:
                message = ui_text(failure)
                window.post({"text": message})
                return orca.ExecutionResult.skipped(message)
            window.close()
            return orca.ExecutionResult.success(ui_text("syncStarted"))
else:
    FilamentHubPage = None
    FilamentHubSyncAction = None


def host_capability_lifecycle_available():
    """Whether every capability selected for this host has load/unload hooks."""
    bases = [
        _PAGE_CAPABILITY_BASE
        if _PAGE_CAPABILITY_BASE is not None
        else orca.script.ScriptPluginCapabilityBase
    ]
    if _SLICE_CAPABILITY_BASE is not None:
        bases.append(_SLICE_CAPABILITY_BASE)
    return all(
        callable(getattr(base, "on_load", None))
        and callable(getattr(base, "on_unload", None))
        for base in bases
    )


def _unsupported_permission_keyword(request, error, keyword):
    """Recognize an older host's argument binder, never a failed permission call."""
    # A Python function body adds another frame. Its own TypeError must not
    # silently downgrade a permission request, even if its text looks similar.
    traceback = error.__traceback__
    if traceback is not None and traceback.tb_next is not None:
        return False
    message = str(error)
    if (
        (inspect.isfunction(request) or inspect.ismethod(request))
        and "got an unexpected keyword argument '%s'" % keyword in message
    ):
        return True
    # pybind11 reports the supported signature instead of naming the unknown
    # keyword. A TypeError from a C++ body also has one Python traceback frame,
    # so it must include that signature before it can trigger a fallback.
    # The arguments actually supplied follow "Invoked with:".
    supported, separator, _invoked = message.partition("Invoked with:")
    return bool(
        separator
        and "request_permissions(): incompatible function arguments" in supported
        and "The following argument types are supported:" in supported
        and not re.search(r"\b%s\s*:" % re.escape(keyword), supported)
    )


def declare_host_permissions():
    """Declare everything the plugin will reach in Orca's one load question.

    OrcaSlicer forgets every grant when the plugin is installed or updated, and
    each target left undeclared becomes its own question in the middle of work.
    So the load question names the service origins, the printers this plugin
    was allowed to reach before (each as ``scheme://host``: every path, port and
    direct connection of that printer), the fixed addresses of the local printer
    search, the one program that opens links in the browser, the folder where
    OrcaSlicer writes its slices, and threads.
    A host that lacks a keyword receives the request without it; what was left
    out is asked about on first use, as before. A new printer is asked about
    the first time it is used, then joins the next load question.
    """
    global _LAN_SEARCH_DECLARED
    _LAN_SEARCH_DECLARED = False
    request = getattr(orca, "request_permissions", None)
    if not callable(request):
        return False
    # Page settings are applied later in on_load(), so production declares both
    # selectable origins. Development asks only for its explicit local/test site.
    network = [SITE_URL] if DEV_CONTOUR else list(PROD_SITE_URLS.values())
    for origin in remembered_printer_origins():
        if origin not in network:
            network.append(origin)
    arguments = {
        "network": network,
        "network_socket": lan_search_socket_targets(),
        "process": [_LINK_OPENER] if _LINK_OPENER else [],
        "fs_read": orca_slice_read_targets(),
        "threading": True,
    }
    for keyword in ("process", "fs_read"):
        if not arguments[keyword]:
            del arguments[keyword]
    # A folder alone is no reason to ask; it rides along with the rest.
    while set(arguments) - {"fs_read"}:
        try:
            result = request(**arguments)
        except TypeError as exc:
            # Only an older host's argument binder leads to the smaller request.
            unsupported = [
                keyword for keyword in arguments
                if _unsupported_permission_keyword(request, exc, keyword)
            ]
            if not unsupported:
                raise
            for keyword in unsupported:
                del arguments[keyword]
            continue
        # The official API records declarations and returns None; the host asks the
        # user after registration. Also respect an explicit refusal from a host shim.
        if result is False:
            raise PermissionError("FilamentHub permission request denied")
        _LAN_SEARCH_DECLARED = "network_socket" in arguments
        return True
    fh_log("host cannot take a threading permission request")
    return False


@orca.plugin
class FilamentHubPlugin(orca.base):
    def register_capabilities(self):
        declare_host_permissions()
        # Hosts predating capability lifecycle hooks still need the registration
        # behavior used by earlier plugin releases. Current hosts start resources
        # from on_load and stop them through on_cancelled/on_unload instead.
        if not host_capability_lifecycle_available():
            start_plugin_runtime()
        if FilamentHubPage is not None:
            orca.register_capability(FilamentHubPage)
            orca.register_capability(FilamentHubSyncAction)
        else:
            orca.register_capability(FilamentHubCatalog)
        if FilamentHubSliceReporter is not None:
            orca.register_capability(FilamentHubSliceReporter)
