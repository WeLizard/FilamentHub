"""Provider-neutral printer usage evidence accepted by bridge transports."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.helper_report import HelperReport, known_members

# Why a usage event was cut where it was. A reason a newer helper names is
# left out, not refused.
UsageCheckpointReason = Literal[
    "periodic",
    "tool_change",
    "slot_change",
    "spool_change",
    "filament_change",
    "paused",
    "disconnect",
    "shutdown",
    "terminal",
]


class PrinterUsageItem(HelperReport):
    slot_index: int = Field(ge=0, le=1023)
    tool_index: int | None = Field(default=None, ge=0, le=1023)
    spool_id: int = Field(ge=1)
    usage_route_proof: str | None = Field(default=None, min_length=1, max_length=128)
    evidence: Literal["route_proof", "current_assignment"] | None = None
    used_length_mm: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    used_weight_g: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    usage_started_at: datetime | None = None
    usage_ended_at: datetime | None = None
    # Where in the print this amount was used, so that two helpers following one
    # printer are charged once for the same filament. ``print_mm`` is the length
    # the job had used, ``print_share`` its share of the job's estimate,
    # ``slot_share`` the same for the slot alone, by layers, ``slot_progress`` by
    # the printer's percentage, and ``slot_left_g`` minus the grams left in the
    # slot. All of them only grow while a job is printed.
    position_axis: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,31}$")
    position_from: float | None = Field(default=None, allow_inf_nan=False)
    position_to: float | None = Field(default=None, allow_inf_nan=False)
    consumption_kind: Literal["measured", "estimated"] | None = None
    # Where an estimated amount came from: "slicer_gcode", "slicer_3mf",
    # "slicer_progress", "ams_remaining" or "printer_job_file" (the G-code the
    # printer kept) today. A newer helper may name another; the site then shows
    # the amount as estimated without the source.
    estimate_source: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,47}$")

    @model_validator(mode="after")
    def exactly_one_amount(self) -> "PrinterUsageItem":
        if (self.used_length_mm is None) == (self.used_weight_g is None):
            raise ValueError("exactly one usage amount is required")
        if (self.consumption_kind == "estimated") != (self.estimate_source is not None):
            raise ValueError("estimated consumption requires its source")
        if self.position_axis is None:
            if self.position_from is not None or self.position_to is not None:
                raise ValueError("a position requires its axis")
        elif self.position_from is None or self.position_to is None:
            raise ValueError("a position requires both of its ends")
        elif self.position_to <= self.position_from:
            raise ValueError("a position must end after it begins")
        return self


class PrinterUsageSkip(HelperReport):
    """Why a job, or one of its slots, could not be counted by the reporter."""

    # Reporters newer than the server may name a reason it has no text for;
    # the reason is shown generically then, and the report is still accepted.
    reason: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    slot_index: int | None = Field(default=None, ge=0, le=1023)
    # What it used all the same: the owner can charge it to a spool later.
    used_length_mm: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    used_weight_g: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class PrinterUsageEvent(HelperReport):
    contract_version: Literal[1, 2] = 1
    event_id: str = Field(min_length=1, max_length=128)
    job_id: str = Field(min_length=1, max_length=200)
    segment_sequence: int | None = Field(default=None, ge=1)
    event_type: Literal["checkpoint", "terminal"] = "terminal"
    reasons: Annotated[
        list[UsageCheckpointReason],
        known_members(UsageCheckpointReason.__args__, "PrinterUsageEvent.reasons"),
    ] = Field(default_factory=list, max_length=16)
    outcome: Literal["completed", "cancelled", "failed"] | None = None
    file_name: str | None = Field(default=None, max_length=500)
    started_at: datetime | None = None
    observed_at: datetime | None = None
    duration_s: float | None = Field(default=None, ge=0)
    items: list[PrinterUsageItem] = Field(default_factory=list, max_length=256)
    skipped: list[PrinterUsageSkip] = Field(default_factory=list, max_length=32)

    model_config = {"str_strip_whitespace": True}

    @model_validator(mode="after")
    def validate_event_shape(self) -> "PrinterUsageEvent":
        if self.contract_version == 2 and self.segment_sequence is None:
            raise ValueError("usage contract v2 requires segment_sequence")
        if self.event_type == "terminal" and self.outcome is None:
            raise ValueError("terminal usage event requires an outcome")
        if self.event_type == "checkpoint" and self.outcome is not None:
            raise ValueError("checkpoint usage event cannot have an outcome")
        if self.event_type == "checkpoint" and not self.items:
            raise ValueError("checkpoint usage event requires an amount")
        slot_indices = [item.slot_index for item in self.items]
        spool_ids = [item.spool_id for item in self.items]
        if len(slot_indices) != len(set(slot_indices)):
            raise ValueError("each slot may appear only once in a usage event")
        if len(spool_ids) != len(set(spool_ids)):
            raise ValueError("each spool may appear only once in a usage event")
        for item in self.items:
            expected_evidence = (
                "route_proof" if item.usage_route_proof is not None else "current_assignment"
            )
            if item.evidence is not None and item.evidence != expected_evidence:
                raise ValueError("usage evidence must match the submitted route proof")
        return self


class PrinterUsageEventResult(BaseModel):
    event_id: str
    deduplicated: bool
    consumed_weight_g: float
