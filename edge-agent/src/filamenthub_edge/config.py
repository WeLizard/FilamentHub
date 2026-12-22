"""Environment and Home Assistant option parsing."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import ConfigurationError
from .http import normalize_origin
from .providers._elegoo_mqtt import elegoo_mqtt_access_code
from .providers._prusalink import prusalink_endpoint
from .providers.prusalink import prusalink_logins

MAX_OPTIONS_BYTES = 64 * 1024
MAX_CONNECTIONS = 32
CONNECTION_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
BAMBU_SERIAL = re.compile(r"[A-Za-z0-9._-]{4,64}\Z")
# The port of an Anycubic printer's LAN-mode handshake.
ANYCUBIC_INFO_PORT = 18910


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError("invalid boolean value")


def _as_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigurationError("invalid integer value")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("invalid integer value") from exc
    if parsed < minimum or parsed > maximum:
        raise ConfigurationError(f"integer value must be within {minimum}..{maximum}")
    return parsed


def _load_options(path: Path, *, required: bool = False) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            payload = handle.read(MAX_OPTIONS_BYTES + 1)
        if len(payload) > MAX_OPTIONS_BYTES:
            raise ConfigurationError("Edge options file is too large")
        decoded = json.loads(payload)
    except FileNotFoundError as exc:
        if not required:
            return {}
        raise ConfigurationError("Configured Edge options file was not found") from exc
    except (OSError, ValueError) as exc:
        raise ConfigurationError("Edge options file is invalid") from exc
    if not isinstance(decoded, dict):
        raise ConfigurationError("Edge options must be a JSON object")
    return decoded


# Printers named by their address alone: they speak MQTT or a WebSocket, not HTTP.
_SOCKET_ADAPTERS = {
    "bambu": ("mqtts", 8883, "Bambu"),
    "sdcp": ("ws", 3030, "SDCP"),
    "elegoo_mqtt": ("mqtt", 1883, "Elegoo"),
    "creality": ("ws", 9999, "Creality"),
}
# Printers that tell Edge their own identity: no serial number is configured.
_SELF_IDENTIFIED = {"sdcp", "elegoo_mqtt", "creality", "prusalink"}


def _socket_endpoint(value: str, adapter: str) -> str:
    scheme, default_port, label = _SOCKET_ADAPTERS[adapter]
    raw = value.strip()
    try:
        parsed = urlsplit(raw if "://" in raw else f"{scheme}://{raw}")
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError(f"{label} printer address has an invalid port") from exc
    if (
        parsed.scheme != scheme
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ConfigurationError(
            f"a {label} printer address is its IP address or host name, for example 192.168.1.50"
        )
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return f"{scheme}://{host}:{port or default_port}"


def _anycubic_endpoint(value: str) -> str:
    """An Anycubic printer is named by its address; the firmware fixes the ports."""
    raw = value.strip()
    try:
        parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError("Anycubic printer address has an invalid port") from exc
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or port not in {None, ANYCUBIC_INFO_PORT}
    ):
        raise ConfigurationError(
            "an Anycubic printer address is its IP address or host name, for example 192.168.1.60"
        )
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return f"http://{host}:{ANYCUBIC_INFO_PORT}"


def _prusalink_endpoint(value: str) -> str:
    """A Prusa printer is named by its address; it serves plain HTTP."""
    endpoint = prusalink_endpoint(value)
    if endpoint is None:
        raise ConfigurationError(
            "a PrusaLink printer address is its IP address or host name, for example 192.168.1.70"
        )
    host, port = endpoint
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _text(value: Any, name: str, *, maximum: int = 256) -> str:
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ConfigurationError(f"invalid {name}")
    return value.strip()


@dataclass(frozen=True)
class EdgeConfig:
    """Configuration of one adapter connection within a node."""

    filamenthub_url: str
    pairing_code: str | None = field(repr=False)
    material_provider: str
    moonraker_url: str
    moonraker_api_key: str | None = field(repr=False)
    state_path: Path
    sync_interval: int
    request_timeout: int
    allow_insecure_cloud: bool
    run_once: bool
    connection_id: str = "printer"
    name: str = "Printer"
    enabled: bool = True
    adapter: str = "moonraker"
    node_instance_id: str | None = None
    auto_refresh: bool = False
    serial_number: str | None = None
    check_code: str | None = field(default=None, repr=False)
    access_code: str | None = field(default=None, repr=False)
    username: str | None = None
    password: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class NodeConfig:
    filamenthub_url: str
    state_directory: Path
    connections: tuple[EdgeConfig, ...]
    run_once: bool = False

    @classmethod
    def load(cls) -> "NodeConfig":
        options_path = Path(os.getenv("FH_EDGE_OPTIONS_FILE", "/data/options.json"))
        options = _load_options(options_path, required="FH_EDGE_OPTIONS_FILE" in os.environ)
        unknown = options.keys() - {
            "filamenthub_url",
            "connections",
            "sync_interval",
            "request_timeout",
            "allow_insecure_cloud",
        }
        if unknown:
            raise ConfigurationError("Unknown Edge options; configure printers in connections")

        def setting(env_name: str, option_name: str, default: Any = None) -> Any:
            env_value = os.getenv(env_name)
            return env_value if env_value is not None else options.get(option_name, default)

        allow_http = _as_bool(setting("FH_EDGE_ALLOW_INSECURE_CLOUD", "allow_insecure_cloud"))
        origin = normalize_origin(
            _text(
                setting("FH_EDGE_FILAMENTHUB_URL", "filamenthub_url", "https://filamenthub.ru"),
                "FilamentHub URL",
            ),
            allow_http=allow_http,
        )
        directory = Path(os.getenv("FH_EDGE_STATE_DIRECTORY", "/data"))
        interval = _as_int(
            setting("FH_EDGE_SYNC_INTERVAL", "sync_interval"), default=30, minimum=15, maximum=3600
        )
        timeout = _as_int(
            setting("FH_EDGE_REQUEST_TIMEOUT", "request_timeout"), default=10, minimum=2, maximum=60
        )
        run_once = _as_bool(os.getenv("FH_EDGE_RUN_ONCE"))
        entries = options.get("connections", [])
        if not isinstance(entries, list) or len(entries) > MAX_CONNECTIONS:
            raise ConfigurationError(
                f"connections must be a list of at most {MAX_CONNECTIONS} items"
            )
        connections = []
        seen_ids: set[str] = set()
        seen_endpoints: set[tuple[str, str | None, int]] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ConfigurationError("each connection must be an object")
            if entry.keys() - {
                "id",
                "name",
                "enabled",
                "adapter",
                "material_provider",
                "moonraker_url",
                "moonraker_api_key",
                "pairing_code",
                "sync_interval",
                "auto_refresh",
                "printer_url",
                "serial_number",
                "check_code",
                "access_code",
                "username",
                "password",
            }:
                raise ConfigurationError("Unknown Edge connection options")
            identifier = _text(entry.get("id"), "connection id", maximum=64)
            if not CONNECTION_ID.fullmatch(identifier) or identifier in seen_ids:
                raise ConfigurationError("connection ids must be unique lowercase slugs")
            seen_ids.add(identifier)
            adapter = _text(entry.get("adapter", "moonraker"), "adapter", maximum=50)
            flashforge = adapter == "flashforge"
            bambu = adapter == "bambu"
            anycubic = adapter == "anycubic"
            self_identified = adapter in _SELF_IDENTIFIED
            provider = _text(
                entry.get(
                    "material_provider",
                    adapter if flashforge or bambu or self_identified or anycubic else "happy_hare",
                ),
                "material provider",
                maximum=50,
            )
            if entry.get("printer_url") and entry.get("moonraker_url"):
                raise ConfigurationError("set either printer_url or moonraker_url, not both")
            address = _text(
                entry.get("printer_url") or entry.get("moonraker_url"), "printer URL"
            )
            endpoint = (
                _socket_endpoint(address, adapter)
                if adapter in _SOCKET_ADAPTERS
                else _anycubic_endpoint(address)
                if anycubic
                else _prusalink_endpoint(address)
                if adapter == "prusalink"
                else normalize_origin(address, allow_http=True)
            )
            serial_number = _text(entry.get("serial_number", ""), "serial number", maximum=64)
            check_code = _text(entry.get("check_code", ""), "check code", maximum=64)
            access_code = _text(entry.get("access_code", ""), "access code", maximum=64)
            username = _text(entry.get("username", ""), "user name", maximum=256)
            password = _text(entry.get("password", ""), "password", maximum=256)
            if adapter == "prusalink":
                if not password:
                    raise ConfigurationError("a PrusaLink connection requires its password")
                try:
                    prusalink_logins(username, password)
                except ValueError as exc:
                    # It travels in HTTP headers.
                    raise ConfigurationError("invalid PrusaLink user name or password") from exc
            elif username or password:
                raise ConfigurationError("username and password apply only to PrusaLink")
            if bambu:
                if (
                    provider != "bambu"
                    or not BAMBU_SERIAL.fullmatch(serial_number)
                    or not access_code
                ):
                    raise ConfigurationError(
                        "a Bambu connection requires serial_number and access_code"
                    )
                if (
                    check_code
                    or entry.get("moonraker_url")
                    or entry.get("moonraker_api_key")
                    or _as_bool(entry.get("auto_refresh"))
                ):
                    raise ConfigurationError(
                        "Moonraker and Flashforge options do not apply to Bambu"
                    )
            elif self_identified:
                if provider != adapter:
                    raise ConfigurationError(f"the material provider of {adapter} is {adapter}")
                if (
                    serial_number
                    or check_code
                    or entry.get("moonraker_url")
                    or entry.get("moonraker_api_key")
                    or _as_bool(entry.get("auto_refresh"))
                ):
                    raise ConfigurationError(
                        f"a printer behind {adapter} reports its own identity; serial_number, "
                        "check_code and Moonraker options do not apply"
                    )
                if access_code and adapter != "elegoo_mqtt":
                    raise ConfigurationError(f"a printer behind {adapter} has no access code")
                if adapter == "elegoo_mqtt" and not elegoo_mqtt_access_code(access_code):
                    # It travels in an HTTP header and the MQTT login.
                    raise ConfigurationError("invalid Elegoo access code")
            elif access_code:
                raise ConfigurationError("access_code applies only to Bambu and Elegoo MQTT")
            if anycubic:
                if provider != "anycubic":
                    raise ConfigurationError("an Anycubic connection reports as anycubic")
                if (
                    entry.get("moonraker_url")
                    or entry.get("moonraker_api_key")
                    or _as_bool(entry.get("auto_refresh"))
                ):
                    raise ConfigurationError("Moonraker options do not apply to Anycubic")
            if flashforge:
                if provider != "flashforge" or not serial_number or not check_code:
                    raise ConfigurationError(
                        "a Flashforge connection requires serial_number and check_code"
                    )
                if entry.get("moonraker_api_key") or _as_bool(entry.get("auto_refresh")):
                    raise ConfigurationError("Moonraker options do not apply to Flashforge")
                if urlsplit(endpoint).port is None:
                    endpoint = f"{endpoint}:8898"
            elif check_code or (serial_number and not bambu and not self_identified):
                raise ConfigurationError(
                    "serial_number applies only to Flashforge and Bambu, check_code only to "
                    "Flashforge"
                )
            parsed = urlsplit(endpoint)
            key = (
                parsed.scheme,
                parsed.hostname,
                parsed.port or (443 if parsed.scheme == "https" else 80),
            )
            if key in seen_endpoints:
                raise ConfigurationError("a printer endpoint may appear only once in a node")
            seen_endpoints.add(key)
            pairing_code = _text(entry.get("pairing_code", ""), "pairing code", maximum=68)
            if len(pairing_code) > 32 and not re.fullmatch(r"FHR-[0-9A-F]{64}", pairing_code, re.I):
                raise ConfigurationError("Invalid printer recovery code")
            connections.append(
                EdgeConfig(
                    connection_id=identifier,
                    name=_text(entry.get("name", identifier), "connection name", maximum=100)
                    or identifier,
                    enabled=_as_bool(entry.get("enabled"), default=True),
                    auto_refresh=_as_bool(entry.get("auto_refresh")),
                    adapter=adapter,
                    filamenthub_url=origin,
                    pairing_code=pairing_code or None,
                    material_provider=provider,
                    moonraker_url=endpoint,
                    moonraker_api_key=_text(
                        entry.get("moonraker_api_key", ""), "printer API key", maximum=4096
                    )
                    or None,
                    serial_number=serial_number or None,
                    check_code=check_code or None,
                    access_code=access_code or None,
                    username=username or None,
                    password=password or None,
                    state_path=directory / "connections" / f"{identifier}.json",
                    sync_interval=_as_int(
                        entry.get("sync_interval"), default=interval, minimum=15, maximum=3600
                    ),
                    request_timeout=timeout,
                    allow_insecure_cloud=allow_http,
                    run_once=run_once,
                )
            )
        return cls(origin, directory, tuple(connections), run_once)
