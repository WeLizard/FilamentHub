"""Pydantic schemas for PrinterProfile."""

from datetime import datetime
from typing import Any

from pydantic import Field, computed_field

from app.schemas.base import BaseModel


class PrinterProfileBase(BaseModel):
    """Base schema for printer profiles."""

    name: str = Field(..., max_length=200)
    slug: str = Field(..., max_length=200)
    description: str | None = Field(None, max_length=10_000)
    printer_id: int | None = Field(None, ge=1)
    owner_user_id: int | None = Field(None, ge=1)
    is_official: bool = False
    active: bool = True
    source: str = "user"
    vendor: str | None = Field(None, max_length=100)
    external_id: str | None = Field(None, max_length=200)
    setting_id: str | None = Field(None, max_length=100)
    nozzle_diameters: list[float] | None = None
    printable_area: dict | list | None = None
    printable_height_mm: float | None = None
    default_print_profile_slug: str | None = Field(None, max_length=200)
    orcaslicer_settings: dict[str, Any] = Field(default_factory=dict)
    extra_metadata: dict[str, Any] | None = None
    start_gcode: str | None = None
    end_gcode: str | None = None
    notes: str | None = Field(None, max_length=10_000)


class PrinterProfileCreate(PrinterProfileBase):
    """Schema for creating printer profile."""

    pass


class PrinterProfileUpdate(BaseModel):
    """Schema for patching printer profile."""

    name: str | None = Field(None, max_length=200)
    slug: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=10_000)
    printer_id: int | None = Field(None, ge=1)
    owner_user_id: int | None = Field(None, ge=1)
    is_official: bool | None = None
    active: bool | None = None
    source: str | None = Field(None, max_length=50)
    vendor: str | None = Field(None, max_length=100)
    external_id: str | None = Field(None, max_length=200)
    setting_id: str | None = Field(None, max_length=100)
    nozzle_diameters: list[float] | None = None
    printable_area: dict | list | None = None
    printable_height_mm: float | None = None
    default_print_profile_slug: str | None = Field(None, max_length=200)
    orcaslicer_settings: dict[str, Any] | None = None
    extra_metadata: dict[str, Any] | None = None
    start_gcode: str | None = None
    end_gcode: str | None = None
    notes: str | None = Field(None, max_length=10_000)


class LinkedPrinter(BaseModel):
    """Catalog printer behind a profile, kept only to derive the flat fields."""

    slug: str | None = None
    name: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    source: str | None = None

    model_config = {"from_attributes": True}


class PrinterProfileResponse(PrinterProfileBase):
    """Schema for returning printer profile."""

    id: int
    created_at: datetime
    updated_at: datetime
    # Loaded from the ORM relationship and dropped from the payload: the catalog
    # facts are exposed as the flat printer_* fields below.
    printer: LinkedPrinter | None = Field(default=None, exclude=True)

    model_config = {
        "from_attributes": True,
        "populate_by_name": True,
    }

    @computed_field(return_type=str | None, alias="printer_slug")
    def printer_slug(self) -> str | None:
        return self.printer.slug if self.printer else None

    @computed_field(return_type=str | None, alias="printer_name")
    def printer_name(self) -> str | None:
        return self.printer.name if self.printer else None

    @computed_field(return_type=str | None, alias="orca_printer_model")
    def orca_printer_model(self) -> str | None:
        """Exact Orca machine identity; ``printer_model`` remains short model."""
        return self.printer.name if self.printer and self.printer.source == "system" else None

    @computed_field(return_type=str | None, alias="printer_manufacturer")
    def printer_manufacturer(self) -> str | None:
        return self.printer.manufacturer if self.printer else None

    @computed_field(return_type=str | None, alias="printer_model")
    def printer_model(self) -> str | None:
        """Short catalog display label, never an Orca machine identity."""
        return self.printer.model if self.printer else None


class PrinterProfileListResponse(BaseModel):
    """Paginated printer profiles response."""

    items: list[PrinterProfileResponse]
    total: int
    page: int
    size: int
    pages: int
