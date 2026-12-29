"""Schemas for user spool (filament inventory) endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.schemas.base import BaseModel
from app.schemas.filament import FilamentVisualSettings
from app.schemas.spool_tag import SpoolTagCreateRequest

SpoolState = Literal["active", "shelf", "archived", "empty"]
SpoolSource = Literal[
    "manual",
    "qr",
    "catalog",
    "orca_import",
    "octoprint_spoolmanager",
    "csv_import",
]

SpoolImportSemanticField = Literal[
    "spool_name",
    "vendor",
    "material",
    "color_name",
    "color_hex",
    "serial_number",
    "initial_weight",
    "used_weight",
    "remaining_weight",
    "empty_spool_weight",
    "price",
    "currency",
    "note",
    "density",
    "diameter",
    "diameter_tolerance",
    "flow_rate_compensation",
    "nozzle_temperature",
    "bed_temperature",
    "enclosure_temperature",
    "nozzle_temperature_offset",
    "bed_temperature_offset",
    "enclosure_temperature_offset",
    "total_length",
    "used_length",
    "first_use",
    "last_use",
    "purchased_from",
    "purchased_on",
]
SpoolImportUnit = Literal["g", "kg", "mm", "m"]


class SpoolFilamentInfo(BaseModel):
    """Embedded filament info returned with a spool."""

    id: int
    name: str
    material_type: str
    color_name: str | None
    color_hex: str | None
    brand_name: str | None
    price_per_kg: float | None
    currency: str | None = None  # валюта бренда (для price_per_kg)
    required_nozzle_hrc: int | None = None
    qr_code: str | None = None
    # Every colour of the filament, so a spool is drawn like the catalog draws it.
    visual_settings: FilamentVisualSettings | None = None

    model_config = {"from_attributes": True}


class SpoolResponse(BaseModel):
    """Full spool representation."""

    id: int
    user_id: int
    filament_id: int | None
    preferred_preset_id: int | None = None
    compat_import_id: int | None = None
    empty_spool_weight_g: float | None = None
    filament: SpoolFilamentInfo | None
    initial_weight_g: float
    used_weight_g: float
    remaining_weight_g: float
    remaining_pct: float
    price: float | None
    currency: str | None
    state: str
    source: str
    lot_nr: str | None
    comment: str | None
    purchased_on: date | None = None
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    extra: dict | None
    collection_ids: list[int] = Field(default_factory=list)
    # Another workshop member's spool: whose it is. None on the person's own.
    owner_name: str | None = None

    model_config = {"from_attributes": True}


class SpoolStateCounts(BaseModel):
    active: int = 0
    shelf: int = 0
    archived: int = 0
    empty: int = 0


class SpoolFeedSummary(BaseModel):
    total: int
    state_counts: SpoolStateCounts
    available_remaining_weight_g: float | None = None


class SpoolFeedResponse(BaseModel):
    items: list[SpoolResponse]
    next_cursor: str | None = None
    summary: SpoolFeedSummary


class SpoolCreateFields(BaseModel):
    """Per-spool fields shared by single and batch creation."""

    filament_id: int | None = Field(default=None, ge=1)
    initial_weight_g: float = Field(..., gt=0, le=10_000)
    used_weight_g: float = Field(default=0.0, ge=0)
    empty_spool_weight_g: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    state: SpoolState = "shelf"
    source: SpoolSource = "manual"
    lot_nr: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=500)


class SpoolCreateRequest(SpoolCreateFields):
    """Create a new spool."""

    price: float | None = Field(default=None, ge=0)


class SpoolPresetCreateFields(SpoolCreateFields):
    base_preset_id: int | None = Field(default=None, ge=1)
    price: Decimal | None = Field(
        default=None, ge=0, max_digits=14, decimal_places=4, allow_inf_nan=False
    )


class SpoolBatchCreateRequest(SpoolPresetCreateFields):
    """Create several identical spools in one idempotent operation."""

    idempotency_key: str = Field(..., min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    quantity: int = Field(..., ge=1, le=100)
    price_mode: Literal["per_spool", "total"] = "per_spool"


class SpoolFromTagCreateRequest(SpoolPresetCreateFields):
    """Create a single spool and claim its tag, or return its existing spool."""

    tag: SpoolTagCreateRequest


class SpoolBatchResponse(BaseModel):
    spools: list[SpoolResponse]
    replayed: bool
    price_mode: Literal["per_spool", "total"]
    total_price: Decimal | None = None
    currency: str | None = None


class SpoolUpdateRequest(BaseModel):
    """Partial update of a spool."""

    filament_id: int | None = Field(default=None, ge=1)
    initial_weight_g: float | None = Field(default=None, gt=0, le=10_000)
    used_weight_g: float | None = Field(default=None, ge=0)
    expected_initial_weight_g: float | None = Field(default=None, gt=0, le=10_000)
    expected_used_weight_g: float | None = Field(default=None, ge=0)
    price: float | None = Field(default=None, ge=0)
    empty_spool_weight_g: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    state: SpoolState | None = None
    lot_nr: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=500)


class SpoolUseRequest(BaseModel):
    """Record filament usage (add to used_weight_g)."""

    delta_weight_g: float = Field(..., ge=1e-9, le=5_000)


class SpoolUsageEventResponse(BaseModel):
    """One recorded fact about a spool's consumption."""

    id: int
    event_type: str
    delta_weight_g: float | None
    remaining_weight_g: float | None
    device_name: str | None
    job_ref: str | None
    created_at: datetime
    # Что именно не сошлось: заявленный принтером вес, признак повтора,
    # результат замера, пометка об отмене.
    meta: dict | None = None
    # A workshop member who corrected someone else's spool; None for the owner.
    actor_name: str | None = None


class SpoolManagerFilamentMatch(BaseModel):
    """The one catalog filament an imported spool is."""

    id: int
    name: str
    brand_name: str
    material_type: str
    color_name: str | None = None
    color_hex: str | None = None


class SpoolCatalogPair(BaseModel):
    """Equal spools of one person, as they described them, beside a filament."""

    spool_ids: list[int]
    names: list[str]
    vendor: str | None
    material: str | None
    color_name: str | None
    color_hex: str | None
    filament: SpoolManagerFilamentMatch


class SpoolCatalogOffer(SpoolCatalogPair):
    """Unlinked spools and the filament they are."""

    certain: bool = Field(description="False when the spool says less than the catalog does")


class SpoolCatalogQuestion(SpoolCatalogPair):
    """Spools an import linked to a filament that contradicts their description."""

    better: SpoolManagerFilamentMatch | None = Field(
        description="The filament that does fit, when the catalog has it"
    )


class SpoolCatalogOffersResponse(BaseModel):
    items: list[SpoolCatalogOffer]
    spool_count: int
    questions: list[SpoolCatalogQuestion]


class SpoolCatalogLinkItem(BaseModel):
    filament_id: int = Field(gt=0)
    spool_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=1000)


class SpoolCatalogLinkRequest(BaseModel):
    items: list[SpoolCatalogLinkItem] = Field(min_length=1, max_length=1000)


class SpoolCatalogLinkResponse(BaseModel):
    linked_spool_ids: list[int]


class SpoolCatalogAnswerRequest(BaseModel):
    """The questioned link, and what the spools are linked to from now on."""

    spool_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=1000)
    linked_filament_id: int = Field(gt=0)
    filament_id: Annotated[int, Field(gt=0)] | None


class SpoolCatalogAnswerResponse(BaseModel):
    spool_ids: list[int]


class SpoolManagerPreviewRow(BaseModel):
    """Normalized preview of one OctoPrint SpoolManager CSV row."""

    row_number: int
    fingerprint: str
    status: Literal["ready", "already_imported", "invalid"]
    spool_name: str
    vendor: str | None = None
    material: str | None = None
    color_name: str | None = None
    color_hex: str | None = None
    serial_number: str | None = None
    initial_weight_g: float | None = None
    used_weight_g: float | None = None
    remaining_weight_g: float | None = None
    empty_spool_weight_g: float | None = None
    price: float | None = None
    currency: str | None = None
    suggested_filament: SpoolManagerFilamentMatch | None = None
    warnings: list[str] = Field(default_factory=list)


class SpoolManagerPreviewResponse(BaseModel):
    """Preview and validation summary for a SpoolManager CSV."""

    file_name: str
    file_sha256: str
    total_rows: int
    importable_rows: int
    matched_rows: int
    unmatched_rows: int
    duplicate_rows: int
    invalid_rows: int
    rows: list[SpoolManagerPreviewRow]


class SpoolManagerImportResponse(BaseModel):
    """Result of an explicitly confirmed SpoolManager CSV import."""

    created: int
    skipped_existing: int
    skipped_unselected: int
    invalid: int
    created_spool_ids: list[int]
    created_draft_ids: list[int] = Field(default_factory=list)


class SpoolImportColumnMapping(BaseModel):
    """User-confirmed mapping from safe semantic fields to CSV columns."""

    fields: dict[SpoolImportSemanticField, str] = Field(default_factory=dict)
    units: dict[SpoolImportSemanticField, SpoolImportUnit] = Field(default_factory=dict)


class SpoolImportPreviewResponse(SpoolManagerPreviewResponse):
    """Provider-neutral preview for a detected or manually mapped file."""

    detected_format: Literal["octoprint_spoolmanager_csv", "custom_csv"] | None
    detected_label: str | None = None
    mapping_required: bool = False
    available_columns: list[str] = Field(default_factory=list)
    sample_rows: list[dict[str, str]] = Field(default_factory=list)
    suggested_mapping: SpoolImportColumnMapping | None = None
    required_fields: list[SpoolImportSemanticField] = Field(default_factory=list)


class SpoolImportResponse(SpoolManagerImportResponse):
    """Result of a provider-neutral spool file import."""

    detected_format: Literal["octoprint_spoolmanager_csv", "custom_csv"]


class SpoolCollectionResponse(BaseModel):
    id: int
    name: str
    spool_count: int

    model_config = {"from_attributes": True}


class SpoolCollectionName(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    model_config = {"str_strip_whitespace": True}


class SpoolCollectionMembersUpdate(BaseModel):
    add: list[int] = Field(default_factory=list, max_length=500)
    remove: list[int] = Field(default_factory=list, max_length=500)


class SpoolGroupResponse(BaseModel):
    """Spools of one catalog material, counted as separate physical spools."""

    key: str
    spool_count: int
    state_counts: SpoolStateCounts
    # Known grams still on available (active/shelf) spools of this group.
    available_remaining_weight_g: float
    # Spools whose size is not known; their grams are not counted, never as 0.
    unknown_mass_count: int
    latest_spool: SpoolResponse


class SpoolGroupSummary(BaseModel):
    total: int
    group_count: int
    available_remaining_weight_g: float
    unknown_mass_count: int


class SpoolGroupFeedResponse(BaseModel):
    items: list[SpoolGroupResponse]
    next_cursor: str | None = None
    summary: SpoolGroupSummary
