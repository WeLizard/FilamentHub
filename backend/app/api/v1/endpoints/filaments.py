"""Filament endpoints."""

import logging
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from functools import reduce
from operator import add
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import get_current_user, get_current_verified_user
from app.core.errors import (
    ERR_BRAND_NOT_FOUND,
    ERR_CUSTOM_FILLER_VERIFIED_ONLY,
    ERR_CUSTOM_MATERIAL_FEATURE_VERIFIED_ONLY,
    ERR_FILAMENT_ALREADY_EXISTS,
    ERR_FILAMENT_HAS_CONTRIBUTIONS,
    ERR_FILAMENT_IMPORT_TITLE_FOR_CATALOG,
    ERR_FILAMENT_LINE_INVALID,
    ERR_FILAMENT_MERGE_BRAND_MISMATCH,
    ERR_FILAMENT_NOT_FOUND,
    ERR_NO_PERMISSION_DELETE_FILAMENT,
    ERR_NO_PERMISSION_EDIT_FILAMENT,
    ERR_NO_PERMISSION_MERGE_FILAMENT,
    raise_error,
)
from app.core.limiter import limiter
from app.core.utils import like_pattern
from app.db.session import get_db
from app.models.brand import Brand
from app.models.brand_territorial_grant import BrandTerritorialGrant, GrantStatus
from app.models.filament import Filament, FilamentAvailability
from app.models.filament_correction_request import FilamentCorrectionRequest
from app.models.filament_country_cell import FilamentCountryCell
from app.models.filament_line import FilamentLine
from app.models.filament_review import FilamentReview
from app.models.notification import Notification, NotificationType
from app.models.organization import (
    Organization,
    OrganizationBrandAccess,
    OrganizationMemberRole,
    OrganizationMembership,
)
from app.models.preset import Preset
from app.models.user import User, UserRole
from app.schemas.catalog_merge import (
    FilamentMergeCandidate,
    FilamentMergeCandidatesResponse,
    FilamentMergeRequest,
)
from app.schemas.filament import (
    KNOWN_ADDITIVES,
    KNOWN_FILLERS,
    KNOWN_PROPERTY_CLAIMS,
    CatalogBrandFamily,
    CatalogBrandGroup,
    FilamentColorVariant,
    FilamentCommonEditRequest,
    FilamentCommonEditRequestResponse,
    FilamentCreate,
    FilamentListResponse,
    FilamentResponse,
    FilamentTechnicalDataContract,
    FilamentUpdate,
    MaterialTypeGroup,
    TypicalMaterialValues,
    main_packaging_values,
    normalize_ral_code,
)
from app.services.brand_logo_assets import read_logo_display
from app.services.catalog_color_groups import (
    MULTICOLOR_COLOR_TYPES,
    FilamentColorGroup,
    resolve_color_group,
)
from app.services.catalog_duplicates import (
    comparable_name,
    same_filament_color,
    same_filament_kind,
)
from app.services.catalog_feature_search import resolve_catalog_feature_codes
from app.services.catalog_merge_service import (
    count_filament_contributions,
    ensure_filaments_mergeable,
    filament_summary,
    lock_filaments,
    merge_filaments,
    rank_merge_candidates,
)
from app.services.catalog_url_service import (
    choose_filament_slug,
    filament_public_path,
    find_filament_slug_holder,
    resolve_filament_identifier,
)
from app.services.country_market import apply_cell, cells_for, filament_cell_has_public_data
from app.services.filament_duplicate_service import (
    delete_reviews_for_filament,
    record_creation_candidates,
)
from app.services.filament_preset_summary import (
    bucket_by_kind,
    summaries_for,
    summary_query,
)
from app.services.material_reference_service import load_material_reference
from app.services.material_types import (
    BY_CODE,
    MATERIAL_TYPES,
    material_type_identity_key,
    resolve_material_type,
)
from app.services.territorial_access import (
    active_grants_for,
    can_create_for_brand,
    can_edit_filament_common,
    can_manage_filament_country,
    can_represent_brand,
)
from app.services.text_moderation import PublicTextGuard
from app.services.word_substitutes import expand_search, load_substitutes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/filaments", tags=["filaments"])

MERGE_CANDIDATE_POOL_LIMIT = 500

# PipSpool names physical spools using a wrapper such as
# "(#1) PLA MATT LAVENDER PURPLE - Polymaker - PipSpool". Such names belong
# to the person's inventory, not the shared product catalogue.
PIPSPOOL_SPOOL_TITLE = re.compile(
    r"^\s*\(#\d+\)\s+.+\s+-\s+.+\s+-\s+PipSpool\s*$",
    flags=re.IGNORECASE,
)


def _reject_imported_spool_title(name: str) -> None:
    if PIPSPOOL_SPOOL_TITLE.fullmatch(name):
        raise_error(400, ERR_FILAMENT_IMPORT_TITLE_FOR_CATALOG)


IDENTITY_SEARCH_MAX_TERMS = 8
IDENTITY_SEARCH_MAX_LENGTH = 256
IDENTITY_SEPARATOR = r"[\s,;:·/()\[\]{}_-]"

TECHNICAL_DATA_FACT_FIELDS = frozenset(
    {
        "density",
        "drying_required",
        "drying_temperature_c",
        "drying_duration_hours",
        "storage_temperature_min_c",
        "storage_temperature_max_c",
        "storage_relative_humidity_max_percent",
        "storage_relative_humidity_target_percent",
        "storage_airtight_required",
        "storage_desiccant_recommended",
        "storage_light_protection_required",
        "storage_after_opening_guidance",
        "unopened_shelf_life_months",
        "enclosure_requirement",
        "chamber_temperature_c",
        "bed_adhesives",
        "post_processing_chemicals",
        "recommended_nozzle_temp_min",
        "recommended_nozzle_temp_max",
        "recommended_bed_temp_min",
        "recommended_bed_temp_max",
        "required_nozzle_hrc",
        "spool_weight",
        "empty_spool_weight_g",
        "spool_outer_diameter_mm",
        "spool_width_mm",
        "spool_core_diameter_mm",
        "packaged_gross_weight_g",
        "packagings",
        "technical_properties",
    }
)
TECHNICAL_DATA_SOURCE_FIELDS = frozenset(
    {
        "technical_data_source_ref",
        "technical_data_version",
        "technical_data_effective_date",
    }
)
REPRESENTATIVE_ONLY_FILAMENT_FACTS = frozenset(
    {
        "density",
        "drying_required",
        "drying_temperature_c",
        "drying_duration_hours",
        "storage_temperature_min_c",
        "storage_temperature_max_c",
        "storage_relative_humidity_max_percent",
        "storage_relative_humidity_target_percent",
        "storage_airtight_required",
        "storage_desiccant_recommended",
        "storage_light_protection_required",
        "storage_after_opening_guidance",
        "unopened_shelf_life_months",
        "enclosure_requirement",
        "chamber_temperature_c",
        "bed_adhesives",
        "post_processing_chemicals",
        "spool_outer_diameter_mm",
        "spool_width_mm",
        "spool_core_diameter_mm",
        "packaged_gross_weight_g",
        "packagings",
        "technical_properties",
    }
    | TECHNICAL_DATA_SOURCE_FIELDS
)


async def _validate_handling_guidance(
    bed_adhesives: object,
    post_processing_chemicals: object,
    text_guard: PublicTextGuard,
    storage_after_opening_guidance: object = None,
) -> None:
    """Moderate free-form handling guidance before it reaches public catalogue pages."""
    for adhesive in bed_adhesives or []:
        await text_guard.check(str(adhesive), "bed_adhesive")

    for item in post_processing_chemicals or []:
        values = item.model_dump() if hasattr(item, "model_dump") else item
        if not isinstance(values, dict):
            continue
        for key in ("name", "purpose", "safety_note"):
            value = values.get(key)
            if not value:
                continue
            await text_guard.check(str(value), f"chemical_{key}")

    if storage_after_opening_guidance:
        await text_guard.check(str(storage_after_opening_guidance), "storage_after_opening_guidance")


def _validate_technical_data_update(
    filament: Filament,
    update_data: dict[str, object],
) -> None:
    if not TECHNICAL_DATA_FACT_FIELDS.intersection(update_data):
        return
    merged = {
        field: getattr(filament, field) for field in FilamentTechnicalDataContract.model_fields
    }
    merged.update(update_data)
    try:
        FilamentTechnicalDataContract.model_validate(merged)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


def _mark_technical_data_verified(
    payload: dict[str, object],
    current_user: User,
) -> None:
    payload["technical_data_last_verified_by"] = (
        "administrator" if current_user.role == UserRole.ADMIN else "manufacturer_representative"
    )
    payload["technical_data_last_verified_at"] = datetime.now(timezone.utc)


async def _active_brand_organization_members(
    db: AsyncSession,
    brand_id: int,
    *,
    organization_id: int | None = None,
    global_only: bool = False,
) -> set[int]:
    """Active people who may receive a catalogue correction for an organization."""
    query = (
        select(User.id)
        .join(
            OrganizationMembership,
            OrganizationMembership.user_id == User.id,
        )
        .join(
            Organization,
            Organization.id == OrganizationMembership.organization_id,
        )
        .join(
            BrandTerritorialGrant,
            BrandTerritorialGrant.organization_id == OrganizationMembership.organization_id,
        )
        .outerjoin(
            OrganizationBrandAccess,
            and_(
                OrganizationBrandAccess.membership_id == OrganizationMembership.id,
                OrganizationBrandAccess.brand_id == brand_id,
            ),
        )
        .where(
            BrandTerritorialGrant.brand_id == brand_id,
            BrandTerritorialGrant.status == GrantStatus.active,
            BrandTerritorialGrant.revoked_at.is_(None),
            Organization.active.is_(True),
            OrganizationMembership.active.is_(True),
            User.active.is_(True),
            or_(
                OrganizationMembership.role == OrganizationMemberRole.OWNER,
                OrganizationMembership.all_brands.is_(True),
                OrganizationBrandAccess.id.is_not(None),
            ),
        )
        .distinct()
    )
    if organization_id is not None:
        query = query.where(BrandTerritorialGrant.organization_id == organization_id)
    if global_only:
        query = query.where(BrandTerritorialGrant.country.is_(None))
    return set(await db.scalars(query))


async def _validate_material_features(
    visual_settings: object,
    additives: list[object] | None,
    property_claims: list[object] | None,
    brand: Brand | None,
    current_user: User,
    text_guard: PublicTextGuard,
) -> None:
    """Validate custom visual, composition and property codes as one contract."""
    custom_values: list[tuple[str, str]] = []
    has_custom_visual = False

    if visual_settings:
        effects = getattr(visual_settings, "effects", None) or []
        filler = getattr(visual_settings, "filler", None) or "none"
        for effect in dict.fromkeys([filler, *effects]):
            if effect != "none" and effect not in KNOWN_FILLERS:
                custom_values.append((effect, "visual_effect"))
                has_custom_visual = True

    for additive in additives or []:
        code = getattr(additive, "code", None)
        if code and code not in KNOWN_ADDITIVES:
            custom_values.append((code, "filament_additive"))

    for claim in property_claims or []:
        code = getattr(claim, "code", None)
        if code and code not in KNOWN_PROPERTY_CLAIMS:
            custom_values.append((code, "filament_property"))

    if not custom_values:
        return
    if current_user.role != UserRole.ADMIN and not (brand and brand.verified):
        raise_error(
            403,
            (
                ERR_CUSTOM_FILLER_VERIFIED_ONLY
                if has_custom_visual
                else ERR_CUSTOM_MATERIAL_FEATURE_VERIFIED_ONLY
            ),
        )

    for value, field_name in dict.fromkeys(custom_values):
        await text_guard.check(value, field_name)


OTHER_MATERIAL_BASE = "other"


def _material_base_condition(material_base: str | None):
    value = material_base.strip() if material_base else ""
    if not value:
        return None
    if value == OTHER_MATERIAL_BASE:
        return Filament.base_material_type.is_(None)
    # A legacy link may carry a subtype ("PLA+"): show its whole family.
    base = resolve_material_type(value).base or value.upper()
    return Filament.base_material_type == base


def _same_kind_condition(material_type: str):
    """Narrows duplicate candidates in SQL; the exact check is the identity key."""
    resolution = resolve_material_type(material_type)
    if resolution.subtype is not None:
        return Filament.material_subtype == resolution.subtype
    if resolution.base is not None:
        return and_(
            Filament.base_material_type == resolution.base, Filament.material_subtype.is_(None)
        )
    return Filament.base_material_type.is_(None)


def _catalog_search_filter(search: str, country: str | None):
    """Build the public catalog search condition for the reader's market."""
    search_term = like_pattern(search)
    ral_search_term = like_pattern(str(normalize_ral_code(search)))
    feature_codes = resolve_catalog_feature_codes(search)
    conditions = [
        Filament.name.ilike(search_term, escape="\\"),
        Brand.name.ilike(search_term, escape="\\"),
        Filament.material_type.ilike(search_term, escape="\\"),
        Filament.color_name.ilike(search_term, escape="\\"),
        Filament.ral_code.ilike(ral_search_term, escape="\\"),
        Filament.visual_settings["filler"].as_string().ilike(search_term, escape="\\"),
        Filament.visual_settings["effects"].as_string().ilike(search_term, escape="\\"),
        cast(Filament.additives, String).ilike(search_term, escape="\\"),
        cast(Filament.property_claims, String).ilike(search_term, escape="\\"),
    ]
    for code in feature_codes.effects:
        code_pattern = like_pattern(code)
        conditions.extend(
            (
                Filament.visual_settings["filler"].as_string().ilike(code_pattern, escape="\\"),
                Filament.visual_settings["effects"].as_string().ilike(code_pattern, escape="\\"),
            )
        )
    conditions.extend(
        cast(Filament.additives, String).ilike(like_pattern(code), escape="\\")
        for code in feature_codes.additives
    )
    conditions.extend(
        cast(Filament.property_claims, String).ilike(like_pattern(code), escape="\\")
        for code in feature_codes.claims
    )
    if feature_codes.color_groups:
        conditions.append(Filament.color_group.in_(feature_codes.color_groups))
    if feature_codes.color_types:
        conditions.append(
            Filament.visual_settings["color_type"].as_string().in_(feature_codes.color_types)
        )
    if feature_codes.transparent:
        conditions.append(Filament.visual_settings["transparency"].as_boolean().is_(True))
    # "nylon" finds every PA, "PLA Plus" finds every PLA+.
    material = resolve_material_type(search)
    if material.subtype is not None and not material.modifiers:
        if BY_CODE[material.subtype].is_base:
            conditions.append(Filament.base_material_type == material.subtype)
        else:
            conditions.append(Filament.material_subtype == material.subtype)

    if country:
        market_match = (
            select(1)
            .select_from(FilamentCountryCell)
            .where(
                FilamentCountryCell.filament_id == Filament.id,
                FilamentCountryCell.country == country.upper(),
                FilamentCountryCell.published.is_(True),
                or_(
                    FilamentCountryCell.market_color_name.ilike(search_term, escape="\\"),
                    FilamentCountryCell.market_note.ilike(search_term, escape="\\"),
                ),
            )
            .exists()
        )
        conditions.append(market_match)

    return or_(*conditions)


def _identity_search_terms(search: str) -> list[str]:
    normalized = re.sub(r"(?<=\d),(?=\d)", ".", search[:IDENTITY_SEARCH_MAX_LENGTH])
    normalized = re.sub(r"(?<=\d)\s*(?:mm|мм)\b", "", normalized, flags=re.IGNORECASE)
    terms = (
        term[1:] if re.fullmatch(r"#[0-9a-f]{1,6}", term) else term
        for term in re.split(IDENTITY_SEPARATOR, normalized.lower())
        if term
    )
    return list(dict.fromkeys(terms))[:IDENTITY_SEARCH_MAX_TERMS]


def _identity_search(terms: list[str], *, require_all: bool = False):
    fields = (
        Brand.name,
        Filament.name,
        FilamentLine.name,
        Filament.material_type,
        Filament.color_name,
        func.replace(Filament.color_hex, "#", ""),
    )
    identity = reduce(
        lambda left, right: left + " " + right, (func.coalesce(field, "") for field in fields)
    )
    exact_matches = []
    partial_matches = []
    for term in terms:
        escaped = re.escape(term)
        exact = identity.regexp_match(f"(?i)(^|{IDENTITY_SEPARATOR}){escaped}($|{IDENTITY_SEPARATOR})")
        partial = identity.regexp_match(f"(?i){escaped}")
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", term):
            exact = or_(exact, Filament.diameter == float(term))
        if re.fullmatch(r"[0-9]+(?:\.[0-9]*)?", term):
            partial = or_(partial, exact, cast(Filament.diameter, String).regexp_match(f"^{escaped}"))
        exact_matches.append(exact)
        partial_matches.append(partial)

    all_terms_exact = case((and_(*exact_matches), 1), else_=0)
    matched_terms = reduce(add, (case((partial, 1), else_=0) for partial in partial_matches))
    matches = and_(*partial_matches) if require_all else or_(*partial_matches)
    return matches, (all_terms_exact.desc(), matched_terms.desc())


async def _catalog_brand_page(
    db: AsyncSession, count_query, page: int, size: int, materials_total: int
) -> FilamentListResponse:
    """One page of brands that have materials under the catalogue's filters.

    ``count_query`` already carries every filter, so grouping it by brand gives
    each brand's count without loading a single material row.
    """
    per_brand = (
        count_query.with_only_columns(
            Filament.brand_id.label("brand_id"), func.count().label("materials")
        )
        .group_by(Filament.brand_id)
        .subquery()
    )
    brand_total = await db.scalar(select(func.count()).select_from(per_brand)) or 0
    rows = (
        await db.execute(
            select(Brand, per_brand.c.materials)
            .join(per_brand, per_brand.c.brand_id == Brand.id)
            .order_by(func.lower(Brand.name), Brand.id)
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()

    families: dict[int, list[CatalogBrandFamily]] = {}
    brand_ids = [brand.id for brand, _ in rows]
    if brand_ids:
        family_rows = await db.execute(
            count_query.with_only_columns(
                Filament.brand_id, Filament.base_material_type, func.count()
            )
            .where(Filament.brand_id.in_(brand_ids))
            .group_by(Filament.brand_id, Filament.base_material_type)
            .order_by(Filament.brand_id, func.count().desc(), Filament.base_material_type)
        )
        for brand_id, base, count in family_rows:
            families.setdefault(brand_id, []).append(CatalogBrandFamily(base=base, count=count))

    groups = []
    for brand, materials in rows:
        display = read_logo_display(brand.logo_url)
        groups.append(
            CatalogBrandGroup(
                id=brand.id,
                name=brand.name,
                slug=brand.slug,
                logo_url=brand.logo_url,
                logo_bg=brand.logo_bg,
                logo_display_url=display.url if display else None,
                logo_display_bg=display.background if display else None,
                verified=bool(brand.verified),
                materials_count=int(materials),
                families=families.get(brand.id, []),
            )
        )
    return FilamentListResponse(
        items=[],
        total=brand_total,
        page=page,
        size=size,
        pages=(brand_total + size - 1) // size if brand_total else 0,
        materials_total=materials_total,
        brand_groups=groups,
    )


def _material_group_column(group_by: str):
    """The column a material list is grouped by, or None for an ungrouped list."""
    if group_by == "family":
        return Filament.base_material_type
    if group_by == "line":
        return Filament.line_id
    return None


def _material_group_order(group_by: str) -> tuple:
    """Groups in name order, materials without a family or line last."""
    if group_by == "family":
        return (Filament.base_material_type.is_(None), Filament.base_material_type)
    if group_by == "line":
        line_name = (
            select(FilamentLine.name).where(FilamentLine.id == Filament.line_id).scalar_subquery()
        )
        return (Filament.line_id.is_(None), func.lower(line_name), Filament.line_id)
    return ()


async def _material_group_counts(
    db: AsyncSession, count_query, group_by: str, filaments: Sequence[Filament]
) -> dict[str, int]:
    """Full size of each group on this page under the same filters; a group can
    continue on the next page, so the page's own rows would understate it."""
    column = _material_group_column(group_by)
    if column is None or not filaments:
        return {}
    keys = {getattr(filament, column.key) for filament in filaments}
    known = [key for key in keys if key is not None]
    conditions = []
    if known:
        conditions.append(column.in_(known))
    if None in keys:
        conditions.append(column.is_(None))
    rows = await db.execute(
        count_query.with_only_columns(column, func.count()).where(or_(*conditions)).group_by(column)
    )
    return {"" if key is None else str(key): int(count) for key, count in rows}


@router.get("/", response_model=FilamentListResponse)
async def list_filaments(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    active_only: bool = Query(True),
    brand_id: int | None = Query(None),
    material_type: str | None = Query(None),
    material_base: str | None = Query(
        None,
        max_length=128,
        description="Семейство материала: PLA покажет PLA, PLA+, PLA HS и т. д.; "
        f"`{OTHER_MATERIAL_BASE}` — материалы без распознанной основы.",
    ),
    color_group: FilamentColorGroup | None = Query(None),
    multicolor: bool = Query(False),
    printer_id: int | None = Query(None, gt=0),
    search: str | None = Query(
        None,
        description="Поиск по материалу, бренду, типу, цвету, составу, эффекту или свойству",
    ),
    search_mode: Literal["catalog", "identity", "identity_all"] = Query(
        "catalog",
        description="identity: поиск по идентификаторам материала; identity_all требует совпадения всех слов",
    ),
    country: str | None = Query(
        None,
        pattern=r"^[A-Za-z]{2}$",
        description="Страна читателя: подставляет местные сведения там, где они заполнены.",
    ),
    group_by: Literal["none", "brand", "family", "line"] = Query(
        "none",
        description="brand: вместо материалов страница брендов (`brand_groups`), у каждого "
        "число материалов под теми же фильтрами; `total`/`pages` считают бренды. "
        "family/line: материалы одного семейства или линейки идут подряд, а `group_counts` "
        "сообщает размер каждой группы этой страницы при тех же фильтрах.",
    ),
) -> FilamentListResponse:
    """Получить список материалов.

    `printer_id` не сужает витрину: материалы, у которых есть пресет под этот
    принтер, поднимаются наверх и перечисляются в `printer_matched_ids`.
    """
    # Build query
    query = select(Filament).options(selectinload(Filament.brand), selectinload(Filament.line))
    if active_only:
        query = query.where(Filament.active == True)
    if brand_id:
        query = query.where(Filament.brand_id == brand_id)
    if material_type:
        query = query.where(Filament.material_type == material_type)
    base_condition = _material_base_condition(material_base)
    if base_condition is not None:
        query = query.where(base_condition)
    if color_group:
        query = query.where(Filament.color_group == color_group)
    if multicolor:
        query = query.where(
            Filament.visual_settings["color_type"].as_string().in_(MULTICOLOR_COLOR_TYPES)
        )
    normalized_search = search.strip() if search else None

    # Count total
    count_query = select(func.count()).select_from(Filament)
    if active_only:
        count_query = count_query.where(Filament.active == True)
    if brand_id:
        count_query = count_query.where(Filament.brand_id == brand_id)
    if material_type:
        count_query = count_query.where(Filament.material_type == material_type)
    if base_condition is not None:
        count_query = count_query.where(base_condition)
    if color_group:
        count_query = count_query.where(Filament.color_group == color_group)
    if multicolor:
        count_query = count_query.where(
            Filament.visual_settings["color_type"].as_string().in_(MULTICOLOR_COLOR_TYPES)
        )
    identity_order = ()
    if normalized_search and search_mode in {"identity", "identity_all"}:
        terms = _identity_search_terms(normalized_search)
        if terms:
            matches, identity_order = _identity_search(terms, require_all=search_mode == "identity_all")
            query = query.outerjoin(Brand).outerjoin(
                FilamentLine, Filament.line_id == FilamentLine.id
            ).where(matches)
            count_query = count_query.outerjoin(Brand).outerjoin(
                FilamentLine, Filament.line_id == FilamentLine.id
            ).where(matches)
    elif normalized_search:
        variants = expand_search(normalized_search, await load_substitutes(db))
        matches = or_(*(_catalog_search_filter(variant, country) for variant in variants))
        query = query.outerjoin(Brand).where(matches)
        count_query = count_query.outerjoin(Brand).where(matches)
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    if group_by == "brand":
        return await _catalog_brand_page(db, count_query, page, size, total)
    # A group must stay together across pages, so it is ordered first.
    group_order = _material_group_order(group_by)

    # Paginate
    offset = (page - 1) * size
    if printer_id is not None:
        from app.models.preset import PUBLIC_PRESET_STATUSES, Preset
        from app.models.preset_printer import PresetPrinter

        fits_printer = (
            select(1)
            .select_from(Preset)
            .join(PresetPrinter, PresetPrinter.preset_id == Preset.id)
            .where(
                Preset.filament_id == Filament.id,
                PresetPrinter.printer_id == printer_id,
                Preset.moderation_status.in_(PUBLIC_PRESET_STATUSES),
            )
            .exists()
        )
        query = query.order_by(
            *group_order, *identity_order, fits_printer.desc(), Filament.name, Filament.id
        )
    else:
        query = query.order_by(*group_order, *identity_order, Filament.name, Filament.id)
    query = query.offset(offset).limit(size)

    # Execute
    result = await db.execute(query)
    filaments = result.scalars().all()
    filament_ids = [filament.id for filament in filaments]

    pages = (total + size - 1) // size if total > 0 else 0

    printer_matched_ids: list[int] = []
    if printer_id is not None and filament_ids:
        from app.models.preset import PUBLIC_PRESET_STATUSES, Preset
        from app.models.preset_printer import PresetPrinter

        matched_rows = await db.execute(
            select(Preset.filament_id)
            .join(PresetPrinter, PresetPrinter.preset_id == Preset.id)
            .where(
                Preset.filament_id.in_(filament_ids),
                PresetPrinter.printer_id == printer_id,
                Preset.moderation_status.in_(PUBLIC_PRESET_STATUSES),
            )
            .distinct()
        )
        printer_matched_ids = sorted({row[0] for row in matched_rows if row[0] is not None})

    group_counts = await _material_group_counts(db, count_query, group_by, filaments)
    country_cells = await cells_for(db, filament_ids, country)

    preset_stats: dict[int, dict[str, int]] = {}
    preset_summary_map: dict[int, dict[str, object]] = {}

    if filament_ids:
        from app.models.preset import PUBLIC_PRESET_STATUSES, Preset, PresetModerationStatus

        stats_query = (
            select(
                Preset.filament_id,
                func.count().label("total"),
                func.sum(case((Preset.is_official.is_(True), 1), else_=0)).label("official_count"),
                func.sum(case((Preset.is_official.is_(False), 1), else_=0)).label(
                    "community_count"
                ),
            )
            .where(
                Preset.filament_id.in_(filament_ids),
                Preset.active.is_(True),
                Preset.moderation_status == PresetModerationStatus.APPROVED,
            )
            .group_by(Preset.filament_id)
        )
        stats_rows = await db.execute(stats_query)
        for row in stats_rows:
            preset_stats[row.filament_id] = {
                "total": int(row.total or 0),
                "official": int(row.official_count or 0),
                "community": int(row.community_count or 0),
            }

        presets = await db.execute(summary_query(filament_ids))
        preset_summary_map = bucket_by_kind(presets.scalars())

    # Serialize with brand_name and preset summary
    filament_responses = []
    for filament in filaments:
        filament_dict = FilamentResponse.model_validate(filament).model_dump()
        filament_dict["brand_name"] = filament.brand.name if filament.brand else None
        filament_dict["brand_slug"] = filament.brand.slug if filament.brand else None
        filament_dict["brand_verified"] = filament.brand.verified if filament.brand else False
        filament_dict["line_name"] = filament.line.name if filament.line else None
        filament_dict["currency"] = filament.brand.currency if filament.brand else "RUB"
        filament_dict["price_hidden"] = filament.brand.price_hidden if filament.brand else False

        stats = preset_stats.get(filament.id)
        if stats:
            filament_dict["presets_count"] = stats["total"]
            filament_dict["official_presets_count"] = stats["official"]
            filament_dict["community_presets_count"] = stats["community"]
        else:
            filament_dict["presets_count"] = 0
            filament_dict["official_presets_count"] = 0
            filament_dict["community_presets_count"] = 0

        official, summaries = summaries_for(preset_summary_map.get(filament.id, {}))
        filament_dict["official_preset"] = official
        filament_dict["preset_summaries"] = summaries

        filament_responses.append(
            apply_cell(filament_dict, country_cells.get(filament.id), country)
        )

    return FilamentListResponse(
        items=filament_responses,
        total=total,
        page=page,
        size=size,
        pages=pages,
        printer_matched_ids=printer_matched_ids,
        group_counts=group_counts,
    )


@router.get("/material-types")
async def get_material_types(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    active_only: bool = Query(True),
) -> list[str]:
    """
    Получить список уникальных типов материалов.

    Возвращает типы из material_mappings (начальные типы из миграций) +
    типы из активных филаментов (если есть).
    """
    from app.models.material_mapping import MaterialMapping

    # Получаем типы из material_mappings (начальные типы, заполненные миграцией)
    mapping_query = select(MaterialMapping.material_type).distinct()
    if active_only:
        mapping_query = mapping_query.where(MaterialMapping.active == True)
    mapping_query = mapping_query.order_by(MaterialMapping.material_type)

    mapping_result = await db.execute(mapping_query)
    mapping_types = {row[0] for row in mapping_result.all() if row[0]}

    # Получаем типы из активных филаментов (если есть дополнительные)
    filament_query = select(Filament.material_type).distinct()
    if active_only:
        filament_query = filament_query.where(Filament.active == True)
    filament_query = filament_query.order_by(Filament.material_type)

    filament_result = await db.execute(filament_query)
    filament_types = {row[0] for row in filament_result.all() if row[0]}

    # Объединяем оба множества (уникальные типы)
    all_material_types = sorted(mapping_types | filament_types)

    return all_material_types


@router.get("/material-types/typical", response_model=TypicalMaterialValues)
async def get_typical_material_values(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    response: Response,
    material_type: str = Query(..., min_length=1, max_length=100),
) -> TypicalMaterialValues:
    """Typical density and print temperatures of a material type, from the catalog."""
    typical = (await load_material_reference(db)).typical(material_type)
    response.headers["Cache-Control"] = "public, max-age=600"
    values = TypicalMaterialValues(material_type=material_type)
    if typical.density is not None:
        values.density = typical.density.value
        values.density_group = typical.density.group
    if typical.nozzle is not None:
        values.nozzle_temp = typical.nozzle.value
        values.nozzle_temp_low = typical.nozzle.low
        values.nozzle_temp_high = typical.nozzle.high
        values.nozzle_group = typical.nozzle.group
    if typical.bed is not None:
        values.bed_temp = typical.bed.value
        values.bed_temp_low = typical.bed.low
        values.bed_temp_high = typical.bed.high
        values.bed_group = typical.bed.group
    return values


@router.get("/material-types/groups", response_model=list[MaterialTypeGroup])
async def get_material_type_groups(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    active_only: bool = Query(True),
    include_reference: bool = Query(
        True, description="Добавить подтипы справочника, даже если материалов с ними нет"
    ),
) -> list[MaterialTypeGroup]:
    """Material types grouped by their base polymer, families with most materials first."""
    from app.models.material_mapping import MaterialMapping

    counts_query = select(
        Filament.base_material_type, Filament.material_type, func.count(Filament.id)
    ).group_by(Filament.base_material_type, Filament.material_type)
    if active_only:
        counts_query = counts_query.where(Filament.active.is_(True))
    rows = (await db.execute(counts_query)).all()

    groups: dict[str | None, MaterialTypeGroup] = {}

    def group_of(base: str | None) -> MaterialTypeGroup:
        if base not in groups:
            groups[base] = MaterialTypeGroup(base=base, types=[], filament_count=0)
        return groups[base]

    def add_type(group: MaterialTypeGroup, material_type: str) -> None:
        if material_type.casefold() not in {known.casefold() for known in group.types}:
            group.types.append(material_type)

    if include_reference:
        for entry in MATERIAL_TYPES:
            add_type(group_of(entry.base), entry.code)
        mapping_query = select(MaterialMapping.material_type).distinct()
        if active_only:
            mapping_query = mapping_query.where(MaterialMapping.active.is_(True))
        for (mapped,) in await db.execute(mapping_query):
            if mapped:
                add_type(group_of(resolve_material_type(mapped).base), mapped)
    for base, material_type, count in sorted(rows, key=lambda row: row[1] or ""):
        group = group_of(base)
        group.filament_count += count
        if material_type:
            add_type(group, material_type)

    return sorted(
        groups.values(),
        key=lambda group: (group.base is None, -group.filament_count, group.base or ""),
    )


async def _serialize_filament_detail(
    db: AsyncSession,
    filament: Filament,
    country: str | None,
) -> FilamentResponse:
    filament_dict = FilamentResponse.model_validate(filament).model_dump()
    filament_dict["brand_name"] = filament.brand.name if filament.brand else None
    filament_dict["brand_slug"] = filament.brand.slug if filament.brand else None
    filament_dict["brand_verified"] = filament.brand.verified if filament.brand else False
    filament_dict["line_name"] = filament.line.name if filament.line else None
    filament_dict["currency"] = filament.brand.currency if filament.brand else "RUB"
    filament_dict["price_hidden"] = filament.brand.price_hidden if filament.brand else False

    # The same three presets the catalogue card leads with. Until now the page
    # worked this out for itself from whichever presets happened to be on the
    # first page, which could miss the one it was looking for.
    summaries = await db.execute(summary_query([filament.id]))
    official, carousel = summaries_for(bucket_by_kind(summaries.scalars()).get(filament.id, {}))
    filament_dict["official_preset"] = official
    filament_dict["preset_summaries"] = carousel
    cells = await cells_for(db, [filament.id], country)
    return apply_cell(filament_dict, cells.get(filament.id), country)


@router.get("/by-slug/{brand_slug}/{filament_slug}", response_model=FilamentResponse)
async def get_filament_by_slug(
    brand_slug: str,
    filament_slug: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    country: str | None = Query(
        None,
        pattern=r"^[A-Za-z]{2}$",
        description="Страна читателя: подставляет местные сведения там, где они заполнены.",
    ),
) -> FilamentResponse:
    """Resolve a public exact-variant URL by current or historical slugs."""
    resolved = await resolve_filament_identifier(
        db,
        brand_identifier=brand_slug,
        filament_identifier=filament_slug,
    )
    if resolved is None:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    result = await db.execute(
        select(Filament)
        .options(selectinload(Filament.brand), selectinload(Filament.line))
        .where(Filament.id == resolved.filament.id)
    )
    filament = result.scalar_one()
    return await _serialize_filament_detail(db, filament, country)


@router.get("/{filament_id}", response_model=FilamentResponse)
async def get_filament(
    filament_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    country: str | None = Query(
        None,
        pattern=r"^[A-Za-z]{2}$",
        description="Страна читателя: подставляет местные сведения там, где они заполнены.",
    ),
) -> FilamentResponse:
    """Получить материал по ID (stable internal API and legacy URL resolver)."""
    result = await db.execute(
        select(Filament)
        .options(selectinload(Filament.brand), selectinload(Filament.line))
        .where(Filament.id == filament_id)
    )
    filament = result.scalar_one_or_none()
    if not filament:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    return await _serialize_filament_detail(db, filament, country)


@router.get("/{filament_id}/color-variants", response_model=list[FilamentColorVariant])
async def list_filament_color_variants(
    filament_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[FilamentColorVariant]:
    """Other colours of the same material, for a preset copy or a spool choice."""
    from app.services.material_variants import list_color_variants

    filament = await db.get(Filament, filament_id)
    if filament is None:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    variants = await list_color_variants(db, filament)
    return [FilamentColorVariant.model_validate(variant) for variant in variants]


@router.get("/{filament_id}/presets")
async def get_filament_presets(
    filament_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    is_official: bool | None = Query(None),
    sort: Literal["best", "new"] = Query("best"),
    printer_id: int | None = Query(None, ge=1),
) -> dict:
    """Получить пресеты для материала.

    ``sort`` меняет только порядок: ``best`` — как в каталоге (официальные,
    затем по оценке), ``new`` — сначала недавние, чтобы свежий пресет под
    только что вышедший принтер не оставался под старыми с высокой оценкой.
    ``printer_id`` оставляет только пресеты, связанные с этой моделью принтера.
    """
    from app.models.preset import Preset
    from app.schemas.preset import PresetResponse

    # Check if filament exists
    filament_result = await db.execute(select(Filament).where(Filament.id == filament_id))
    filament = filament_result.scalar_one_or_none()

    if not filament:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)

    # Build query - показываем только активные пресеты (все пресеты автоматически одобрены)
    from app.models.preset import PUBLIC_PRESET_STATUSES
    from app.models.preset_printer import PresetPrinter
    from app.schemas.printer import PrinterResponse

    query = (
        select(Preset)
        .options(selectinload(Preset.printer_links).selectinload(PresetPrinter.printer))
        .where(
            Preset.filament_id == filament_id,
            Preset.active == True,
            Preset.moderation_status.in_(PUBLIC_PRESET_STATUSES),  # виден = публичные статусы
        )
    )
    if is_official is not None:
        query = query.where(Preset.is_official == is_official)

    # Count total
    count_query = (
        select(func.count())
        .select_from(Preset)
        .where(
            Preset.filament_id == filament_id,
            Preset.active == True,
            Preset.moderation_status.in_(PUBLIC_PRESET_STATUSES),
        )
    )
    if is_official is not None:
        count_query = count_query.where(Preset.is_official == is_official)

    if printer_id is not None:
        linked_presets = (
            select(PresetPrinter.preset_id)
            .where(PresetPrinter.printer_id == printer_id)
            .scalar_subquery()
        )
        query = query.where(Preset.id.in_(linked_presets))
        count_query = count_query.where(Preset.id.in_(linked_presets))
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Paginate. The id decides ties: without it two presets sharing a rating and
    # a creation moment could swap places between pages, so scrolling would show
    # one twice and never show the other.
    if sort == "new":
        ordering = (Preset.created_at.desc(), Preset.id.desc())
    else:
        ordering = (
            Preset.is_official.desc(),
            Preset.rating.desc().nulls_last(),
            Preset.created_at.desc(),
            Preset.id.desc(),
        )

    offset = (page - 1) * size
    query = query.order_by(*ordering).offset(offset).limit(size)

    # Execute
    result = await db.execute(query)
    presets = result.scalars().unique().all()

    # Преобразуем пресеты в ответ с принтерами
    preset_items = []
    for preset in presets:
        try:
            preset_dict = PresetResponse.model_validate_public(preset).model_dump()
            preset_dict["printers"] = [
                PrinterResponse.model_validate(link.printer).model_dump()
                for link in preset.printer_links
            ]
            preset_items.append(preset_dict)
        except Exception as e:
            logger.error(f"Error serializing preset {preset.id}: {e}", exc_info=True)
            # Пропускаем проблемный пресет, но продолжаем обработку остальных
            continue

    pages = (total + size - 1) // size if total > 0 else 0

    return {
        "items": preset_items,
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
    }


@router.post("/", response_model=FilamentResponse, status_code=201)
async def create_filament(
    data: FilamentCreate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FilamentResponse:
    """Создать материал."""
    # Check if brand exists
    brand_result = await db.execute(select(Brand).where(Brand.id == data.brand_id))
    brand = brand_result.scalar_one_or_none()
    if not brand:
        raise_error(404, ERR_BRAND_NOT_FOUND)

    # An empty list states nothing: it must not count as publishing a fact.
    stated_fields = {
        field for field in data.model_fields_set if getattr(data, field) not in (None, [])
    }
    requested_technical_data = bool(
        (TECHNICAL_DATA_FACT_FIELDS | TECHNICAL_DATA_SOURCE_FIELDS) & stated_fields
    )
    may_verify_technical_data = requested_technical_data and await can_represent_brand(
        db, current_user, data.brand_id
    )
    requested_representative_fact = bool(REPRESENTATIVE_ONLY_FILAMENT_FACTS & stated_fields)
    if requested_representative_fact and not may_verify_technical_data:
        # The catalogue remains open: a community member may add the missing
        # product shell, but cannot publish authoritative physical or safety
        # guidance on behalf of its manufacturer.
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    if data.country_cell is not None and not await can_manage_filament_country(
        db, current_user, data.brand_id, data.country_cell.country
    ):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    # FilamentHub is an open catalog: authenticated community members may add a
    # missing filament whether or not the brand already has a verified owner.
    # Verification controls official brand management, not catalog contribution.

    text_guard = PublicTextGuard(db, current_user)

    await text_guard.check(data.name, "filament_name")

    _reject_imported_spool_title(data.name)

    if data.description:
        await text_guard.check(data.description, "filament_description")

    if data.color_name:
        await text_guard.check(data.color_name, "color_name")

    await _validate_material_features(
        data.visual_settings,
        data.additives,
        data.property_claims,
        brand,
        current_user,
        text_guard,
    )
    await _validate_handling_guidance(
        data.bed_adhesives,
        data.post_processing_chemicals,
        text_guard,
        data.storage_after_opening_guidance,
    )

    if data.line_id is not None:
        line = await db.scalar(select(FilamentLine).where(FilamentLine.id == data.line_id))
        if line is None or line.brand_id != data.brand_id:
            raise_error(400, ERR_FILAMENT_LINE_INVALID)

    normalized_name = data.name.strip()
    normalized_material_type = data.material_type.strip()
    normalized_color_name = data.color_name.strip() if data.color_name else None
    normalized_color_hex = data.color_hex.strip().upper() if data.color_hex else None

    # Only a record of the same product blocks creation. A filament that merely
    # resembles one (same colour, similar name) is a different product, and the
    # author has already been shown the catalog suggestions while typing.
    # Diameter is part of the product identity: 1.75 and 2.85 of the same colour
    # are two real products, and blocking the second one would force a distorted
    # name just to get it into the catalog.
    candidates_result = await db.execute(
        select(Filament).where(
            Filament.brand_id == data.brand_id,
            Filament.active.is_(True),
            Filament.diameter == data.diameter,
            _same_kind_condition(normalized_material_type),
        )
    )
    incoming_material_key = material_type_identity_key(normalized_material_type)
    candidates = [
        candidate
        for candidate in candidates_result.scalars().all()
        if material_type_identity_key(candidate.material_type) == incoming_material_key
    ]

    incoming_name = comparable_name(normalized_name)
    duplicate_filament = next(
        (
            candidate
            for candidate in candidates
            if comparable_name(candidate.name) == incoming_name
            and same_filament_color(
                candidate.color_name,
                candidate.color_hex,
                normalized_color_name,
                normalized_color_hex,
            )
        ),
        None,
    )

    if duplicate_filament:
        raise_error(
            409,
            ERR_FILAMENT_ALREADY_EXISTS,
            {
                "filament_id": duplicate_filament.id,
                "filament_name": duplicate_filament.name,
                "brand_name": brand.name,
                "material_type": duplicate_filament.material_type,
                "color_name": duplicate_filament.color_name,
                "color_hex": duplicate_filament.color_hex,
                "ral_code": duplicate_filament.ral_code,
            },
        )

    slug = await choose_filament_slug(
        db=db,
        brand_id=data.brand_id,
        name=normalized_name,
        color_name=normalized_color_name,
        ral_code=data.ral_code,
        diameter=data.diameter,
    )
    if slug is None:
        # A public slug must describe a distinguishable variant. Do not hide an
        # ambiguous identity behind an arbitrary numeric suffix.
        holder = await find_filament_slug_holder(
            db,
            brand_id=data.brand_id,
            name=normalized_name,
            color_name=normalized_color_name,
        )
        params = None
        if holder is not None:
            params = {
                "filament_id": holder.id,
                "filament_name": holder.name,
                "brand_name": brand.name,
                "material_type": holder.material_type,
                "color_name": holder.color_name,
                "color_hex": holder.color_hex,
                "ral_code": holder.ral_code,
                "inactive": not holder.active,
            }
        raise_error(409, ERR_FILAMENT_ALREADY_EXISTS, params)

    # Create filament
    filament_payload = data.model_dump(exclude={"country_cell"})
    filament_payload["name"] = normalized_name
    filament_payload["material_type"] = normalized_material_type
    filament_payload["color_name"] = normalized_color_name
    filament_payload["color_hex"] = normalized_color_hex
    requested_source = filament_payload.get("color_group_source")
    if "color_group" in data.model_fields_set and "color_group_source" not in data.model_fields_set:
        requested_source = "manual" if data.color_group else "auto"
    color_group, color_group_source = resolve_color_group(
        color_hex=normalized_color_hex,
        visual_settings=filament_payload.get("visual_settings"),
        requested_group=filament_payload.get("color_group"),
        requested_source=requested_source,
    )
    filament_payload["color_group"] = color_group
    filament_payload["color_group_source"] = color_group_source
    filament_payload["availability"] = FilamentAvailability(filament_payload["availability"])
    if requested_technical_data and may_verify_technical_data:
        _mark_technical_data_verified(filament_payload, current_user)
    # Вклад организации, если человек работает от неё и вправе заводить записи;
    # иначе это вклад сообщества.
    contributor_id = None
    if current_user.active_organization_id and await can_create_for_brand(
        db, current_user, data.brand_id
    ):
        contributor_id = current_user.active_organization_id

    filament = Filament(
        **filament_payload,
        slug=slug,
        contributed_by_organization_id=contributor_id,
        created_by_user_id=current_user.id,
    )
    db.add(filament)
    await db.flush()  # Получаем ID без коммита
    await text_guard.flag("filament", filament.id)

    await record_creation_candidates(db, filament, brand)

    from app.services.achievement_service import (
        FIRST_CATALOG_CONTRIBUTION,
        award_achievement,
    )

    await award_achievement(
        db,
        user_id=current_user.id,
        code=FIRST_CATALOG_CONTRIBUTION,
        evidence_type="filament",
        evidence_id=filament.id,
    )

    # For a territorial contributor the shared product and the first market
    # cell are one user action.  Persist them in the same transaction so a
    # failed cell cannot leave a half-created catalog record behind.
    if data.country_cell is not None:
        market_payload = data.country_cell.model_dump()
        country_cell = FilamentCountryCell(filament_id=filament.id, **market_payload)
        country_cell.published = filament_cell_has_public_data(country_cell)
        if country_cell.price is not None:
            from datetime import datetime, timezone

            country_cell.price_updated_at = datetime.now(timezone.utc)
            country_cell.price_updated_by_id = current_user.id
        db.add(country_cell)

    # Если бренд верифицирован - автоматически генерируем QR-код
    if brand.verified:
        from app.services.qr_service import ensure_filament_qr_code

        await ensure_filament_qr_code(filament, db)

    await db.commit()
    await db.refresh(filament)

    return FilamentResponse.model_validate(filament)


@router.post(
    "/{filament_id}/common-edit-request",
    response_model=FilamentCommonEditRequestResponse,
)
@limiter.limit("20/hour")
async def request_filament_common_edit(
    request: Request,
    filament_id: int,
    data: FilamentCommonEditRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_verified_user)],
) -> FilamentCommonEditRequestResponse:
    """Route brand-team requests internally and community suggestions to moderation."""
    del request
    filament = await db.get(Filament, filament_id)
    if filament is None:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    brand = await db.get(Brand, filament.brand_id)
    if brand is None:
        raise_error(404, ERR_BRAND_NOT_FOUND)
    is_brand_representative = await can_represent_brand(db, current_user, filament.brand_id)
    if not filament.active and not is_brand_representative:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)

    # The request goes to the administrators' queue, not to a public page.
    message = data.message

    requester_name = current_user.full_name or current_user.username
    # Every request enters the admin review queue. The queue is the durable
    # source of truth even when the maker team can also help verify it.
    from hashlib import sha256

    source_urls = list(
        dict.fromkeys(
            candidate.rstrip(".,;:!?)]")
            for candidate in re.findall(r"https?://[^\s<>]+", message)
        )
    )
    queue_request = FilamentCorrectionRequest(
        filament_id=filament.id,
        filament_name=filament.name,
        link=filament_public_path(filament, brand),
        request_message=message,
        requester_name=requester_name,
        source_urls=source_urls,
        dedupe_key=sha256(
            f"{filament.id}:{current_user.id}:{datetime.now(timezone.utc).isoformat()}".encode()
        ).hexdigest(),
        original_color_hex=filament.color_hex,
        original_transparency=bool((filament.visual_settings or {}).get("transparency", False)),
    )
    db.add(queue_request)

    maker_recipient_ids: set[int] = set()
    if filament.contributed_by_organization_id is not None:
        maker_recipient_ids = await _active_brand_organization_members(
            db,
            filament.brand_id,
            organization_id=filament.contributed_by_organization_id,
        )
        maker_recipient_ids.discard(current_user.id)
    if not maker_recipient_ids:
        maker_recipient_ids = await _active_brand_organization_members(
            db, filament.brand_id, global_only=True,
        )
        maker_recipient_ids.discard(current_user.id)
    # If no global holder is active, any active regional team may review it.
    if not maker_recipient_ids:
        maker_recipient_ids = await _active_brand_organization_members(db, filament.brand_id)
        maker_recipient_ids.discard(current_user.id)

    admin_recipient_ids = set(
        await db.scalars(
            select(User.id).where(
                User.role == UserRole.ADMIN,
                User.active.is_(True),
                User.id != current_user.id,
            )
        )
    )
    # Sets guarantee one notification per recipient, including users who are
    # both administrators and active maker representatives.
    recipient_ids = maker_recipient_ids | admin_recipient_ids

    for recipient_id in recipient_ids:
        db.add(
            Notification(
                user_id=recipient_id,
                type=NotificationType.ADMIN_MESSAGE,
                title="filament_common_edit_requested",
                message="filament_common_edit_requested_message",
                link=filament_public_path(filament, brand),
                extra_data={
                    "filament_id": filament.id,
                    "filament_name": filament.name,
                    "brand_id": filament.brand_id,
                    "requester_name": requester_name,
                    "request_message": message,
                },
                read=False,
            )
        )

    await db.flush()
    request_id = queue_request.id
    await db.commit()
    return FilamentCommonEditRequestResponse(
        request_id=request_id,
        recipients=len(recipient_ids),
    )


@router.patch("/{filament_id}", response_model=FilamentResponse)
async def update_filament(
    filament_id: int,
    data: FilamentUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FilamentResponse:
    """Обновить материал."""
    result = await db.execute(select(Filament).where(Filament.id == filament_id).with_for_update())
    filament = result.scalar_one_or_none()

    if not filament:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)

    can_edit_common = await can_edit_filament_common(
        db, current_user, filament.brand_id, filament.contributed_by_organization_id
    )
    may_fill_gaps = not can_edit_common and bool(
        await active_grants_for(db, current_user, filament.brand_id)
    )
    if not can_edit_common and not may_fill_gaps:
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    text_guard = PublicTextGuard(db, current_user)

    update_data = data.model_dump(exclude_unset=True)
    for field, value in main_packaging_values(data.packagings or []).items():
        if field not in update_data and getattr(filament, field) is None:
            update_data[field] = value

    if may_fill_gaps:
        # A territorial representative may enrich genuinely missing shared
        # technical facts. Assigning a still-ungrouped item to its first line is
        # also enrichment; changing an existing line remains protected.
        fillable_fields = (
            TECHNICAL_DATA_FACT_FIELDS
            | TECHNICAL_DATA_SOURCE_FIELDS
            | {
                "color_name",
                "color_hex",
                "ral_code",
                "visual_settings",
                "additives",
                "property_claims",
                "description",
                "line_id",
            }
        )
        for field, value in list(update_data.items()):
            current = getattr(filament, field, None)
            if (
                field not in fillable_fields
                or current not in (None, "", [], {})
                or value in (None, "", [], {})
            ):
                update_data.pop(field)
        if not update_data:
            raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)

    _validate_technical_data_update(filament, update_data)

    if "name" in update_data:
        await text_guard.check(update_data["name"], "filament_name")
        _reject_imported_spool_title(update_data["name"])

    if "description" in update_data:
        await text_guard.check(update_data["description"], "filament_description")

    if "color_name" in update_data:
        await text_guard.check(update_data["color_name"], "color_name")

    if update_data.get("availability") is not None:
        update_data["availability"] = FilamentAvailability(update_data["availability"])

    if (
        data.visual_settings is not None
        or data.additives is not None
        or data.property_claims is not None
    ):
        brand_result = await db.execute(select(Brand).where(Brand.id == filament.brand_id))
        await _validate_material_features(
            data.visual_settings,
            data.additives,
            data.property_claims,
            brand_result.scalar_one_or_none(),
            current_user,
            text_guard,
        )

    if (
        data.bed_adhesives is not None
        or data.post_processing_chemicals is not None
        or data.storage_after_opening_guidance is not None
    ):
        await _validate_handling_guidance(
            data.bed_adhesives,
            data.post_processing_chemicals,
            text_guard,
            data.storage_after_opening_guidance,
        )

    if update_data.get("line_id") is not None:
        line = await db.scalar(
            select(FilamentLine).where(FilamentLine.id == update_data["line_id"])
        )
        if line is None or line.brand_id != filament.brand_id:
            raise_error(400, ERR_FILAMENT_LINE_INVALID)

    color_inputs_changed = bool(
        {"color_hex", "visual_settings", "color_group", "color_group_source"} & update_data.keys()
    )
    if color_inputs_changed:
        requested_source = update_data.get("color_group_source", filament.color_group_source)
        if (
            "color_group" in data.model_fields_set
            and "color_group_source" not in data.model_fields_set
        ):
            requested_source = "manual" if data.color_group else "auto"
        color_group, color_group_source = resolve_color_group(
            color_hex=update_data.get("color_hex", filament.color_hex),
            visual_settings=update_data.get("visual_settings", filament.visual_settings),
            requested_group=update_data.get("color_group", filament.color_group),
            requested_source=requested_source,
        )
        update_data["color_group"] = color_group
        update_data["color_group_source"] = color_group_source

    if (TECHNICAL_DATA_FACT_FIELDS | TECHNICAL_DATA_SOURCE_FIELDS).intersection(update_data):
        _mark_technical_data_verified(update_data, current_user)

    # Update fields
    for field, value in update_data.items():
        setattr(filament, field, value)

    await text_guard.flag("filament", filament.id)
    await db.commit()
    await db.refresh(filament)

    return FilamentResponse.model_validate(filament)


async def _mergeable_filament(
    db: AsyncSession, current_user: User, filament: Filament | None
) -> Filament:
    if filament is None:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    if not await can_edit_filament_common(
        db, current_user, filament.brand_id, filament.contributed_by_organization_id
    ):
        raise_error(403, ERR_NO_PERMISSION_MERGE_FILAMENT)
    return filament


@router.get("/{filament_id}/merge-candidates", response_model=FilamentMergeCandidatesResponse)
async def get_filament_merge_candidates(
    filament_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_user)],
    include: Annotated[int | None, Query(ge=1)] = None,
) -> FilamentMergeCandidatesResponse:
    """Filaments of the same brand this duplicate could be folded into.

    ``include`` names a record that must be offered first even when name ranking
    or the pool limit would leave it out (a reviewed duplicate pair).
    """
    source = await _mergeable_filament(db, current_user, await db.get(Filament, filament_id))
    included = None
    if include is not None and include != source.id:
        included = await db.get(Filament, include)
        if (
            included is None
            or included.brand_id != source.brand_id
            or not same_filament_kind(
                source.material_type,
                source.diameter,
                included.material_type,
                included.diameter,
            )
        ):
            included = None
    pool = list(
        (
            await db.scalars(
                select(Filament)
                .where(
                    Filament.brand_id == source.brand_id,
                    Filament.id != source.id,
                    Filament.id != include,
                    Filament.diameter == source.diameter,
                    _same_kind_condition(source.material_type),
                )
                # Same subtype may still differ by additive (PA6 vs PA6-CF);
                # those are dropped below, so read past the final limit.
                .limit(MERGE_CANDIDATE_POOL_LIMIT * 4)
            )
        ).all()
    )
    source_material_key = material_type_identity_key(source.material_type)
    pool = [
        item
        for item in pool
        if material_type_identity_key(item.material_type) == source_material_key
    ][:MERGE_CANDIDATE_POOL_LIMIT]
    counts = await count_filament_contributions(
        db, [source.id, *(item.id for item in pool), *([included.id] if included else [])]
    )
    candidates = rank_merge_candidates(source, pool, counts)
    if included is not None:
        candidates.insert(
            0,
            FilamentMergeCandidate(
                **filament_summary(included, counts).model_dump(), likely_same=True
            ),
        )
    return FilamentMergeCandidatesResponse(
        source=filament_summary(source, counts), candidates=candidates
    )


async def _correct_kept_filament(
    db: AsyncSession,
    current_user: User,
    target: Filament,
    data: FilamentMergeRequest,
    text_guard: PublicTextGuard,
) -> None:
    """Apply the corrections sent with a merge, under the rules of a normal edit."""
    changes: dict[str, str | None] = {}
    if data.name is not None and data.name.strip() != target.name:
        changes["name"] = data.name.strip()
    for field in ("color_name", "color_hex"):
        if field in data.model_fields_set:
            value = (getattr(data, field) or "").strip() or None
            if (value or "") != (getattr(target, field) or ""):
                changes[field] = value
    if not changes:
        return
    if not await can_edit_filament_common(
        db, current_user, target.brand_id, target.contributed_by_organization_id
    ):
        raise_error(403, ERR_NO_PERMISSION_EDIT_FILAMENT)
    if "name" in changes:
        await text_guard.check(changes["name"], "filament_name")
        _reject_imported_spool_title(changes["name"])
    if changes.get("color_name"):
        await text_guard.check(changes["color_name"], "color_name")
    for field, value in changes.items():
        setattr(target, field, value)
    if "color_hex" in changes:
        target.color_group, target.color_group_source = resolve_color_group(
            color_hex=target.color_hex,
            visual_settings=target.visual_settings,
            requested_group=target.color_group,
            requested_source=target.color_group_source,
        )


@router.post("/{filament_id}/merge", response_model=FilamentResponse)
async def merge_filament(
    filament_id: int,
    data: FilamentMergeRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FilamentResponse:
    """Fold a duplicate into another filament of the same brand.

    Presets, spools, reviews and QR scans move to the kept filament; presets
    stay separate records.
    """
    locked = await lock_filaments(db, filament_id, data.target_id)
    source = await _mergeable_filament(db, current_user, locked.get(filament_id))
    target = locked.get(data.target_id)
    if target is None:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)
    if target.brand_id != source.brand_id:
        raise_error(409, ERR_FILAMENT_MERGE_BRAND_MISMATCH)
    ensure_filaments_mergeable(source, target)
    text_guard = PublicTextGuard(db, current_user)
    await _correct_kept_filament(db, current_user, target, data, text_guard)
    await merge_filaments(
        db,
        source=source,
        target=target,
        decided_colour=frozenset({"color_name", "color_hex"} & data.model_fields_set),
    )
    await text_guard.flag("filament", target.id)
    await db.commit()
    result = await db.execute(
        select(Filament)
        .options(selectinload(Filament.brand), selectinload(Filament.line))
        .where(Filament.id == target.id)
        .execution_options(populate_existing=True)
    )
    return await _serialize_filament_detail(db, result.scalar_one(), None)


@router.delete("/{filament_id}", status_code=204)
async def delete_filament(
    filament_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Удалить материал."""
    result = await db.execute(select(Filament).where(Filament.id == filament_id))
    filament = result.scalar_one_or_none()

    if not filament:
        raise_error(404, ERR_FILAMENT_NOT_FOUND)

    # Проверка прав доступа: только админ или сотрудник бренда может удалять материалы
    if not await can_edit_filament_common(
        db, current_user, filament.brand_id, filament.contributed_by_organization_id
    ):
        raise_error(403, ERR_NO_PERMISSION_DELETE_FILAMENT)

    # Удаление материала уносит с собой пресеты и отзывы: они привязаны к нему
    # каскадом. Сотрудник бренда не может потерять работу сообщества из-за
    # неопрятной карточки — ему остаётся снять её с витрины.
    if current_user.role != UserRole.ADMIN:
        # Пресеты удаляются по-настоящему, поэтому существующая строка — чья-то
        # работа, даже если она скрыта: черновик из слайсера ждёт проверки с тем
        # же снятым флагом, что и отклонённый пресет.
        preset_count = await db.scalar(
            select(func.count()).select_from(Preset).where(Preset.filament_id == filament_id)
        )
        # Отзыв удаляется мягко: строка остаётся, гаснет флаг. Держать карточку
        # ради отзыва, который автор сам убрал, значит защищать несуществующее.
        review_count = await db.scalar(
            select(func.count())
            .select_from(FilamentReview)
            .where(
                FilamentReview.filament_id == filament_id,
                FilamentReview.active.is_(True),
            )
        )
        if preset_count or review_count:
            raise_error(409, ERR_FILAMENT_HAS_CONTRIBUTIONS)

    await delete_reviews_for_filament(db, filament_id)
    await db.delete(filament)
    await db.commit()
