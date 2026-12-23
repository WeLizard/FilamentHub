"""FilamentHub cloud bridge client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import (
    AuthenticationError,
    HttpRequestError,
    IdentityConflict,
    UsageBatchSequenceConflict,
    UsageEventConflict,
)
from .http import JsonHttpClient
from .providers._usage_books import refused_usage_event
from .state import MAX_SNAPSHOT_SEQUENCE


@dataclass(frozen=True)
class PairingResult:
    bridge_token: str
    physical_printer_id: int
    material_system_id: int
    printer_discovery_key: str | None = None
    source_instance_id: str | None = None
    last_snapshot_sequence: int = 0
    last_usage_batch_sequence: int = 0


@dataclass(frozen=True)
class DesiredResult:
    changed: bool
    etag: str | None
    snapshot: dict[str, Any] | None


@dataclass(frozen=True)
class ObservationResult:
    accepted: bool
    last_sequence: int | None = None


class FilamentHubCloud:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float,
        allow_insecure_http: bool,
    ) -> None:
        self.http = JsonHttpClient(
            base_url,
            allow_http=allow_insecure_http,
            timeout=timeout,
        )

    def pair(
        self,
        *,
        pairing_code: str,
        provider: str,
        instance_id: str,
        node_instance_id: str | None,
        version: str,
        capabilities: list[str],
        previous_physical_printer_id: int | None,
        previous_material_system_id: int | None,
    ) -> PairingResult:
        recovering = pairing_code.strip().upper().startswith("FHR-")
        payload: dict[str, str | int | list[str] | None]
        if recovering:
            payload = {
                "recovery_code": pairing_code.strip().upper(),
                "provider": provider,
                "transport": "edge_agent",
                "node_instance_id": node_instance_id,
                "plugin_version": version,
            }
            if previous_physical_printer_id is not None:
                payload.update({
                    "physical_printer_id": previous_physical_printer_id,
                    "material_system_id": previous_material_system_id,
                    "source_instance_id": instance_id,
                })
        else:
            payload = {
                "pairing_code": pairing_code,
                "provider": provider,
                "transport": "edge_agent",
                "source_instance_id": instance_id,
                "node_instance_id": node_instance_id,
                "plugin_version": version,
                "capabilities": capabilities,
                "previous_physical_printer_id": previous_physical_printer_id,
                "previous_material_system_id": previous_material_system_id,
            }
        path = "/api/v1/printer-bridge/recover" if recovering else "/api/v1/printer-bridge/pair"
        _, decoded, _ = self.http.request("POST", path, payload=payload)
        if not isinstance(decoded, dict):
            raise HttpRequestError("FilamentHub pairing response is invalid")
        token = decoded.get("bridge_token")
        printer_id = decoded.get("physical_printer_id")
        system_id = decoded.get("material_system_id")
        if (
            not isinstance(token, str)
            or not token.startswith("fhpb_")
            or not isinstance(printer_id, int)
            or printer_id < 1
            or not isinstance(system_id, int)
            or system_id < 1
        ):
            raise HttpRequestError("FilamentHub pairing response is invalid")
        if recovering:
            canonical_source = decoded.get("source_instance_id")
            snapshot_sequence = decoded.get("last_snapshot_sequence")
            usage_sequence = decoded.get("last_usage_batch_sequence")
            if (
                decoded.get("provider") != provider
                or decoded.get("transport") != "edge_agent"
                or decoded.get("node_instance_id") != node_instance_id
                or not isinstance(canonical_source, str)
                or not 16 <= len(canonical_source) <= 100
                or type(snapshot_sequence) is not int
                or not 0 <= snapshot_sequence <= MAX_SNAPSHOT_SEQUENCE
                or type(usage_sequence) is not int
                or not 0 <= usage_sequence <= MAX_SNAPSHOT_SEQUENCE
                or (
                    previous_physical_printer_id is not None
                    and (
                        printer_id != previous_physical_printer_id
                        or system_id != previous_material_system_id
                        or canonical_source != instance_id
                    )
                )
            ):
                raise HttpRequestError("FilamentHub recovery response is invalid")
        else:
            canonical_source = None
            snapshot_sequence = 0
            usage_sequence = 0
        return PairingResult(
            token,
            printer_id,
            system_id,
            decoded.get("printer_discovery_key"),
            canonical_source,
            snapshot_sequence,
            usage_sequence,
        )

    def identity_context(self, *, token: str) -> str | None:
        _, decoded, _ = self._authorized_request(
            "GET",
            "/api/v1/printer-bridge/identity-context",
            token=token,
            headers=self._headers(token),
            expected_statuses={200, 404},
        )
        return decoded.get("printer_discovery_key") if isinstance(decoded, dict) else None

    def desired_snapshot(self, *, token: str, etag: str | None) -> DesiredResult:
        headers = self._headers(token)
        if etag:
            headers["If-None-Match"] = etag
        status, decoded, response_headers = self._authorized_request(
            "GET",
            "/api/v1/printer-bridge/snapshot",
            token=token,
            headers=headers,
            expected_statuses={200, 304},
        )
        response_etag = next(
            (value for key, value in response_headers.items() if key.lower() == "etag"),
            None,
        )
        if status == 304:
            return DesiredResult(False, response_etag or etag, None)
        if not isinstance(decoded, dict) or not isinstance(decoded.get("slots"), list):
            raise HttpRequestError("FilamentHub desired snapshot is invalid")
        return DesiredResult(True, response_etag, decoded)

    def upload_observation(
        self, *, token: str, payload: dict[str, Any]
    ) -> ObservationResult:
        status, decoded, _ = self._authorized_request(
            "POST",
            "/api/v1/printer-bridge/snapshot",
            token=token,
            payload=payload,
            expected_statuses={200, 409},
        )
        if status == 409:
            detail = decoded.get("detail") if isinstance(decoded, dict) else None
            if isinstance(detail, dict) and detail.get("code") == "ERR_PRINTER_IDENTITY_CONFLICT":
                raise IdentityConflict(
                    "The local device does not match this printer connection", status_code=409
                )
            raise HttpRequestError("FilamentHub rejected the observation", status_code=409)
        if not isinstance(decoded, dict) or not isinstance(decoded.get("accepted"), bool):
            raise HttpRequestError("FilamentHub observation response is invalid")
        last_sequence = decoded.get("last_sequence")
        if last_sequence is not None and (
            type(last_sequence) is not int or not 1 <= last_sequence <= MAX_SNAPSHOT_SEQUENCE
        ):
            raise HttpRequestError("FilamentHub observation sequence is invalid")
        return ObservationResult(decoded["accepted"], last_sequence)

    def upload_usage_batch(self, *, token: str, payload: dict[str, Any]) -> None:
        status, decoded, _ = self._authorized_request(
            "POST",
            "/api/v1/printer-bridge/usage-batches",
            token=token,
            payload=payload,
            expected_statuses={200, 404, 409, 422},
        )
        if status != 200:
            self._raise_usage_conflict(status, decoded, payload)
        if (
            not isinstance(decoded, dict)
            or decoded.get("accepted") is not True
            or type(decoded.get("ack_sequence")) is not int
            or decoded.get("ack_sequence") != payload.get("sequence")
            or not isinstance(decoded.get("events"), list)
            or [
                item.get("event_id") if isinstance(item, dict) else None
                for item in decoded["events"]
            ]
            != [item.get("event_id") for item in payload["events"]]
        ):
            raise HttpRequestError("FilamentHub usage batch response is invalid")

    @staticmethod
    def _raise_usage_conflict(status: int, decoded: Any, payload: dict[str, Any]) -> None:
        refused = refused_usage_event(decoded, payload["events"])
        if refused is not None:
            index, reason = refused
            raise UsageEventConflict(
                reason, payload["events"][index]["event_id"], retry_with_new_event_id=False
            )
        detail = decoded.get("detail") if isinstance(decoded, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
        params = detail.get("params") if isinstance(detail, dict) else None
        if isinstance(params, dict):
            if code in (
                "ERR_PRINTER_BRIDGE_BATCH_CONFLICT", "ERR_PRINTER_BRIDGE_BATCH_OUT_OF_ORDER"
            ):
                expected = params.get("expected_sequence")
                if (
                    type(expected) is int
                    and 1 <= expected <= MAX_SNAPSHOT_SEQUENCE
                    and expected != payload.get("sequence")
                ):
                    raise UsageBatchSequenceConflict(expected)
            if code in ("ERR_PRINTER_BRIDGE_EVENT_CONFLICT", "ERR_PRINT_JOB_REPLAY_CONFLICT"):
                event_id = params.get("event_id")
                retry = params.get("retry_with_new_event_id", False)
                expected_job_sequence = (
                    params.get("expected_sequence") if code == "ERR_PRINT_JOB_REPLAY_CONFLICT"
                    else None
                )
                if (
                    isinstance(event_id, str)
                    and any(event.get("event_id") == event_id for event in payload["events"])
                    and type(retry) is bool
                    and (
                        expected_job_sequence is None
                        or (type(expected_job_sequence) is int and expected_job_sequence > 0)
                    )
                ):
                    raise UsageEventConflict(
                        code,
                        event_id,
                        retry_with_new_event_id=(
                            code == "ERR_PRINTER_BRIDGE_EVENT_CONFLICT" and retry
                        ),
                        expected_job_sequence=expected_job_sequence,
                    )
        raise HttpRequestError("FilamentHub rejected the usage batch", status_code=status)

    def heartbeat(self, *, token: str, payload: dict[str, Any]) -> None:
        _, decoded, _ = self._authorized_request(
            "POST",
            "/api/v1/printer-bridge/heartbeat",
            token=token,
            payload=payload,
        )
        if not isinstance(decoded, dict) or decoded.get("accepted") is not True:
            raise HttpRequestError("FilamentHub heartbeat response is invalid")

    def revoke(self, *, token: str) -> None:
        self._authorized_request(
            "DELETE",
            "/api/v1/printer-bridge/connection",
            token=token,
            expected_statuses={204},
        )

    def _authorized_request(
        self,
        method: str,
        path: str,
        *,
        token: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        expected_statuses: set[int] | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        try:
            status, decoded, response_headers = self.http.request(
                method,
                path,
                payload=payload,
                headers=headers or self._headers(token),
                expected_statuses=expected_statuses,
            )
        except HttpRequestError as exc:
            if exc.status_code == 401:
                raise AuthenticationError(
                    "FilamentHub Edge connection is no longer authorized",
                    status_code=401,
                ) from exc
            raise
        return status, decoded, dict(response_headers)

    @staticmethod
    def _headers(token: str) -> dict[str, str]:
        return {"X-FilamentHub-Bridge-Token": token}
