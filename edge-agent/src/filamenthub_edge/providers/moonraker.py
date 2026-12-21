"""Moonraker observations with locally opted-in, guarded Happy Hare refresh.

What a Klipper printer's answers mean (Happy Hare gates, a QIDI Box, the heads
of a Snapmaker U1, the job's filament, Moonraker's own Spoolman link) is read
by the OrcaSlicer plugin's code, copied into ``_moonraker.py``. This module
asks the printer and puts the answers into Edge's snapshot.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from ..errors import HttpRequestError, ProviderUnavailable
from ..http import JsonHttpClient
from ._moonraker import (
    _QIDI_DICT_PATH,
    MOONRAKER_BYPASS_PROVIDER_INDEX,
    _qidi_box_present,
    _snapmaker_present,
    moonraker_feed_mark,
    moonraker_feed_switches,
    moonraker_printer,
    moonraker_reports_usage_itself,
    moonraker_spoolman_link,
    moonraker_spoolman_server,
    moonraker_usage,
    moonraker_usage_query,
    parse_happy_hare_status,
    parse_qidi_box_slots,
    parse_snapmaker_slots,
    qidi_box_query,
    qidi_box_variables,
    snapmaker_query,
)
from .base import ProviderSnapshot

BYPASS_PROVIDER_INDEX = MOONRAKER_BYPASS_PROVIDER_INDEX
QIDI_DICT_PATH = _QIDI_DICT_PATH
# Read by Edge alone: whether Happy Hare is switched on, for the guarded refresh.
_REFRESH_FIELDS = {"mmu": ["enabled"]}


def _merged_query(*queries: Mapping[str, list[str] | None]) -> dict[str, list[str] | None]:
    """One object query asking for every field any of ``queries`` asks for."""
    objects: dict[str, list[str] | None] = {}
    for query in queries:
        for name, fields in query.items():
            known = objects.get(name, [])
            # None asks for the whole object.
            objects[name] = (
                None if fields is None or known is None else list(dict.fromkeys(known + fields))
            )
    return objects


def _happy_hare_slots(topology: dict[str, Any]) -> list[dict[str, Any]]:
    """The gates of a parsed Happy Hare topology, as Edge's snapshot slots."""
    loaded = topology["filament_loaded"] is True
    slots: list[dict[str, Any]] = []
    for gate, spool_id in zip(topology["gates"], topology["actual_spool_ids"], strict=True):
        index = gate["gate"]
        slot: dict[str, Any] = {
            "provider_index": index,
            "label": f"Gate {index}",
            "kind": "gate",
            # Happy Hare: -1 unknown, 0 empty, 1 available, 2 from the buffer.
            "present": None if gate["status"] == -1 else gate["status"] in (1, 2),
            "active_feed": loaded and topology["selected_gate"] == index,
            "spool_id": spool_id,
            "spool_identity_known": topology["spool_ids_known"],
        }
        material = gate["material"].strip()
        if material:
            slot["material"] = material
        if gate["color_hex"]:
            slot["color_hex"] = gate["color_hex"]
        if "rfid_uid" in gate:
            slot["tag_uid"] = gate["rfid_uid"]
            # Happy Hare gives a UID but not whether NFC or another RFID read it.
            slot["tag_technology"] = "unknown"
        slots.append(slot)
    bypass = topology["bypass"]
    if isinstance(bypass, dict):
        slots.append(
            {
                "provider_index": BYPASS_PROVIDER_INDEX,
                "label": "Bypass",
                "kind": "bypass",
                "present": bypass["present"],
                "active_feed": loaded and bypass["selected"] is True,
            }
        )
    return slots


class MoonrakerProvider:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None,
        material_provider: str,
        timeout: float,
        http_client: JsonHttpClient | None = None,
        filamenthub_url: str = "https://filamenthub.ru",
        auto_refresh: bool = False,
    ) -> None:
        headers = {"X-Api-Key": api_key} if api_key else None
        self.http = http_client or JsonHttpClient(
            base_url,
            allow_http=True,
            timeout=timeout,
            default_headers=headers,
        )
        self.material_provider = material_provider
        self.auto_refresh = auto_refresh
        self._refresh_ready = False
        self.filamenthub_url = filamenthub_url
        self._capabilities = ["read", "presence", "consumption"]
        self._moonraker_reports_usage = True
        self._spoolman_is_filamenthub = False
        self._identity_checked_at = float("-inf")
        self._identity: tuple[str, str] | None = None
        self._feeder_checked_at = float("-inf")
        self._feeder: str | None = None
        self._qidi_dict_at = float("-inf")
        self._qidi_dict: str | None = None

    def capabilities(self) -> list[str]:
        result = list(self._capabilities)
        if self.auto_refresh and self.material_provider == "happy_hare" and self._refresh_ready:
            result.append("local_command")
        return result

    def set_refresh_ready(self, ready: bool) -> None:
        self._refresh_ready = ready

    def observe(self) -> ProviderSnapshot:
        happy_hare = self.material_provider == "happy_hare"
        feeder = None if happy_hare else self._detect_feeder()
        queries = [moonraker_usage_query("happy_hare" if happy_hare else "legacy")]
        if happy_hare:
            queries.append(_REFRESH_FIELDS)
        elif feeder == "qidi_box":
            queries.append(qidi_box_query())
        elif feeder == "snapmaker":
            queries.append(snapmaker_query())
        try:
            _, decoded, _ = self.http.request(
                "POST",
                "/printer/objects/query",
                payload={"objects": _merged_query(*queries)},
            )
        except HttpRequestError as exc:
            raise ProviderUnavailable("Moonraker object query failed") from exc
        status = self._status_map(decoded)
        printer = moonraker_printer(status) or {"state": "unknown"}
        usage = moonraker_usage(status)
        inventory_key_digest = self._inventory_key_digest()
        if self._spoolman_is_filamenthub:
            link = self._spoolman_link()
            if link is not None:
                printer["spoolman_connected"] = link
        topology = None
        slots: list[dict[str, Any]] = []
        if happy_hare:
            try:
                topology = parse_happy_hare_status(status)
            except ValueError as exc:
                raise ProviderUnavailable(str(exc)) from exc
            mmu = status["mmu"]
            if mmu.get("enabled") is not True or topology["spoolman_support"] != "pull":
                self._refresh_ready = False
            slots = _happy_hare_slots(topology)
            self._capabilities = ["read", "presence", "spool_identity"]
        else:
            if feeder == "qidi_box":
                slots = self._qidi_box_slots(status)
            elif feeder == "snapmaker":
                try:
                    slots = parse_snapmaker_slots(status)
                except ValueError:
                    slots = []
            self._capabilities = ["read", "presence"]
        if self._moonraker_reports_usage:
            # Moonraker's Spoolman link reports this printer's usage to
            # FilamentHub; Edge counting it too would debit the spool twice.
            usage = None
        else:
            self._capabilities.append("consumption")
        if topology is not None and topology["tag_read_capable"]:
            self._capabilities.append("tag_read")
        if usage is not None:
            # What tells a feed switched between two readings (the books' route).
            usage["feed_mark"] = moonraker_feed_mark(status)
            usage["feed_switches"] = moonraker_feed_switches(topology, status)
        return ProviderSnapshot(
            printer=printer,
            slots=slots,
            slot_topology_complete=topology is not None or bool(slots),
            capabilities=self.capabilities(),
            usage=usage,
            inventory_key_digest=inventory_key_digest,
            device_identity=self._device_identity(),
        )

    def _detect_feeder(self) -> str | None:
        """A QIDI Box, a Snapmaker U1's heads or nothing, from the printer's objects."""
        if time.monotonic() - self._feeder_checked_at < 60:
            return self._feeder
        self._feeder_checked_at = time.monotonic()
        try:
            _, decoded, _ = self.http.request("GET", "/printer/objects/list")
            objects = decoded.get("result", {}).get("objects")
        except (HttpRequestError, AttributeError, TypeError):
            # A failed read keeps the previous answer instead of flipping a
            # printer with a feeder to "no slots" on one lost request.
            return self._feeder
        if not isinstance(objects, list):
            return self._feeder
        if _qidi_box_present(objects):
            self._feeder = "qidi_box"
        elif _snapmaker_present(objects):
            self._feeder = "snapmaker"
        else:
            self._feeder = None
        return self._feeder

    def _qidi_box_slots(self, status: dict[str, Any]) -> list[dict[str, Any]]:
        age = time.monotonic() - self._qidi_dict_at
        if self._qidi_dict is None or age > (600 if self._qidi_dict.strip() else 60):
            self._qidi_dict_at = time.monotonic()
            try:
                _, text, _ = self.http.request("GET", QIDI_DICT_PATH, as_text=True)
                self._qidi_dict = text if isinstance(text, str) else ""
            except HttpRequestError:
                # Without the dictionary presence is still real; material and
                # colour are left unknown rather than guessed.
                self._qidi_dict = self._qidi_dict or ""
        try:
            return parse_qidi_box_slots(status, qidi_box_variables(status), self._qidi_dict)
        except ValueError:
            return []

    def _device_identity(self) -> tuple[str, str] | None:
        if time.monotonic() - self._identity_checked_at < 60:
            return self._identity
        self._identity_checked_at = time.monotonic()
        self._identity = None
        try:
            _, decoded, _ = self.http.request(
                "GET",
                "/server/database/item?namespace=moonraker&key=instance_id",
            )
            value = decoded.get("result", {}).get("value")
            self._identity = ("moonraker_instance", uuid.UUID(str(value)).hex)
        except (HttpRequestError, ValueError, AttributeError, TypeError):
            # Older/restricted servers still provide observations; no hostname
            # or shared SBC serial is substituted for missing instance identity.
            return None
        return self._identity

    def _spoolman_link(self) -> bool | None:
        """Whether Moonraker reaches FilamentHub now; None when it cannot say."""
        try:
            _, decoded, _ = self.http.request("GET", "/server/spoolman/status")
        except HttpRequestError:
            return None
        result = decoded.get("result") if isinstance(decoded, dict) else None
        return moonraker_spoolman_link(result)

    def _inventory_key_digest(self) -> str | None:
        # Unknown config must not double-debit usage.
        self._moonraker_reports_usage = True
        # Only a [spoolman] address read as FilamentHub's makes its link ours.
        self._spoolman_is_filamenthub = False
        try:
            _, decoded, _ = self.http.request("GET", "/server/config")
        except HttpRequestError:
            return None
        result = decoded.get("result") if isinstance(decoded, dict) else None
        spoolman = moonraker_spoolman_server(result)
        own_hosts = {(urlsplit(self.filamenthub_url).hostname or "").lower()}
        self._moonraker_reports_usage = moonraker_reports_usage_itself(spoolman, own_hosts)
        server = spoolman.get("server") if isinstance(spoolman, dict) else None
        self._spoolman_is_filamenthub = self._moonraker_reports_usage and server is not None
        if not isinstance(server, str):
            return None
        try:
            parsed = urlsplit(server)
        except ValueError:
            return None
        cloud = urlsplit(self.filamenthub_url)
        if (parsed.scheme, parsed.netloc) != (cloud.scheme, cloud.netloc):
            return None
        match = re.fullmatch(r"/api/v1/spool_compat/([A-Za-z0-9_-]+)/*", parsed.path)
        if not match or parsed.query or parsed.fragment:
            return None
        return hashlib.sha256(match.group(1).encode()).hexdigest()

    @staticmethod
    def _status_map(decoded: Any) -> dict[str, Any]:
        if not isinstance(decoded, dict):
            raise ProviderUnavailable("Moonraker response is invalid")
        result = decoded.get("result")
        status = result.get("status") if isinstance(result, dict) else None
        if not isinstance(status, dict):
            raise ProviderUnavailable("Moonraker status is missing")
        return status
