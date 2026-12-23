"""HTTP contract owned by the native OctoPrint Bridge adapter."""

from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, Field, model_validator

from app.schemas.base import BaseModel
from app.schemas.helper_report import HelperReport
from app.schemas.printer_usage import PrinterUsageEvent, PrinterUsageItem


class OctoPrintPairingCodeResponse(BaseModel):
    pairing_code: str
    expires_at: datetime


class OctoPrintToolSlotMapping(BaseModel):
    tool_index: int = Field(ge=0, le=1023)
    slot_index: int = Field(ge=0, le=1023)


class OctoPrintBridgeRoutingState(BaseModel):
    mode: Literal["manual", "tools"]
    tool_slot_map: list[OctoPrintToolSlotMapping]
    revision: int = Field(ge=0)
    applied_revision: int | None = Field(default=None, ge=0)


class OctoPrintBridgeRoutingUpdateRequest(BaseModel):
    mode: Literal["manual", "tools"]
    tool_slot_map: list[OctoPrintToolSlotMapping] = Field(default_factory=list, max_length=256)
    expected_revision: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_mapping(self) -> "OctoPrintBridgeRoutingUpdateRequest":
        tool_indices = [item.tool_index for item in self.tool_slot_map]
        if len(tool_indices) != len(set(tool_indices)):
            raise ValueError("each tool may be mapped only once")
        if self.mode == "tools" and not self.tool_slot_map:
            raise ValueError("tool routing requires at least one mapping")
        return self


class OctoPrintBridgeReportedSlot(BaseModel):
    slot_index: int = Field(ge=0, le=1023)
    source: Literal["manual_declaration", "tool_command", "device_observation", "legacy_unspecified"]
    reported_at: datetime


class OctoPrintBridgeStatusResponse(BaseModel):
    configured: bool
    paired: bool
    pairing_expires_at: datetime | None
    last_seen_at: datetime | None
    reported_slot: OctoPrintBridgeReportedSlot | None
    instance_id: str | None
    plugin_version: str | None
    octoprint_version: str | None
    routing: OctoPrintBridgeRoutingState


class OctoPrintBridgePairRequest(HelperReport):
    pairing_code: str = Field(min_length=8, max_length=32)
    instance_id: str = Field(min_length=1, max_length=200)
    plugin_version: str = Field(min_length=1, max_length=50)
    octoprint_version: str = Field(min_length=1, max_length=50)
    capabilities: list[str] = Field(default_factory=list, max_length=32)

    model_config = {"str_strip_whitespace": True}


class OctoPrintBridgePairResponse(BaseModel):
    bridge_token: str
    physical_printer_id: int
    material_system_id: int


class OctoPrintBridgeHeartbeatRequest(HelperReport):
    instance_id: str = Field(min_length=1, max_length=200)
    plugin_version: str = Field(min_length=1, max_length=50)
    octoprint_version: str = Field(min_length=1, max_length=50)
    capabilities: list[str] = Field(default_factory=list, max_length=32)
    reported_slot_index: int | None = Field(
        default=None,
        ge=0,
        le=1023,
        validation_alias=AliasChoices("reported_slot_index", "active_slot_index"),
    )
    reported_slot_source: Literal["manual_declaration", "tool_command"] | None = None
    routing_mode: Literal["manual", "tools"] | None = None
    tool_slot_map: list[OctoPrintToolSlotMapping] | None = Field(default=None, max_length=256)
    routing_revision: int | None = Field(default=None, ge=0)

    model_config = {"str_strip_whitespace": True}

    @model_validator(mode="after")
    def complete_routing_observation(self) -> "OctoPrintBridgeHeartbeatRequest":
        supplied = (
            self.routing_mode is not None,
            self.tool_slot_map is not None,
            self.routing_revision is not None,
        )
        if any(supplied) and not all(supplied):
            raise ValueError("routing mode, mapping and revision must be sent together")
        if self.tool_slot_map is not None:
            tool_indices = [item.tool_index for item in self.tool_slot_map]
            if len(tool_indices) != len(set(tool_indices)):
                raise ValueError("each tool may be mapped only once")
            if self.routing_mode == "tools" and not self.tool_slot_map:
                raise ValueError("tool routing requires at least one mapping")
        if self.reported_slot_index is None and self.reported_slot_source is not None:
            raise ValueError("reported slot source requires a slot index")
        if (
            self.reported_slot_source == "manual_declaration"
            and self.routing_mode == "tools"
        ):
            raise ValueError("manual declaration cannot report tool routing")
        if self.reported_slot_source == "tool_command" and self.routing_mode == "manual":
            raise ValueError("tool command cannot report manual routing")
        return self


class OctoPrintBridgeSpoolSnapshot(BaseModel):
    id: int
    filament_id: int | None
    name: str
    brand: str | None
    material_type: str | None
    color_hex: str | None
    remaining_weight_g: float
    initial_weight_g: float
    density_g_cm3: float
    diameter_mm: float


class OctoPrintBridgePresetSnapshot(BaseModel):
    id: int
    name: str


class OctoPrintBridgeSlotSnapshot(BaseModel):
    material_slot_id: int = Field(ge=1)
    index: int
    label: str | None
    kind: str
    assignment_revision: int = Field(ge=0)
    usage_route_proof: str | None = None
    spool: OctoPrintBridgeSpoolSnapshot | None
    preset: OctoPrintBridgePresetSnapshot | None


class OctoPrintBridgeSnapshotResponse(BaseModel):
    revision: str
    physical_printer_id: int
    material_system_id: int
    system_name: str
    system_kind: str
    slots: list[OctoPrintBridgeSlotSnapshot]


class OctoPrintBridgeSpoolLocation(BaseModel):
    material_slot_id: int = Field(ge=1)
    slot_index: int = Field(ge=0)
    slot_label: str | None
    system_name: str
    printer_name: str


class OctoPrintBridgeSpoolOption(BaseModel):
    id: int = Field(ge=1)
    name: str
    brand: str | None
    material_type: str | None
    color_hex: str | None
    remaining_weight_g: float = Field(ge=0)
    location: OctoPrintBridgeSpoolLocation | None


class OctoPrintBridgeSpoolOptionsResponse(BaseModel):
    items: list[OctoPrintBridgeSpoolOption]
    next_offset: int | None = Field(default=None, ge=0)


class OctoPrintBridgeSpoolAssignmentRequest(BaseModel):
    expected_revision: int = Field(ge=0)
    expected_spool_id: int | None = Field(ge=1)
    spool_id: int | None = Field(ge=1)


class OctoPrintBridgeUsageItem(PrinterUsageItem):
    """Backward-compatible name for the shared usage item contract."""

    model_config = {"extra": "ignore"}


class OctoPrintBridgeUsageRequest(PrinterUsageEvent):
    """Backward-compatible name for the shared usage event contract."""

    model_config = {"str_strip_whitespace": True, "extra": "ignore"}


class OctoPrintBridgeUsageResponse(BaseModel):
    accepted: bool
    deduplicated: bool
    consumed_weight_g: float
