"""Public contract for provider-neutral production print history."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.print_job import PrintJobStatus
from app.schemas.base import BaseModel as NumericModel
from app.schemas.spool import SpoolResponse


class PrintJobMaterialCreate(BaseModel):
    spool_id: int = Field(..., ge=1)
    material_line_key: str | None = Field(None, max_length=160)
    tool_index: int | None = Field(None, ge=0, le=1023)
    planned_weight_g: float | None = Field(None, gt=0, le=1_000_000)


class PrintJobCreate(BaseModel):
    idempotency_key: str = Field(..., min_length=8, max_length=128)
    title: str = Field(..., min_length=1, max_length=255)
    physical_printer_id: int = Field(..., ge=1)
    calculator_history_id: int | None = Field(None, ge=1)
    calculator_job_key: str | None = Field(None, max_length=160)
    orca_slice_report_id: int | None = Field(None, ge=1)
    estimated_duration_s: float | None = Field(None, ge=0, le=31_536_000)
    materials: list[PrintJobMaterialCreate] = Field(default_factory=list, max_length=64)

    model_config = {"str_strip_whitespace": True}

    @model_validator(mode="after")
    def validate_references(self) -> "PrintJobCreate":
        if self.calculator_job_key is not None and self.calculator_history_id is None:
            raise ValueError("calculator_job_key requires calculator_history_id")
        identities = [
            (item.spool_id, item.material_line_key, item.tool_index) for item in self.materials
        ]
        if len(identities) != len(set(identities)):
            raise ValueError("materials must contain unique spool/line/tool combinations")
        return self


class PrintJobTransitionCreate(BaseModel):
    idempotency_key: str = Field(..., min_length=8, max_length=128)
    status: PrintJobStatus
    note: str | None = Field(None, max_length=500)

    model_config = {"str_strip_whitespace": True}


class PrintJobChargeCreate(NumericModel):
    """Which spool took filament the printer could not charge, and how much."""

    idempotency_key: str = Field(..., min_length=8, max_length=128)
    # The issue of the print this answers.
    reason: str = Field(..., pattern=r"^[a-z][a-z0-9_]{0,47}$")
    slot_index: int | None = Field(None, ge=0, le=1023)
    spool_id: int = Field(..., ge=1, le=2_147_483_647)
    weight_g: float = Field(..., gt=0, le=100_000)

    model_config = {"str_strip_whitespace": True}


class PrintJobMaterialResponse(BaseModel):
    id: int
    spool_id: int | None
    material_line_key: str | None
    tool_index: int | None
    planned_weight_g: float | None
    spool_name: str
    filament_name: str | None
    material_type: str | None
    color_hex: str | None


class PrintJobEventResponse(BaseModel):
    id: int
    status: PrintJobStatus
    source: str
    note: str | None
    occurred_at: datetime
    received_at: datetime


class PrintJobUsageSegmentItemResponse(BaseModel):
    slot_index: int
    tool_index: int | None
    spool_id: int | None
    evidence: Literal["route_proof", "current_assignment"]
    confirmed_weight_g: float
    estimated_weight_g: float = 0.0
    unreconciled_weight_g: float = 0.0


class PrintJobUsageSegmentResponse(BaseModel):
    contract_version: Literal[1, 2]
    event_id: str
    segment_sequence: int | None
    event_type: Literal["checkpoint", "terminal"]
    reasons: list[str]
    observed_at: datetime
    recorded_at: datetime
    items: list[PrintJobUsageSegmentItemResponse]


class PrintJobUsageIssueResponse(BaseModel):
    """Why the reporter could not count the job, or one slot of it."""

    reason: str
    slot_index: int | None = None
    # The filament that went uncharged for this reason, when it is known.
    used_length_mm: float | None = None
    used_weight_g: float | None = None
    # The length as grams of an ordinary filament, where no weight is known.
    estimated_weight_g: float | None = None


class PrintJobResponse(BaseModel):
    id: int
    logical_id: str
    physical_printer_id: int | None
    printer_name: str | None
    calculator_history_id: int | None
    calculation_title: str | None
    calculator_job_key: str | None
    orca_slice_report_id: int | None
    file_name: str | None
    title: str
    status: PrintJobStatus
    source: str
    estimated_duration_s: float | None
    actual_duration_s: float | None
    confirmed_consumption_g: float
    estimated_consumption_g: float = 0.0
    unreconciled_consumption_g: float = 0.0
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime
    materials: list[PrintJobMaterialResponse]
    events: list[PrintJobEventResponse]
    usage_segments: list[PrintJobUsageSegmentResponse]
    usage_issues: list[PrintJobUsageIssueResponse] = Field(default_factory=list)
    # The printer's reports stopped while the job was still running: its
    # status and consumption are whatever was last heard, not the outcome.
    tracking_interrupted: bool = False
    # Nobody will report how it ended any more: the printer has gone on to
    # other prints, or has been silent for too long. Its owner can still say.
    outcome_unknown: bool = False


class PrintJobListResponse(BaseModel):
    items: list[PrintJobResponse]
    total: int


class PrintJobChargeOption(BaseModel):
    """A spool the print may have used."""

    spool: SpoolResponse
    # Where it is now, when it is in a printer.
    printer_name: str | None
    slot_index: int | None
    in_this_printer: bool
    in_this_slot: bool
    # What the print used, weighed as this spool's filament.
    weight_g: float | None
    # 0 when the spool was weighed after the print: its balance has it already.
    share_to_deduct: float


class PrintJobChargeOptionsResponse(BaseModel):
    items: list[PrintJobChargeOption]
    # How many of the first ones stand out from the rest.
    likely: int


class PrintJobChargeResponse(BaseModel):
    job: PrintJobResponse
    # Less than asked for when the balance had it already or did not have enough.
    deducted_weight_g: float
