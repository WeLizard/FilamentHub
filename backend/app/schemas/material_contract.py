"""Schemas for the physical-printer and material-system contract."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.core.printer_capabilities import CapabilityName
from app.core.tag_identity import normalize_tag_format, normalize_tag_uid
from app.models.material_system import TOPOLOGY_EVIDENCE_FRESHNESS
from app.schemas.helper_report import HelperReport, known_members, known_value_or
from app.schemas.printer_connection_observation import PrinterIdentityEvidence


class PhysicalPrinterMergeRequest(BaseModel):
    target_id: int = Field(gt=0)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class PhysicalPrinterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    printer_id: int | None = Field(default=None, ge=1)
    printer_profile_ids: list[int] = Field(default_factory=list, max_length=64)
    request_id: UUID | None = None
    material_system: MaterialSystemCreate | None = None
    connection: PrinterSetupConnection | None = None

    model_config = {"str_strip_whitespace": True}

    @field_validator("printer_profile_ids")
    @classmethod
    def unique_profile_ids(cls, value: list[int]) -> list[int]:
        if any(profile_id < 1 for profile_id in value):
            raise ValueError("printer_profile_ids must contain positive integers")
        if len(value) != len(set(value)):
            raise ValueError("printer_profile_ids must be unique")
        return value


class PhysicalPrinterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    printer_id: int | None = Field(default=None, ge=1)

    model_config = {"str_strip_whitespace": True}


class PhysicalPrinterConfigurationsUpdate(BaseModel):
    printer_profile_ids: list[int] = Field(default_factory=list, max_length=64)

    @field_validator("printer_profile_ids")
    @classmethod
    def unique_profile_ids(cls, value: list[int]) -> list[int]:
        if any(profile_id < 1 for profile_id in value):
            raise ValueError("printer_profile_ids must contain positive integers")
        if len(value) != len(set(value)):
            raise ValueError("printer_profile_ids must be unique")
        return value


class MaterialSlotCreate(BaseModel):
    provider_index: int = Field(ge=0, le=1023)
    label: str | None = Field(default=None, max_length=100)
    kind: str = Field(default="slot", min_length=1, max_length=50)

    model_config = {"str_strip_whitespace": True}


class MaterialSystemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="direct_feed", min_length=1, max_length=50)
    provider: str = Field(default="manual", min_length=1, max_length=50)
    capabilities: list[CapabilityName] = Field(default_factory=list)
    slot_count: int | None = Field(default=None, ge=1, le=256)
    slots: list[MaterialSlotCreate] = Field(default_factory=list, max_length=257)

    model_config = {"str_strip_whitespace": True}

    @field_validator("capabilities")
    @classmethod
    def unique_capabilities(cls, value: list[CapabilityName]) -> list[CapabilityName]:
        if len(value) != len(set(value)):
            raise ValueError("capabilities must be unique")
        return value

    @model_validator(mode="after")
    def unique_slot_indices(self) -> "MaterialSystemCreate":
        indices = [slot.provider_index for slot in self.slots]
        if len(indices) != len(set(indices)):
            raise ValueError("slot provider_index values must be unique within a system")
        if self.slots and self.slot_count is not None and set(indices) != set(range(self.slot_count)):
            raise ValueError("slot_count must describe exactly the explicit slot indices")
        return self


class MaterialSystemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slot_count: int | None = Field(default=None, ge=1, le=256)
    kind: str | None = Field(default=None, min_length=1, max_length=50)
    provider: str | None = Field(default=None, min_length=1, max_length=50)
    slots: list[MaterialSlotCreate] | None = Field(default=None, min_length=1, max_length=257)
    expected_slots: list[MaterialSlotAssignmentExpectation] | None = Field(default=None, max_length=257)

    model_config = {"str_strip_whitespace": True}

    @model_validator(mode="after")
    def explicit_topology(self) -> "MaterialSystemUpdate":
        if self.slots is not None:
            indices = [slot.provider_index for slot in self.slots]
            if len(indices) != len(set(indices)) or self.expected_slots is None:
                raise ValueError("explicit topology requires unique indices and slot expectations")
            if self.slot_count is not None:
                raise ValueError("use explicit slots or slot_count, not both")
        elif self.kind is not None or self.provider is not None:
            raise ValueError("changing topology kind or provider requires explicit slots")
        return self


class PrinterSetupConnection(BaseModel):
    """Opaque evidence from a local client; never a LAN address or credential."""

    source_instance_id: str = Field(min_length=16, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")
    connection_ref: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    origin: Literal["orca_profile", "local_manual"]
    provider: str = Field(min_length=1, max_length=50, pattern=r"^[a-z][a-z0-9_]*$")
    endpoint_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    # The address alone; sent by clients that saw `accepts_host_token` in the
    # setup context.
    host_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    device_identity: PrinterIdentityEvidence | None = None
    # Signed with the workshop's key; sent by clients that got that key.
    shared_identity: PrinterIdentityEvidence | None = None

    model_config = {"extra": "forbid"}


class PhysicalPrinterConnectionSetup(BaseModel):
    connection: PrinterSetupConnection | None = None
    material_system: MaterialSystemCreate | None = None
    material_system_update: MaterialSystemUpdate | None = None
    material_system_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def target_existing_topology(self) -> "PhysicalPrinterConnectionSetup":
        if self.material_system_update is not None and (
            self.material_system_id is None or self.material_system is not None
        ):
            raise ValueError("topology update requires one existing material system")
        return self


class MaterialSlotAssignmentExpectation(BaseModel):
    material_slot_id: int = Field(ge=1)
    expected_revision: int = Field(ge=0)
    expected_spool_id: int | None = Field(ge=1)


class MaterialSlotAssignmentUpdate(BaseModel):
    expected_revision: int = Field(ge=0)
    expected_spool_id: int | None = Field(ge=1)
    preset_id: int | None = Field(default=None, ge=1)
    spool_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def require_assignment_field(self) -> "MaterialSlotAssignmentUpdate":
        if not {"preset_id", "spool_id"}.intersection(self.model_fields_set):
            raise ValueError("preset_id or spool_id must be provided")
        return self


class MaterialSystemAssignmentsClearRequest(BaseModel):
    slots: list[MaterialSlotAssignmentExpectation] = Field(max_length=257)

    @model_validator(mode="after")
    def require_unique_slot_ids(self) -> "MaterialSystemAssignmentsClearRequest":
        slot_ids = [item.material_slot_id for item in self.slots]
        if len(slot_ids) != len(set(slot_ids)):
            raise ValueError("material_slot_id values must be unique")
        return self


class PhysicalPrinterConnectorCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=50)
    transport: str = Field(min_length=1, max_length=50)
    material_system_id: int | None = Field(default=None, ge=1)
    capabilities: list[CapabilityName] = Field(default_factory=list)

    model_config = {"str_strip_whitespace": True}

    @field_validator("capabilities")
    @classmethod
    def unique_capabilities(cls, value: list[CapabilityName]) -> list[CapabilityName]:
        if len(value) != len(set(value)):
            raise ValueError("capabilities must be unique")
        return value


class LegacySlotProjectionResponse(BaseModel):
    gate_state_id: int
    preset_id: int | None
    spool_id: int | None
    source: str
    source_ts: datetime
    is_active: bool
    hh_material: str | None
    hh_color_hex: str | None
    hh_status: int | None
    updated_at: datetime


class MaterialSlotObservationResponse(BaseModel):
    source: str
    observed_at: datetime
    received_at: datetime
    present: bool | None
    active_feed: bool | None
    spool_id: int | None = None
    spool_identity_known: bool = False
    tag_uid: str | None = None
    tag_technology: Literal["unknown", "nfc", "uhf_rfid"] | None = None
    tag_format: str | None = None
    tag_match_status: Literal["matched", "unlinked", "conflict"] | None = None
    material: str | None
    material_name: str | None = None
    color_hex: str | None
    color_hexes: list[str] | None = None
    remaining_percent: int | None
    remaining_grams: int | None

    model_config = {"from_attributes": True}


def _slot_observation_response(
    observation: Any, bambu_tag_spools: dict[int, int | None],
) -> MaterialSlotObservationResponse:
    response = MaterialSlotObservationResponse.model_validate(observation)
    if observation.id not in bambu_tag_spools:
        return response

    # Bambu reports tag identifiers, not inventory IDs. A saved match is
    # derived from the tag. An unlinked observation still has any independently
    # observed inventory fact, and an explicit saved conflict must be preserved.
    provider_identity_known = response.spool_identity_known and response.tag_match_status != "matched"
    provider_spool_id = response.spool_id if provider_identity_known else None
    linked_spool_id = bambu_tag_spools[observation.id]
    if linked_spool_id is None:
        response.tag_match_status = "unlinked"
        response.spool_id = provider_spool_id
        response.spool_identity_known = provider_identity_known
    elif response.tag_match_status == "conflict" or (
        provider_spool_id is not None and provider_spool_id != linked_spool_id
    ):
        response.tag_match_status = "conflict"
        response.spool_id = None
        response.spool_identity_known = False
    else:
        response.tag_match_status = "matched"
        response.spool_id = linked_spool_id
        response.spool_identity_known = True
    return response


MaterialSlotConflictField = Literal[
    "present",
    "active_feed",
    "spool_id",
    "tag_uid",
    "tag_technology",
    "tag_format",
    "material",
    "color_hex",
    "remaining_percent",
    "remaining_grams",
]


class MaterialSlotSourceConflictResponse(BaseModel):
    code: Literal["sources_disagree"] = "sources_disagree"
    fields: list[MaterialSlotConflictField]
    sources: list[str]


_COMPARABLE_SLOT_OBSERVATION_FIELDS: tuple[MaterialSlotConflictField, ...] = (
    "present",
    "active_feed",
    "spool_id",
    "tag_uid",
    "tag_technology",
    "tag_format",
    "material",
    "color_hex",
    "remaining_percent",
    "remaining_grams",
)


def _utc_datetime(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _fresh_active_slot_observations(slot: Any) -> list[Any]:
    now = datetime.now(timezone.utc)
    observations = [
        observation
        for observation in slot.observations
        if observation.connector.active
        and now - _utc_datetime(observation.received_at) <= TOPOLOGY_EVIDENCE_FRESHNESS
    ]
    return sorted(
        observations,
        key=lambda observation: (
            observation.source,
            observation.connector.provider,
            observation.connector.transport,
            observation.connector.id,
            observation.id,
        ),
    )


def _slot_source_conflict(
    observations: list[Any],
) -> MaterialSlotSourceConflictResponse | None:
    if len(observations) < 2:
        return None
    fields: list[MaterialSlotConflictField] = []
    sources: set[str] = set()
    for field_name in _COMPARABLE_SLOT_OBSERVATION_FIELDS:
        comparable = [
            (
                observation.source,
                _normalized_observation_fact(field_name, getattr(observation, field_name)),
            )
            for observation in observations
            if getattr(observation, field_name) is not None
        ]
        if len({value for _, value in comparable}) < 2:
            continue
        fields.append(field_name)
        sources.update(source for source, _ in comparable)
    if not fields:
        return None
    return MaterialSlotSourceConflictResponse(fields=fields, sources=sorted(sources))


def _normalized_observation_fact(field_name: str, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip()
    if field_name == "color_hex":
        return normalized.removeprefix("#").upper()
    if field_name in {"material", "tag_technology", "tag_format"}:
        return normalized.casefold()
    if field_name == "tag_uid":
        return normalize_tag_uid(normalized)
    return normalized


class MaterialSlotAssignmentResponse(BaseModel):
    id: int
    preset_id: int | None
    spool_id: int | None
    source: str
    source_ts: datetime
    active: bool


class MaterialSlotResponse(BaseModel):
    id: int
    provider_index: int
    label: str | None
    kind: str
    active: bool
    user_visibility: Literal["auto", "shown", "hidden"] | None = None
    # A hidden slot stays visible while it holds something or the printer reports material.
    displayed: bool = True
    assignment_revision: int
    assignment: MaterialSlotAssignmentResponse | None = None
    observation: MaterialSlotObservationResponse | None = None
    observations: list[MaterialSlotObservationResponse] = Field(default_factory=list)
    source_conflict: MaterialSlotSourceConflictResponse | None = None
    legacy_projection: LegacySlotProjectionResponse | None = None

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def derive_displayed(self) -> "MaterialSlotResponse":
        if self.user_visibility != "hidden":
            self.displayed = True
            return self
        held = any(
            holder is not None and (holder.spool_id is not None or holder.preset_id is not None)
            for holder in (self.assignment, self.legacy_projection)
        )
        reported = any(
            item.present is True or bool(item.material)
            for item in [self.observation, *self.observations]
            if item is not None
        )
        self.displayed = held or reported
        return self


class MaterialSystemResponse(BaseModel):
    id: int
    name: str
    kind: str
    provider: str
    capabilities: list[str]
    active: bool
    declared_slot_count: int | None
    slots: list[MaterialSlotResponse]

    model_config = {"from_attributes": True}


class PhysicalPrinterConnectorResponse(BaseModel):
    id: int
    material_system_id: int | None
    provider: str
    transport: str
    source_instance_id: str | None
    capabilities: list[str]
    active: bool
    last_seen_at: datetime | None
    last_observation_at: datetime | None
    last_snapshot_sequence: int | None
    last_snapshot_source_instance_id: str | None
    topology_authority: bool
    last_topology_at: datetime | None
    status_observation: "PhysicalPrinterStatusObservationResponse | None" = None

    model_config = {"from_attributes": True}


class PhysicalPrinterStatusObservationResponse(BaseModel):
    source: str
    observed_at: datetime
    received_at: datetime
    state: str
    progress_percent: int | None
    remaining_seconds: int | None
    current_layer: int | None
    total_layers: int | None
    job_name: str | None
    nozzle_temperature: float | None
    nozzle_target_temperature: float | None
    bed_temperature: float | None
    bed_target_temperature: float | None
    chamber_temperature: float | None
    wifi_signal: str | None
    error_code: str | None
    spoolman_connected: bool | None = None

    model_config = {"from_attributes": True}


class DuplicatePrinterPair(BaseModel):
    """Two cards that recorded the same prints at the same time."""

    printer_ids: list[int]
    shared_prints: int


class DifferentPrinters(BaseModel):
    """The person's answer that two cards are two machines."""

    printer_ids: list[int] = Field(min_length=2, max_length=2)

    @field_validator("printer_ids")
    @classmethod
    def two_cards(cls, value: list[int]) -> list[int]:
        if value[0] == value[1]:
            raise ValueError("two different cards are required")
        return value


class PhysicalPrinterSuggestion(BaseModel):
    id: int
    name: str
    catalog_printer_name: str | None
    profile_names: list[str]
    created_at: datetime
    same_model_printer_ids: list[int]


class PrinterSuggestionChoice(BaseModel):
    id: int = Field(ge=1)
    action: Literal["confirm", "dismiss"]


class PrinterSuggestionsResolve(BaseModel):
    """What a person decided about several printers seen in OrcaSlicer, in one go."""

    items: list[PrinterSuggestionChoice] = Field(min_length=1, max_length=100)


class PrinterSuggestionOutcome(BaseModel):
    id: int
    status: Literal["confirmed", "dismissed", "not_found"]


class ContactChannelResponse(BaseModel):
    kind: Literal["native_spoolman", "connector"]
    source: str
    connector_id: int | None = None
    material_system_id: int | None = None
    last_contact_at: datetime | None
    state: Literal[
        "not_configured", "live", "executor_only", "silent", "unknown", "needs_action"
    ]
    basis: str


class PrinterUsageSetupResponse(BaseModel):
    """What the account still lacks before its printers deduct filament by themselves."""

    has_spools: bool
    # Printer id -> when a printer report last reached the spool ledger.
    last_usage_at: dict[int, datetime]


class PhysicalPrinterResponse(BaseModel):
    id: int
    logical_id: str
    printer_id: int | None
    name: str
    printer_profile_ids: list[int]
    material_systems: list[MaterialSystemResponse]
    connectors: list[PhysicalPrinterConnectorResponse]
    has_api_key: bool
    printer_hostname: str | None
    reports_feed: bool
    last_seen_at: datetime | None
    confirmed: bool
    contact_channels: list[ContactChannelResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    # False for another workshop member's printer: the viewer works on it as
    # its owner but cannot remove it or see its connection.
    is_mine: bool = True
    owner_name: str | None = None

    @classmethod
    def from_model(
        cls, printer: Any, native_lease: bool | None = None,
        *, bambu_tag_spools: dict[int, int | None] | None = None,
        viewer_id: int | None = None, owner_name: str | None = None,
    ) -> "PhysicalPrinterResponse":
        from app.services.contact_status_service import build_contact_channels

        systems = sorted(printer.material_systems, key=lambda system: system.id)
        mine = viewer_id is None or printer.user_id == viewer_id
        return cls(
            id=printer.id,
            logical_id=printer.logical_id,
            printer_id=printer.printer_id,
            name=printer.name,
            is_mine=mine,
            owner_name=None if mine else owner_name,
            has_api_key=mine and printer.api_key is not None,
            # The printer's address stays with the owner; the connectors carry
            # no keys or addresses, only what the printer reports.
            printer_hostname=printer.printer_hostname if mine else None,
            reports_feed=printer.reports_feed,
            last_seen_at=printer.last_seen_at,
            confirmed=printer.confirmed_at is not None,
            contact_channels=build_contact_channels(
                printer,
                native_lease,
                next((s.id for s in systems if s.provider in ("happy_hare", "legacy")), None),
            ),
            printer_profile_ids=sorted(link.printer_profile_id for link in printer.profile_links),
            material_systems=[
                cls._material_system_response(system, bambu_tag_spools or {}) for system in systems
            ],
            connectors=[
                PhysicalPrinterConnectorResponse.model_validate(connector)
                for connector in sorted(printer.connectors, key=lambda item: item.id)
            ],
            created_at=printer.created_at,
            updated_at=printer.updated_at,
        )

    @staticmethod
    def _material_system_response(
        system: Any, bambu_tag_spools: dict[int, int | None],
    ) -> MaterialSystemResponse:
        slots = []
        for slot in sorted(system.slots, key=lambda item: (item.provider_index, item.id)):
            state = slot.legacy_gate_state
            projection = None
            if state is not None:
                projection = LegacySlotProjectionResponse(
                    gate_state_id=state.id,
                    preset_id=state.preset_id,
                    spool_id=state.spool_id,
                    source=state.source.value
                    if hasattr(state.source, "value")
                    else str(state.source),
                    source_ts=state.source_ts,
                    is_active=state.is_active,
                    hh_material=state.hh_material,
                    hh_color_hex=state.hh_color_hex,
                    hh_status=state.hh_status,
                    updated_at=state.updated_at,
                )
            assignment = None
            if slot.assignment is not None:
                assignment = MaterialSlotAssignmentResponse.model_validate(
                    slot.assignment, from_attributes=True
                )
            observations = [
                _slot_observation_response(observation, bambu_tag_spools)
                for observation in _fresh_active_slot_observations(slot)
            ]
            current = slot.observation
            slots.append(
                MaterialSlotResponse(
                    id=slot.id,
                    provider_index=slot.provider_index,
                    label=slot.label,
                    kind=slot.kind,
                    active=slot.active,
                    assignment_revision=slot.assignment_revision,
                    user_visibility=slot.user_visibility,
                    assignment=assignment,
                    observation=(
                        _slot_observation_response(current, bambu_tag_spools)
                        if current is not None else None
                    ),
                    observations=observations,
                    source_conflict=_slot_source_conflict(observations),
                    legacy_projection=projection,
                )
            )
        return MaterialSystemResponse(
            id=system.id,
            name=system.name,
            kind=system.kind,
            provider=system.provider,
            capabilities=list(system.capabilities),
            active=system.active,
            declared_slot_count=system.declared_slot_count,
            slots=slots,
        )


class PhysicalPrinterFeedResponse(BaseModel):
    items: list[PhysicalPrinterResponse]
    next_cursor: str | None = None
    has_more: bool
    total: int


PrinterBridgeState = Literal[
    "unknown",
    "idle",
    "preparing",
    "printing",
    "paused",
    # Waiting for the person at the printer's screen, in a job or before it.
    "attention",
    "finished",
    "failed",
]


class PrinterBridgeStatusSnapshot(HelperReport):
    # A state named by a newer helper is shown as unknown, not refused.
    state: Annotated[
        PrinterBridgeState,
        known_value_or(get_args(PrinterBridgeState), "unknown", "PrinterBridgeStatusSnapshot.state"),
    ] = "unknown"
    progress_percent: int | None = Field(default=None, ge=0, le=100)
    remaining_seconds: int | None = Field(default=None, ge=0, le=2_592_000)
    current_layer: int | None = Field(default=None, ge=0, le=10_000_000)
    total_layers: int | None = Field(default=None, ge=0, le=10_000_000)
    job_name: str | None = Field(default=None, max_length=300)
    nozzle_temperature: float | None = Field(default=None, ge=-100, le=600)
    nozzle_target_temperature: float | None = Field(default=None, ge=-100, le=600)
    bed_temperature: float | None = Field(default=None, ge=-100, le=250)
    bed_target_temperature: float | None = Field(default=None, ge=-100, le=250)
    chamber_temperature: float | None = Field(default=None, ge=-100, le=150)
    wifi_signal: str | None = Field(default=None, max_length=32)
    error_code: str | None = Field(default=None, max_length=80)
    # Klipper only: whether Moonraker reaches FilamentHub through the
    # [spoolman] section that points to it. None when that section points
    # elsewhere or the printer cannot say; usage is not counted while False.
    spoolman_connected: bool | None = None

    model_config = {"str_strip_whitespace": True}


class PrinterBridgeSlotSnapshot(HelperReport):
    provider_index: int = Field(ge=0, le=1023)
    label: str | None = Field(default=None, max_length=100)
    kind: str = Field(default="slot", min_length=1, max_length=50)
    present: bool | None = None
    active_feed: bool | None = None
    spool_id: int | None = Field(default=None, ge=1)
    spool_identity_known: bool = False
    tag_uid: str | None = Field(default=None, min_length=1, max_length=128)
    tag_technology: Annotated[
        Literal["unknown", "nfc", "uhf_rfid"] | None,
        known_value_or(("unknown", "nfc", "uhf_rfid"), "unknown", "PrinterBridgeSlotSnapshot.tag_technology"),
    ] = None
    tag_format: str | None = Field(default=None, max_length=32)
    material: str | None = Field(default=None, max_length=80)
    # The printer's own name for the material ("PLA Matte"); display only.
    material_name: str | None = Field(default=None, max_length=80)
    color_hex: str | None = Field(default=None, pattern=r"^[0-9A-Fa-f]{6}$")
    # Every colour of a spool of several, in order; display only.
    color_hexes: list[Annotated[str, StringConstraints(pattern=r"^[0-9A-Fa-f]{6}$")]] | None = Field(
        default=None, min_length=2, max_length=8,
    )
    remaining_percent: int | None = Field(default=None, ge=0, le=100)
    remaining_grams: int | None = Field(default=None, ge=0, le=100_000)

    @field_validator("tag_uid")
    @classmethod
    def normalize_uid(cls, value: str | None) -> str | None:
        return normalize_tag_uid(value) if value is not None else None

    @field_validator("tag_format")
    @classmethod
    def normalize_format(cls, value: str | None) -> str | None:
        return normalize_tag_format(value)

    @model_validator(mode="after")
    def tag_metadata_requires_uid(self) -> "PrinterBridgeSlotSnapshot":
        if self.tag_uid is None and (self.tag_technology is not None or self.tag_format is not None):
            raise ValueError("tag metadata requires tag_uid")
        if self.tag_uid is not None and self.tag_technology is None:
            self.tag_technology = "unknown"
        return self

    model_config = {"str_strip_whitespace": True}


class PrinterBridgeSnapshotRequest(HelperReport):
    device_identity: PrinterIdentityEvidence | None = None
    shared_identity: PrinterIdentityEvidence | None = None
    material_system_id: int = Field(ge=1)
    provider: str = Field(min_length=1, max_length=50)
    transport: Literal["orca_plugin_lan", "edge_agent"]
    source_instance_id: str = Field(min_length=16, max_length=100)
    capabilities: Annotated[
        list[CapabilityName] | None,
        known_members(get_args(CapabilityName), "PrinterBridgeSnapshotRequest.capabilities"),
    ] = Field(default=None, max_length=16)
    sequence: int | None = Field(default=None, ge=1, le=9_223_372_036_854_775_807)
    observed_at: datetime
    printer: PrinterBridgeStatusSnapshot | None = None
    slots: list[PrinterBridgeSlotSnapshot] = Field(default_factory=list, max_length=257)
    slot_topology_complete: bool = False
    inventory_key_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def unique_slot_indices(self) -> "PrinterBridgeSnapshotRequest":
        indices = [slot.provider_index for slot in self.slots]
        if len(indices) != len(set(indices)):
            raise ValueError("slot provider_index values must be unique within a snapshot")
        if self.printer is None and not self.slots:
            raise ValueError("a bridge snapshot must contain printer or slot facts")
        return self

    @field_validator("capabilities")
    @classmethod
    def unique_snapshot_capabilities(
        cls, value: list[CapabilityName] | None
    ) -> list[CapabilityName] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("capabilities must be unique")
        return value


class PrinterBridgeSnapshotResponse(BaseModel):
    accepted: bool
    stale: bool
    connector_id: int
    material_system_id: int
    slots_seen: int
    # Set on a stale answer so a helper can move its sequence past the server's.
    last_sequence: int | None = None
