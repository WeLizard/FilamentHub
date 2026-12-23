"""Durable Edge synchronization loop."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from threading import Event
from typing import Any

from . import __version__
from .cloud import FilamentHubCloud
from .config import EdgeConfig
from .errors import (
    AuthenticationError,
    EdgeError,
    IdentityConflict,
    PairingRequired,
    ProviderUnavailable,
    StateError,
    UsageBatchSequenceConflict,
    UsageEventConflict,
)
from .providers._usage_books import FINAL_USAGE_REFUSALS
from .providers.base import EdgeProvider, ProviderSnapshot
from .refresh import baseline_matches, refresh_happy_hare
from .state import (
    MAX_SNAPSHOT_SEQUENCE,
    MAX_USAGE_BATCH_EVENTS,
    MAX_USAGE_OUTBOX_BATCHES,
    MAX_USAGE_OUTBOX_EVENTS,
    EdgeState,
    StateStore,
)
from .usage import (
    LifecycleCheckpointReason,
    capture_pending_usage_event,
    capture_usage_events,
)

logger = logging.getLogger("filamenthub_edge")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pairing_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class EdgeRuntime:
    def __init__(
        self,
        *,
        config: EdgeConfig,
        cloud: FilamentHubCloud,
        provider: EdgeProvider,
        store: StateStore,
        state: EdgeState,
    ) -> None:
        self.config = config
        self.cloud = cloud
        self.provider = provider
        self.store = store
        self.state = state
        self.stop_event: Event | None = None
        self._verified_refresh_revision: str | None = None
        self._verified_refresh_identity: tuple[str, str] | None = None
        # What the site was last told this printer can do; unknown after a start.
        self._declared: set[str] | None = None

    def run_cycle(self, *, stop_event: Event | None = None) -> None:
        self.stop_event = stop_event
        if self._stopping():
            return
        follow_stop = getattr(self.provider, "follow_stop", None)
        if callable(follow_stop):
            follow_stop(self._stopping)
        self._ensure_paired()
        desired_fresh = False
        cloud_error: EdgeError | None = None
        try:
            self._flush_pending_observation()
            if self.state.usage_outbox and not self._stopping():
                # Uploading retained evidence remains a capability even when
                # native Spoolman now owns fresh counter sampling.
                self._heartbeat(sorted(set(self.provider.capabilities()) | {"consumption"}))
            self._flush_usage_outbox()
            if self._stopping():
                return
            self._pull_desired_snapshot()
            desired_fresh = True
        except AuthenticationError:
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
            if self.config.auto_refresh:
                self.state.refresh_status = "blocked"
                self.state.refresh_reason = "cloud_authorization"
                self.store.save(self.state)
            raise
        except EdgeError as exc:
            # Cloud outages must not stop local usage collection. Cached desired
            # assignments remain authoritative until synchronization recovers.
            cloud_error = exc
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
        if self._stopping():
            return
        try:
            snapshot = self.provider.observe()
        except ProviderUnavailable as provider_error:
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
            if self.config.auto_refresh:
                self.state.refresh_status = "blocked"
                self.state.refresh_reason = "provider_unavailable"
            self._checkpoint_without_provider(reason="disconnect")
            if cloud_error is None and not self._stopping():
                try:
                    self._flush_usage_outbox()
                    self._heartbeat(self.provider.capabilities())
                except AuthenticationError:
                    raise
                except EdgeError as exc:
                    logger.warning("Disconnect checkpoint delivery delayed: %s", exc)
            raise provider_error
        if self._stopping():
            return
        observed_at = _now_iso()
        try:
            self._verify_snapshot_identity(snapshot, observed_at=observed_at)
        except EdgeError:
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
            raise
        self._refresh_material_map(snapshot, desired_fresh=desired_fresh)
        if self.config.auto_refresh and callable(getattr(self.provider, "set_refresh_ready", None)):
            snapshot = replace(snapshot, capabilities=self.provider.capabilities())
        if self._usage_outbox_full():
            raise StateError(
                "Edge usage outbox is full; local counters were left untouched until "
                "synchronization recovers"
            )
        # A printer with one filament counter is followed by the common tracker.
        # A provider that counts another way (per slot, from the job's file)
        # keeps its own books in the same durable state.
        capture = getattr(self.provider, "capture_usage", None)
        usage_events = (
            capture(self.state, observed_at=observed_at)
            if callable(capture)
            else capture_usage_events(self.state, snapshot, observed_at=observed_at)
        )
        if usage_events:
            self._enqueue_usage_batch(usage_events)
        else:
            # The cumulative baseline and unflushed sub-checkpoint delta are
            # themselves durable evidence and must survive a restart.
            self.store.save(self.state)
        self._queue_observation(snapshot, observed_at=observed_at)
        if cloud_error is None and not self._stopping():
            try:
                self._flush_pending_observation()
                self._flush_usage_outbox()
                self._heartbeat(snapshot.capabilities)
            except AuthenticationError:
                raise
            except EdgeError as exc:
                cloud_error = exc
        if cloud_error is not None:
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
            raise cloud_error

    def _stopping(self) -> bool:
        return self.stop_event is not None and self.stop_event.is_set()

    def shutdown(self) -> None:
        """Persist the last verified counters without waiting on LAN or cloud."""
        if self.state.bridge_token is None or self.state.material_system_id is None:
            return
        self._checkpoint_without_provider(reason="shutdown")

    def reset_connection(self) -> None:
        """Explicitly revoke and clear one idle local binding before a rebind."""
        blockers = self.connection_reset_blockers()
        if blockers:
            raise StateError(
                "Edge connection reset is blocked by durable state: " + ", ".join(blockers)
            )
        if self.state.bridge_token is not None:
            try:
                self.cloud.revoke(token=self.state.bridge_token)
            except AuthenticationError:
                # An owner-side revoke already made the local token harmless.
                pass
        self.state.instance_id = f"edge-{uuid.uuid4().hex}"
        self.state.bridge_token = None
        self.state.printer_discovery_key = None
        self.state.confirmed_device_identity = None
        self.state.rejected_observation = None
        self._identity_context_checked = False
        self.state.physical_printer_id = None
        self.state.material_system_id = None
        self.state.pairing_code_digest = None
        self.state.desired_etag = None
        self.state.desired_snapshot = None
        self.state.pending_refresh = None
        self.state.applied_refresh_revision = None
        self.state.refresh_status = "disabled"
        self.state.refresh_reason = None
        self._verified_refresh_revision = None
        self._verified_refresh_identity = None
        self.state.last_snapshot_sequence = 0
        self.state.last_usage_batch_sequence = 0
        self.state.last_acked_usage_batch_sequence = None
        self.state.retry_usage_batch_sequence = None
        self.state.usage_tracker = None
        self.state.disputed_usage_events = []
        self.store.save(self.state)

    def connection_reset_blockers(self) -> list[str]:
        blockers: list[str] = []
        if self.state.pending_observation is not None:
            blockers.append("pending observation")
        if self.state.usage_outbox:
            blockers.append("usage outbox")
        if any(
            dispute["reason"] not in FINAL_USAGE_REFUSALS
            for dispute in self.state.disputed_usage_events
        ):
            blockers.append("disputed usage evidence")
        tracker = self.state.usage_tracker
        if isinstance(tracker, dict) and tracker.get("terminal_emitted") is not True:
            blockers.append("active usage tracker")
        return blockers

    def diagnostic_status(self) -> dict[str, Any]:
        return {
            "instance_id": self.state.instance_id,
            "paired": self.state.bridge_token is not None,
            "physical_printer_id": self.state.physical_printer_id,
            "material_system_id": self.state.material_system_id,
            "pending_observation": self.state.pending_observation is not None,
            "identity_conflict": self.state.rejected_observation is not None,
            "usage_outbox_batches": len(self.state.usage_outbox),
            "disputed_usage_events": len(self.state.disputed_usage_events),
            "usage_outbox_events": sum(
                len(batch.get("events", []))
                for batch in self.state.usage_outbox
                if isinstance(batch, dict)
            ),
            "usage_tracker_active": bool(
                isinstance(self.state.usage_tracker, dict)
                and self.state.usage_tracker.get("terminal_emitted") is not True
            ),
            "last_snapshot_sequence": self.state.last_snapshot_sequence,
            "last_usage_batch_sequence": self.state.last_usage_batch_sequence,
            "connection_reset_blockers": self.connection_reset_blockers(),
            "refresh_status": self.state.refresh_status,
            "refresh_reason": self.state.refresh_reason,
            "pending_refresh_revision": (self.state.pending_refresh or {}).get("revision"),
            "applied_refresh_revision": self.state.applied_refresh_revision,
        }

    def _refresh_material_map(self, snapshot: ProviderSnapshot, *, desired_fresh: bool) -> None:
        if not self.config.auto_refresh:
            self.state.refresh_status = "disabled"
            self.state.refresh_reason = None
            self._verified_refresh_revision = None
            self._set_refresh_ready(False)
            return
        desired = self.state.desired_snapshot or {}
        target = desired.get("happy_hare_refresh")
        if isinstance(target, dict):
            self.state.pending_refresh = target
        else:
            self.state.pending_refresh = None
        result = "blocked:desired_unavailable"
        if not desired_fresh:
            result = "blocked:cloud_unavailable"
        elif isinstance(target, dict):
            bound = all(
                desired.get(key) == target.get(key) == getattr(self.state, key)
                for key in ("physical_printer_id", "material_system_id")
            )
            identity = self._identity_evidence(snapshot)
            if not bound:
                result = "blocked:binding_mismatch"
            elif not identity or identity != self.state.confirmed_device_identity:
                result = "blocked:printer_identity"
            elif (self._verified_refresh_revision == target.get("revision")
                  and self._verified_refresh_identity == snapshot.device_identity
                  and "local_command" in snapshot.capabilities
                  and baseline_matches(target, snapshot.slots)):
                result = "applied"
            elif snapshot.device_identity:
                result = refresh_happy_hare(self.provider, target, snapshot.device_identity)
        status, _, reason = result.partition(":")
        if (status, reason or None) != (self.state.refresh_status, self.state.refresh_reason):
            logger.info("Happy Hare refresh %s%s", status, ": " + reason if reason else "")
        self.state.refresh_status = status
        self.state.refresh_reason = reason or None
        if status == "applied" and isinstance(target, dict):
            self.state.applied_refresh_revision = target["revision"]
            self.state.pending_refresh = None
            self._verified_refresh_revision = target["revision"]
            self._verified_refresh_identity = snapshot.device_identity
        else:
            self._verified_refresh_revision = None
            if status == "blocked":
                self._set_refresh_ready(False)
        self.store.save(self.state)

    def _set_refresh_ready(self, ready: bool) -> None:
        setter = getattr(self.provider, "set_refresh_ready", None)
        if callable(setter):
            setter(ready)

    def _ensure_paired(self) -> None:
        if self.state.bridge_token is not None and not self._new_pairing_code_available():
            if self.state.physical_printer_id is None or self.state.material_system_id is None:
                raise PairingRequired("Stored Edge pairing state is incomplete")
            return
        if not self.config.pairing_code:
            raise PairingRequired("A FilamentHub Edge pairing code is required")
        capabilities = self.provider.capabilities()
        result = self.cloud.pair(
            pairing_code=self.config.pairing_code,
            provider=self.config.material_provider,
            instance_id=self.state.instance_id,
            node_instance_id=self.config.node_instance_id,
            version=__version__,
            capabilities=capabilities,
            previous_physical_printer_id=self.state.physical_printer_id,
            previous_material_system_id=self.state.material_system_id,
        )
        self._declared = set(capabilities)
        self.state.bridge_token = result.bridge_token
        if result.source_instance_id is not None:
            pending = self.state.pending_observation
            if (
                pending is not None
                and result.last_snapshot_sequence > 0
                and (pending.get("sequence") or 0) <= result.last_snapshot_sequence
            ):
                # A snapshot is replaceable state. Sending old telemetry under a
                # fresh number would overwrite the server's newer observation.
                self.state.pending_observation = None
            self.state.last_snapshot_sequence = max(
                self.state.last_snapshot_sequence, result.last_snapshot_sequence
            )
            # Each queued batch keeps its original number for the first retry.
            self.state.last_acked_usage_batch_sequence = max(
                self.state.last_acked_usage_batch_sequence or 0, result.last_usage_batch_sequence
            )
            self.state.last_usage_batch_sequence = max(
                self.state.last_usage_batch_sequence, self.state.last_acked_usage_batch_sequence
            )
            self.state.instance_id = result.source_instance_id
            if result.printer_discovery_key is not None:
                self.state.printer_discovery_key = result.printer_discovery_key
        else:
            self.state.printer_discovery_key = result.printer_discovery_key
        self.state.physical_printer_id = result.physical_printer_id
        self.state.material_system_id = result.material_system_id
        self.state.pairing_code_digest = _pairing_digest(self.config.pairing_code)
        self.store.save(self.state)
        logger.info("Edge paired with physical printer %s", result.physical_printer_id)

    def _new_pairing_code_available(self) -> bool:
        return bool(
            self.config.pairing_code
            and _pairing_digest(self.config.pairing_code) != self.state.pairing_code_digest
        )

    def _context_payload(self) -> dict[str, Any]:
        if self.state.material_system_id is None:
            raise PairingRequired("Edge material system identity is missing")
        return {
            "material_system_id": self.state.material_system_id,
            "provider": self.config.material_provider,
            "transport": "edge_agent",
            "source_instance_id": self.state.instance_id,
        }

    def _flush_pending_observation(self) -> None:
        if self.state.pending_observation is None or self._stopping():
            return
        token = self._token()
        capabilities = self.state.pending_observation.get("capabilities") or []
        if set(capabilities) != self._declared:
            # A reading can show more than was declared at pairing: spools named
            # by the gates, tags. The site takes it only once that is declared.
            self._heartbeat(capabilities)
        try:
            result = self.cloud.upload_observation(
                token=token, payload=self.state.pending_observation
            )
        except IdentityConflict:
            # Keep the rejected evidence for diagnosis, without poisoning the
            # retry queue. Usage history and its durable outbox are untouched.
            self.state.rejected_observation = self.state.pending_observation
            self.state.pending_observation = None
            self.store.save(self.state)
            raise
        identity = self.state.pending_observation.get("device_identity")
        if identity and result.accepted:
            self.state.confirmed_device_identity = identity
            self.state.rejected_observation = None
        if result.last_sequence is not None:
            self.state.last_snapshot_sequence = max(
                self.state.last_snapshot_sequence, result.last_sequence
            )
        self.state.pending_observation = None
        self.store.save(self.state)

    def _verify_snapshot_identity(self, snapshot: ProviderSnapshot, *, observed_at: str) -> None:
        identity = self._identity_evidence(snapshot)
        if self.state.confirmed_device_identity and identity is None:
            raise ProviderUnavailable("The configured printer identity could not be verified")
        if identity and identity != self.state.confirmed_device_identity:
            # Verify replacement devices before reading counters, including at
            # shutdown. Established devices retain ordinary offline accounting.
            self._flush_pending_observation()
            self._queue_observation(snapshot, observed_at=observed_at)
            self._flush_pending_observation()
            if identity != self.state.confirmed_device_identity:
                raise ProviderUnavailable("The server has not confirmed this device identity")

    def _flush_usage_outbox(self) -> None:
        # Keep sampling and shutdown responsive even after a long cloud outage.
        for _ in range(4):
            if not self.state.usage_outbox or self._stopping():
                return
            batch = self.state.usage_outbox[0]
            sequence = self.state.retry_usage_batch_sequence or batch["sequence"]
            acknowledged = self.state.last_acked_usage_batch_sequence or 0
            try:
                self.cloud.upload_usage_batch(
                    token=self._token(),
                    # The site compares these times with another helper's; the
                    # hour of sending tells it how right this clock is.
                    payload={**batch, "sequence": sequence, "sent_at": _now_iso()},
                )
            except UsageBatchSequenceConflict as exc:
                if exc.expected_sequence <= acknowledged:
                    raise
                # Preserve the original numbers of later batches for exact ACK
                # replay, even when this batch now needs a different wire number.
                self._save_usage_state(
                    retry_usage_batch_sequence=exc.expected_sequence,
                    last_acked_usage_batch_sequence=exc.expected_sequence - 1,
                    last_usage_batch_sequence=max(
                        self.state.last_usage_batch_sequence, exc.expected_sequence
                    ),
                )
            except UsageEventConflict as exc:
                self._resolve_usage_event_conflict(batch, exc)
            else:
                remaining = self.state.usage_outbox[1:]
                acknowledged = max(acknowledged, sequence)
                self._save_usage_state(
                    usage_outbox=remaining,
                    retry_usage_batch_sequence=None,
                    last_acked_usage_batch_sequence=acknowledged,
                    last_usage_batch_sequence=(
                        self.state.last_usage_batch_sequence if remaining else acknowledged
                    ),
                )

    def _save_usage_state(self, **changes: Any) -> None:
        # A retry may reach the server before its response gets back. Persist
        # every change to its number or body before sending that new request.
        self.store.save(replace(self.state, **changes))
        for key, value in changes.items():
            setattr(self.state, key, value)

    def _resolve_usage_event_conflict(
        self, batch: dict[str, Any], conflict: UsageEventConflict
    ) -> None:
        events = batch["events"]
        index = next(i for i, event in enumerate(events) if event["event_id"] == conflict.event_id)
        event = events[index]
        expected = conflict.expected_job_sequence
        segment = event.get("segment_sequence")
        if expected is not None and type(segment) is int and segment > expected:
            # An ordinary gap may still be filled by another delivery. Only
            # park a successor of a predecessor we already preserved here.
            job_id = event.get("job_id")
            if not isinstance(job_id, str) or not any(
                dispute["source_instance_id"] == self.state.instance_id
                and dispute["event"].get("job_id") == job_id
                and dispute["event"].get("segment_sequence") == expected
                for dispute in self.state.disputed_usage_events
            ):
                raise conflict
        legacy_prefix = f"{self.state.instance_id}:{batch['sequence']}:"
        legacy_id = conflict.event_id.removeprefix(legacy_prefix)
        if (
            conflict.retry_with_new_event_id
            and conflict.event_id.startswith(legacy_prefix)
            and legacy_id.isascii()
            and legacy_id.isdecimal()
        ):
            # The old runtime derived IDs from batch numbers. Keep siblings'
            # IDs, and give this proven collision the same new ID on every retry.
            updated = {**event, "event_id": self._usage_event_id(event)}
            remaining = [*events[:index], updated, *events[index + 1:]]
            self._save_usage_state(
                usage_outbox=[{**batch, "events": remaining}, *self.state.usage_outbox[1:]]
            )
            return

        # The server cannot establish which amount has already been counted.
        # Retain the exact evidence and allow unrelated usage to synchronize.
        remaining = [*events[:index], *events[index + 1:]]
        outbox = self.state.usage_outbox[1:]
        if remaining:
            outbox.insert(0, {**batch, "events": remaining})
        self._save_usage_state(
            usage_outbox=outbox,
            retry_usage_batch_sequence=self.state.retry_usage_batch_sequence if remaining else None,
            last_usage_batch_sequence=(
                self.state.last_acked_usage_batch_sequence
                if not outbox and self.state.last_acked_usage_batch_sequence is not None
                else self.state.last_usage_batch_sequence
            ),
            disputed_usage_events=[
                *self.state.disputed_usage_events,
                {
                    "source_instance_id": self.state.instance_id,
                    "sequence": batch["sequence"],
                    "reason": conflict.code,
                    "event": event,
                },
            ],
        )
        logger.warning("Edge retained disputed usage evidence (%s)", conflict.code)

    def _pull_desired_snapshot(self) -> None:
        result = self.cloud.desired_snapshot(
            token=self._token(),
            etag=self.state.desired_etag,
        )
        if not result.changed:
            return
        if result.snapshot is None:
            return
        self.state.desired_etag = result.etag
        self.state.desired_snapshot = result.snapshot
        self.store.save(self.state)
        assigned = sum(
            1
            for slot in result.snapshot.get("slots", [])
            if isinstance(slot, dict) and slot.get("spool") is not None
        )
        logger.info(
            "Desired material state updated: %s slots, %s assigned spools",
            len(result.snapshot.get("slots", [])),
            assigned,
        )

    def _queue_observation(self, snapshot: ProviderSnapshot, *, observed_at: str) -> None:
        if self.state.pending_observation is not None:
            return
        if self.state.last_snapshot_sequence >= MAX_SNAPSHOT_SEQUENCE:
            raise PairingRequired("Edge snapshot sequence is exhausted; reset and pair Edge again")
        self.state.last_snapshot_sequence += 1
        payload = {
            **self._context_payload(),
            "capabilities": snapshot.capabilities,
            "sequence": self.state.last_snapshot_sequence,
            "observed_at": observed_at,
            "printer": snapshot.printer,
            "slots": snapshot.slots,
            "slot_topology_complete": snapshot.slot_topology_complete,
            "inventory_key_digest": snapshot.inventory_key_digest,
        }
        identity = self._identity_evidence(snapshot)
        if identity:
            payload["device_identity"] = identity
        self.state.pending_observation = payload
        self.store.save(self.state)

    def _identity_evidence(self, snapshot: ProviderSnapshot) -> dict[str, str] | None:
        if not snapshot.device_identity:
            return None
        if not self.state.printer_discovery_key and not getattr(
            self, "_identity_context_checked", False
        ):
            self.state.printer_discovery_key = self.cloud.identity_context(token=self._token())
            self._identity_context_checked = True
        key = self.state.printer_discovery_key
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            return None
        kind, value = snapshot.device_identity
        return {
            "kind": kind,
            "token": hmac.new(
                bytes.fromhex(key),
                ("device\0" + kind + "\0" + value).encode(),
                hashlib.sha256,
            ).hexdigest(),
        }

    def _usage_outbox_full(self) -> bool:
        outbox = self.state.usage_outbox
        return (
            len(outbox) >= MAX_USAGE_OUTBOX_BATCHES
            or sum(len(batch["events"]) for batch in outbox) >= MAX_USAGE_OUTBOX_EVENTS
        )

    def _enqueue_usage_batch(self, events: list[dict[str, Any]]) -> None:
        if self._usage_outbox_full():
            raise StateError(
                "Edge usage outbox is full; usage evidence was preserved but synchronization "
                "must recover before another checkpoint can be queued"
            )
        if self.state.last_usage_batch_sequence >= MAX_SNAPSHOT_SEQUENCE:
            raise PairingRequired("Edge usage sequence is exhausted; reset and pair Edge again")
        # A job counted at its end brings all of its events at once.
        for start in range(0, len(events), MAX_USAGE_BATCH_EVENTS):
            self.state.last_usage_batch_sequence += 1
            self.state.usage_outbox.append(
                {
                    **self._context_payload(),
                    "sequence": self.state.last_usage_batch_sequence,
                    "events": [
                        {**event, "event_id": self._usage_event_id(event)}
                        for event in events[start : start + MAX_USAGE_BATCH_EVENTS]
                    ],
                }
            )
        self.store.save(self.state)

    def _usage_event_id(self, event: dict[str, Any]) -> str:
        if event.get("contract_version") == 2:
            identity = json.dumps([
                self.state.instance_id, event["job_id"], event["segment_sequence"],
            ])
            return f"edge-{uuid.uuid5(uuid.NAMESPACE_URL, identity).hex}"
        if "event_id" in event:
            # A historical checkpoint may not carry an ordered segment ID.
            encoded = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            return f"edge-recovered-{hashlib.sha256(encoded.encode()).hexdigest()}"
        return f"edge-{uuid.uuid4().hex}"

    def _checkpoint_without_provider(
        self,
        *,
        reason: LifecycleCheckpointReason,
        observed_at: str | None = None,
    ) -> None:
        if self._usage_outbox_full():
            raise StateError(
                "Edge usage outbox is full; pending provider evidence was left untouched"
            )
        events = capture_pending_usage_event(
            self.state,
            observed_at=observed_at or _now_iso(),
            reason=reason,
        )
        if events:
            self._enqueue_usage_batch(events)
        else:
            self.store.save(self.state)

    def _heartbeat(self, capabilities: list[str]) -> None:
        self.cloud.heartbeat(
            token=self._token(),
            payload={
                **self._context_payload(),
                "observed_at": _now_iso(),
                "capabilities": capabilities,
            },
        )
        self._declared = set(capabilities)

    def _token(self) -> str:
        if self.state.bridge_token is None:
            raise PairingRequired("Edge bridge token is missing")
        return self.state.bridge_token
