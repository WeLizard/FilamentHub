"""Prusa printers read over PrusaLink, their local HTTP API.

The Buddy firmware serves it on the MK4/MK4S, MK3.5/3.9, XL, CORE One and
MINI; the Prusa-Link service on a Raspberry Pi serves it for the MK3S and
MK2.5S. What the answers mean, and how a login is computed, is read by
``_prusalink.py``, a copy of the OrcaSlicer plugin's own module, where the
sources of every field are given; this module only asks.

The person enters one password. Buddy shows it on its screen and takes it as
the HTTP Digest password of the user ``maker``; older firmware takes the same
text as an API key, and Prusa-Link takes the API key set in its settings.
Sources disagree on which Buddy versions accept which, so Edge tries Digest,
which keeps the password off the wire, then the key, and stays with the one
that worked. A Prusa-Link with its own user name is given that name.

The local API names no MMU3 slot and no XL tool, so one spool is reported for
a Buddy printer with one nozzle and no MMU, and no slot for the others. It
tells no filament length: the plugin charges the slicer's estimate from
OrcaSlicer's copy of the job, which Edge does not have, so nothing is charged.
Edge sends the printer GET requests only.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

from ..errors import HttpRequestError, ProviderUnavailable
from ..http import JsonHttpClient
from ._lan import local_http_client
from ._prusalink import (
    PRUSALINK_CAPABILITIES,
    PRUSALINK_DEFAULT_PORT,
    PRUSALINK_IDENTITY_KIND,
    PRUSALINK_INFO_PATH,
    PRUSALINK_JOB_PATH,
    PRUSALINK_LEGACY_PRINTER_PATH,
    PRUSALINK_STATUS_PATH,
    PRUSALINK_VERSION_PATH,
    prusalink_credentials,
    prusalink_digest_authorization,
    prusalink_digest_challenge,
    prusalink_printer,
    prusalink_serial,
    prusalink_single_spool,
    prusalink_slots,
    prusalink_version_kind,
)
from .base import ProviderSnapshot

DEVICE = "PrusaLink printer"
# The one user Buddy knows.
BUDDY_USER = "maker"
# A firmware update may add the model to /api/version; ask again now and then.
VERSION_MAX_AGE_SECONDS = 3600.0
NO_ANSWER = "PrusaLink printer did not answer"
REFUSED = "PrusaLink printer rejected the password"
OCTOPRINT = "This address answers as OctoPrint; connect it through the OctoPrint plugin"
OLD_FIRMWARE = "PrusaLink printer needs newer firmware: it does not name itself"
NO_IDENTITY = "PrusaLink printer did not report its serial number"
INVALID = "PrusaLink printer gave an unexpected answer"


def prusalink_logins(username: str | None, password: str | None) -> list[dict[str, Any]]:
    """The logins to try, in order; raises ValueError for one that cannot be sent."""
    logins = [prusalink_credentials("user", None, username or BUDDY_USER, password)]
    if not username:
        logins.append(prusalink_credentials("key", password, None, None))
    usable = [login for login in logins if login is not None]
    if len(usable) != len(logins):
        raise ValueError("invalid PrusaLink login")
    return usable


class PrusaLinkProvider:
    def __init__(
        self,
        host: str,
        *,
        port: int = PRUSALINK_DEFAULT_PORT,
        username: str | None,
        password: str | None,
        timeout: float,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._logins = prusalink_logins(username, password)
        self._login = 0
        # The Digest challenge being answered, kept while the printer accepts it.
        self._challenge: dict[str, Any] | None = None
        self._count = 0
        self._cnonce = secrets.token_hex(8)
        # Serial number, /api/version and when it was asked.
        self._known: tuple[str, Any, float] | None = None

    def capabilities(self) -> list[str]:
        return list(PRUSALINK_CAPABILITIES)

    def _headers(self, path: str) -> dict[str, str]:
        login = self._logins[self._login]
        if login["mode"] == "key":
            return {"X-Api-Key": login["key"]}
        if self._challenge is None:
            return {}
        self._count += 1
        return {
            "Authorization": prusalink_digest_authorization(
                self._challenge,
                "GET",
                path,
                login["user"],
                login["password"],
                self._cnonce,
                self._count,
            )
        }

    def _get(self, client: JsonHttpClient, path: str) -> Any:
        """One answer, logging in on the way; HttpRequestError keeps its status code."""
        answered = False
        while True:
            try:
                _status, answer, _headers = client.request(
                    "GET", path, headers=self._headers(path), expected_statuses={200, 204}
                )
                return answer
            except HttpRequestError as exc:
                if exc.status_code not in {401, 403}:
                    raise
                refusal = exc
            if self._logins[self._login]["mode"] == "digest" and not answered:
                # First contact, or a nonce the printer let expire.
                self._challenge = prusalink_digest_challenge(refusal.challenges)
                self._count = 0
                answered = True
                if self._challenge is not None:
                    continue
            self._challenge = None
            answered = False
            self._login += 1
            if self._login == len(self._logins):
                self._login = 0
                raise ProviderUnavailable(REFUSED) from refusal

    def _optional(self, client: JsonHttpClient, path: str) -> Any:
        """An answer the reading can do without, such as a job that has just ended."""
        try:
            return self._get(client, path)
        except HttpRequestError as exc:
            if exc.status_code is None:
                raise
            return None

    def _version(self, client: JsonHttpClient) -> Any:
        version = self._get(client, PRUSALINK_VERSION_PATH)
        kind = prusalink_version_kind(version)
        if kind != "prusalink":
            raise ProviderUnavailable(OCTOPRINT if kind == "octoprint" else INVALID)
        return version

    def _identify(self, client: JsonHttpClient) -> tuple[str, Any, Any]:
        """The serial number, ``/api/version`` and ``/api/v1/info`` of this printer."""
        known, self._known = self._known, None
        if known is not None and time.monotonic() - known[2] >= VERSION_MAX_AGE_SECONDS:
            known = None
        version = known[1] if known is not None else self._version(client)
        asked = known[2] if known is not None else time.monotonic()
        try:
            info = self._get(client, PRUSALINK_INFO_PATH)
        except HttpRequestError as exc:
            if exc.status_code == 404:
                raise ProviderUnavailable(OLD_FIRMWARE) from exc
            raise
        serial = str(prusalink_serial(info))
        if not serial:
            raise ProviderUnavailable(NO_IDENTITY)
        if known is not None and known[0] != serial:
            # Another printer took this address: its model is asked again.
            version, asked = self._version(client), time.monotonic()
        self._known = (serial, version, asked)
        return serial, version, info

    def read(self) -> dict[str, Any]:
        # Resolved for every reading and to a local address only: the password
        # goes to whatever answers there.
        client = local_http_client(self._host, self._port, device=DEVICE, timeout=self._timeout)
        try:
            serial, version, info = self._identify(client)
            status = self._get(client, PRUSALINK_STATUS_PATH)
            if not isinstance(status, dict):
                raise ProviderUnavailable(INVALID)
            job = None
            if isinstance(status.get("job"), dict):
                job = self._optional(client, PRUSALINK_JOB_PATH)
            legacy = None
            if prusalink_single_spool(version, info):
                # Only the OctoPrint-compatible answer names the loaded material.
                legacy = self._optional(client, PRUSALINK_LEGACY_PRINTER_PATH)
        except HttpRequestError as exc:
            raise ProviderUnavailable(NO_ANSWER if exc.status_code is None else INVALID) from exc
        return {
            "serial": serial,
            "version": version,
            "info": info,
            "status": status,
            "job": job,
            "printer": legacy,
        }

    def observe(self) -> ProviderSnapshot:
        reading = self.read()
        slots, complete = prusalink_slots(reading["version"], reading["info"], reading["printer"])
        return ProviderSnapshot(
            printer=prusalink_printer(reading["status"], reading["job"]),
            slots=slots,
            slot_topology_complete=complete,
            # An MMU or a tool changer names no slot, so nothing says what is loaded.
            capabilities=self.capabilities() if slots else ["read"],
            device_identity=(PRUSALINK_IDENTITY_KIND, reading["serial"]),
        )
