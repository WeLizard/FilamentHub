"""Build a scoped follow-up proposal from selected failed import rows."""

from copy import deepcopy
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Brand, CatalogCurationProposal, CatalogImportBatch
from app.schemas.catalog_curation import CatalogCurationReworkRequest
from app.services.catalog_curation_service import evidence_fields, row_key


def _snapshot_curation(batch: CatalogImportBatch) -> dict[str, Any]:
    snapshot = batch.plan_snapshot if isinstance(batch.plan_snapshot, dict) else {}
    curation = snapshot.get("curation")
    if not isinstance(curation, dict) or not isinstance(curation.get("draft"), dict):
        raise ValueError("Applied proposal snapshot is unavailable")
    return curation


async def build_rework_payload(
    db: AsyncSession,
    source: CatalogCurationProposal,
    batch: CatalogImportBatch,
    request: CatalogCurationReworkRequest,
    *,
    existing: CatalogCurationProposal | None = None,
) -> dict[str, Any]:
    curation = _snapshot_curation(batch)
    if curation.get("proposal_id") != source.id or curation.get("revision") != source.revision:
        raise ValueError("Applied snapshot does not match the proposal")
    source_draft = curation["draft"]
    plan_rows = batch.plan_snapshot.get("rows", [])
    if not isinstance(plan_rows, list):
        raise ValueError("Applied row results are unavailable")

    rows_by_key: dict[str, dict[str, Any]] = {}
    for row in plan_rows:
        if (
            isinstance(row, dict)
            and row.get("sheet") == "Filaments"
            and row.get("status") in {"skipped", "error"}
            and isinstance(row.get("key"), str)
        ):
            rows_by_key[row["key"]] = row
    if any(key not in rows_by_key for key in request.keys):
        raise ValueError("Only skipped or failed filament rows can be returned")

    base_draft = existing.draft if existing is not None else source_draft
    draft_rows = {
        row_key("Filaments", row): deepcopy(row)
        for row in base_draft.get("filaments", [])
        if isinstance(row, dict) and row.get("filament_key")
    }
    if any(key not in draft_rows for key in request.keys):
        raise ValueError("Applied row draft is unavailable")

    selected_rows = [draft_rows[key] for key in request.keys]
    requested_changes = (
        request.changes.model_dump(exclude_unset=True) if request.changes is not None else {}
    )
    if requested_changes and len(request.keys) != 1:
        raise ValueError("Value changes can be applied to one selected row")
    previous = (existing.rework or {}) if existing else {}
    changed_fields = set(requested_changes)
    for row in selected_rows:
        for field in changed_fields:
            value = requested_changes[field]
            if value is None:
                row.pop(field, None)
            else:
                row[field] = value
        if "color_hex" in changed_fields:
            colors = row.get("colors")
            value = row.get("color_hex")
            if isinstance(colors, list) and len(colors) == 1:
                if value is None:
                    row.pop("colors")
                else:
                    row["colors"] = [value]
                changed_fields.add("colors")
            row.pop("color_group", None)
            row.pop("color_group_source", None)
            changed_fields.add("color_group")
        for prefix in ("recommended_nozzle_temp", "recommended_bed_temp"):
            low, high = prefix + "_min", prefix + "_max"
            if not changed_fields.intersection({low, high}):
                continue
            if (
                row.get(low) is not None
                and row.get(high) is not None
                and float(row[low]) > float(row[high])
            ):
                raise ValueError("Invalid temperature range")

    # Keep one unchanged, explicit link to the already-existing brand. This
    # prevents a returned filament row from recreating or mutating its parent.
    brand_source_rows = [row for row in base_draft.get("brands", []) if isinstance(row, dict)]
    source_brand_keys = {str(row.get("brand_key") or "") for row in selected_rows}
    brand_plan = {
        str(row.get("key")): row
        for row in plan_rows
        if isinstance(row, dict) and row.get("sheet") == "Brands"
    }
    brands = deepcopy(base_draft.get("brands", [])) if existing is not None else []
    if existing is None:
        for brand_key in sorted(source_brand_keys):
            original = next(
                (row for row in brand_source_rows if str(row.get("brand_key") or "") == brand_key),
                None,
            )
            plan = brand_plan.get(brand_key)
            target_id = plan.get("target_id") if plan else None
            if target_id is None and original:
                reference = original.get("existing_brand")
                target_id = int(reference) if str(reference or "").isdecimal() else None
            brand = await db.get(Brand, target_id) if target_id is not None else None
            if original is None or brand is None:
                raise ValueError("The referenced brand is not available for a safe rework")
            brands.append(
                {
                    "brand_key": brand_key,
                    "name": brand.name,
                    "mode": "update",
                    "existing_brand": str(brand.id),
                    "enabled": True,
                }
            )

    source_evidence = existing.evidence if existing is not None else curation.get("evidence", [])
    allowed_evidence: set[tuple[str, str, str]] = set()
    for brand_row in brands:
        brand_key = str(brand_row.get("brand_key") or "")
        allowed_evidence.update(
            ("Brands", brand_key, field) for field in evidence_fields(brand_row)
        )
    for filament_row in selected_rows:
        filament_key = str(filament_row.get("filament_key") or "")
        allowed_evidence.update(
            ("Filaments", filament_key, field) for field in evidence_fields(filament_row)
        )
    evidence = [
        deepcopy(item)
        for item in source_evidence
        if isinstance(item, dict)
        and (
            (item.get("sheet") == "Brands" and item.get("key") in source_brand_keys)
            or (item.get("sheet") == "Filaments" and item.get("key") in request.keys)
        )
        and (item.get("sheet"), item.get("key"), item.get("field")) in allowed_evidence
        and not (
            item.get("sheet") == "Filaments"
            and item.get("key") in request.keys
            and item.get("field") in changed_fields
        )
    ]
    if request.source_url is not None and request.quote is not None:
        # A request to verify another field is not evidence for its present value.
        mapped_fields = changed_fields.intersection(evidence_fields(selected_rows[0]))
        if not mapped_fields:
            raise ValueError("Source evidence needs a selected catalog field")
        for key, row in zip(request.keys, selected_rows, strict=True):
            for field in sorted(mapped_fields):
                if row.get(field) is None or row.get(field) == "":
                    continue
                if field in changed_fields and requested_changes.get(field, "__unset__") is None:
                    continue
                evidence.append(
                    {
                        "sheet": "Filaments",
                        "key": key,
                        "field": field,
                        "kind": "direct",
                        "source_urls": [str(request.source_url)],
                        "quote": request.quote.strip(),
                    }
                )

    original_source_facts = (
        existing.source_facts if existing is not None else curation.get("source_facts", [])
    )
    source_facts = [
        deepcopy(item)
        for item in original_source_facts
        if isinstance(item, dict) and item.get("filament_key") in request.keys
    ]
    # Keep historical facts visible without treating them as proof of the new values.
    for fact in source_facts:
        if changed_fields.intersection(fact.get("mapped_fields", [])):
            fact.update(disposition="unresolved", mapped_fields=[])
    original_unmapped_facts = (
        existing.unmapped_facts if existing is not None else curation.get("unmapped_facts", [])
    )
    unmapped_facts = [
        deepcopy(item)
        for item in original_unmapped_facts
        if isinstance(item, dict) and item.get("filament_key") in request.keys
    ]
    draft = {
        "filename": str(base_draft.get("filename") or f"catalog-rework-{source.id}.xlsx"),
        "brands": brands,
        "filaments": selected_rows,
        "brand_markets": [],
        "filament_markets": [],
        "presets": [],
    }
    title = existing.title if existing else source.title
    return {
        "title": title,
        "draft": draft,
        "evidence": evidence,
        "unmapped_facts": unmapped_facts,
        "source_facts": source_facts,
        "coverage_note": existing.coverage_note if existing else source.coverage_note,
        "rework": {
            "source_id": source.id,
            "keys": list(request.keys),
            "state": "returned" if request.action == "return" else "draft",
            "fields": sorted(set(previous.get("fields", [])) | set(request.fields)),
            "comment": request.comment or previous.get("comment", ""),
            "version": previous.get("version", 0) + 1,
        },
    }
