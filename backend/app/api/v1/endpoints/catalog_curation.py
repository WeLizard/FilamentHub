"""Admin-only proposal editing and explicitly confirmed catalog application."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, literal, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.api.v1.endpoints.catalog_master_import import _raise_service_error
from app.core.agent_scopes import CATALOG_DRAFT
from app.core.dependencies import get_current_admin_user, require_service_scope
from app.core.errors import (
    ERR_CATALOG_CURATION_INVALID,
    ERR_CATALOG_CURATION_NO_QUOTES,
    ERR_CATALOG_CURATION_NOT_FOUND,
    ERR_CATALOG_CURATION_STALE,
    raise_error,
)
from app.db.session import get_db
from app.models import (
    CatalogCurationProposal,
    CatalogCurationServiceAccount,
    CatalogImageConfirmation,
    CatalogImportBatch,
    Filament,
    User,
)
from app.schemas.catalog_curation import (
    CatalogCurationApplication,
    CatalogCurationApplicationRow,
    CatalogCurationApplicationSummary,
    CatalogCurationApply,
    CatalogCurationCreate,
    CatalogCurationDetail,
    CatalogCurationList,
    CatalogCurationListItem,
    CatalogCurationPatch,
    CatalogCurationPreview,
    CatalogCurationRevision,
    CatalogCurationReworkLink,
    CatalogCurationReworkRequest,
    CatalogCurationSummary,
    CatalogQuoteCheckItem,
    CatalogQuoteCheckReport,
    CatalogQuoteCheckSummary,
    CatalogQuoteImageConfirmation,
    CatalogSourceFactReview,
)
from app.schemas.catalog_import import CatalogImportApplyResponse
from app.services.catalog_curation_rework import build_rework_payload
from app.services.catalog_curation_service import (
    build_curation_plan,
    proposal_digest,
    validate_proposal,
)
from app.services.catalog_master_import_service import (
    CatalogMasterImportError,
    _public_rows,
    apply_plan,
    issue_confirmation,
    plan_digest,
    summarize,
    verify_confirmation,
)
from app.services.catalog_quote_claims import (
    VERIFIED,
    claim_states,
    gated_source_facts,
    job_pending,
    load_checks,
    load_confirmations,
    proposal_claims,
    quote_gate,
    summarize_states,
)
from app.services.catalog_quote_queue import enqueue_if_quotable, enqueue_quote_check

router = APIRouter(prefix="/admin/catalog/curation/proposals", tags=["admin", "catalog"])
service_router = APIRouter(
    prefix="/service/catalog/curation/proposals", tags=["catalog-curation-service"]
)
Admin = Annotated[User, Depends(get_current_admin_user)]
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]
ServiceAccount = Annotated[
    CatalogCurationServiceAccount, Depends(require_service_scope(CATALOG_DRAFT), scope="function")
]


async def _proposal(db: AsyncSession, proposal_id: int, *, lock: bool = False):
    statement = select(CatalogCurationProposal).where(CatalogCurationProposal.id == proposal_id)
    if lock:
        statement = statement.with_for_update()
    proposal = await db.scalar(statement.execution_options(populate_existing=True))
    if proposal is None:
        raise_error(404, ERR_CATALOG_CURATION_NOT_FOUND)
    return proposal


def _require_revision(proposal: CatalogCurationProposal, revision: int) -> None:
    if proposal.status != "draft" or proposal.revision != revision:
        raise_error(409, ERR_CATALOG_CURATION_STALE)


def _validate(data: CatalogCurationCreate) -> None:
    try:
        validate_proposal(data)
    except CatalogMasterImportError as exc:
        raise_error(422, ERR_CATALOG_CURATION_INVALID, params={"message": exc.message})


@router.post("", response_model=CatalogCurationDetail, status_code=201)
async def create_proposal(data: CatalogCurationCreate, admin: Admin, db: Database):
    _validate(data)
    proposal = CatalogCurationProposal(
        **data.model_dump(mode="json"),
        created_by_user_id=admin.id,
        updated_by_user_id=admin.id,
    )
    db.add(proposal)
    await db.commit()
    await db.refresh(proposal)
    return proposal


def _application_result(rows: object) -> CatalogCurationApplication | None:
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not row.get("sheet") for row in rows
    ):
        return None

    filament_rows = [
        row for row in rows if isinstance(row, dict) and row.get("sheet") == "Filaments"
    ]
    try:
        normalized_rows = [
            CatalogCurationApplicationRow.model_validate(
                {
                    "row": row.get("row"),
                    "key": row.get("key"),
                    "status": row.get("status"),
                    "message": row.get("message"),
                }
            )
            for row in filament_rows
        ]
    except ValueError:
        # Legacy or malformed snapshots have no trustworthy per-row result.
        return None

    counts = {"create": 0, "update": 0, "noop": 0, "skipped": 0, "error": 0}
    for row in normalized_rows:
        counts[row.status] += 1
    summary = CatalogCurationApplicationSummary(
        **counts,
        applied=counts["create"] + counts["update"],
        total=len(normalized_rows),
    )
    return CatalogCurationApplication(summary=summary, rows=normalized_rows)


async def _list_proposals(
    db: AsyncSession, offset: int, size: int, *filters, include_application: bool = False
) -> CatalogCurationList:
    total = await db.scalar(
        select(func.count()).select_from(CatalogCurationProposal).where(*filters)
    )
    draft = CatalogCurationProposal.draft
    # Curation evidence and the rest of the batch snapshot stay out of the list query.
    application_rows = (
        CatalogImportBatch.plan_snapshot["rows"].as_json() if include_application else literal(None)
    )
    statement = (
        select(
            CatalogCurationProposal,
            draft["brands"][0]["name"].as_string(),
            func.json_array_length(draft["brands"]).label("brand_count"),
            func.json_array_length(draft["filaments"]),
            CatalogCurationServiceAccount.name,
            application_rows,
        )
        .options(
            load_only(
                *[
                    getattr(CatalogCurationProposal, field)
                    for field in CatalogCurationSummary.model_fields
                ],
                CatalogCurationProposal.rework,
            )
        )
        .outerjoin(
            CatalogCurationServiceAccount,
            CatalogCurationServiceAccount.id
            == func.coalesce(
                CatalogCurationProposal.created_by_service_account_id,
                CatalogCurationProposal.returned_to_service_account_id,
            ),
        )
    )
    if include_application:
        statement = statement.outerjoin(
            CatalogImportBatch,
            CatalogImportBatch.id == CatalogCurationProposal.applied_batch_id,
        )
    rows = (
        await db.execute(
            statement.where(*filters)
            .order_by(CatalogCurationProposal.id.desc())
            .offset(offset)
            .limit(size)
        )
    ).all()
    return CatalogCurationList(
        total=total or 0,
        items=[
            CatalogCurationListItem.model_validate(
                {
                    **CatalogCurationSummary.model_validate(proposal).model_dump(),
                    "brand_name": brand_name,
                    "brand_count": brand_count or 0,
                    "filament_count": filament_count or 0,
                    "author_name": author_name,
                    "rework": proposal.rework,
                    "application_summary": (
                        application.summary.model_dump()
                        if (application := _application_result(application_rows)) is not None
                        else None
                    ),
                }
            )
            for proposal, brand_name, brand_count, filament_count, author_name, application_rows in rows
        ],
    )


@router.get("", response_model=CatalogCurationList)
async def list_proposals(
    admin: Admin, db: Database, offset: int = Query(0, ge=0), size: int = Query(20, ge=1, le=100)
):
    return await _list_proposals(db, offset, size, include_application=True)


@router.get("/{proposal_id}", response_model=CatalogCurationDetail)
async def get_proposal(proposal_id: int, admin: Admin, db: Database):
    proposal = await _proposal(db, proposal_id)
    application_rows = None
    if proposal.applied_batch_id is not None:
        application_rows = await db.scalar(
            select(CatalogImportBatch.plan_snapshot["rows"].as_json()).where(
                CatalogImportBatch.id == proposal.applied_batch_id
            )
        )
    application = _application_result(application_rows)
    rework_rows = (
        await db.execute(
            select(
                CatalogCurationProposal.id,
                CatalogCurationProposal.revision,
                CatalogCurationProposal.status,
                CatalogCurationProposal.rework,
            )
            .where(CatalogCurationProposal.rework["source_id"].as_integer() == proposal_id)
            .order_by(CatalogCurationProposal.id)
        )
    ).all()
    return {
        **CatalogCurationDetail.model_validate(proposal).model_dump(),
        "application": application.model_dump() if application is not None else None,
        "reworks": [
            CatalogCurationReworkLink(
                id=rework_id,
                revision=revision,
                status=status,
                rework=rework,
            ).model_dump()
            for rework_id, revision, status, rework in rework_rows
            if isinstance(rework, dict)
        ],
    }


def _validated_patch(proposal: CatalogCurationProposal, request: CatalogCurationPatch):
    _require_revision(proposal, request.revision)
    changes = request.model_dump(mode="json", exclude_unset=True, exclude={"revision"})
    if any(value is None for value in changes.values()):
        raise_error(422, ERR_CATALOG_CURATION_INVALID)
    data = CatalogCurationCreate.model_validate(
        {
            **{field: getattr(proposal, field) for field in CatalogCurationCreate.model_fields},
            **changes,
        }
    )
    _validate(data)
    if isinstance(proposal.rework, dict):
        # A follow-up can correct the selected materials, never expand the import.
        original_brands = {
            row.get("filament_key"): row.get("brand_key") for row in proposal.draft["filaments"]
        }
        keys = set(proposal.rework["keys"])
        if (
            data.draft.brands != proposal.draft["brands"]
            or data.draft.brand_markets
            or data.draft.filament_markets
            or data.draft.presets
            or len(data.draft.filaments) != len(keys)
            or {row.get("filament_key") for row in data.draft.filaments} != keys
            or any(
                row.get("brand_key") != original_brands[row["filament_key"]]
                for row in data.draft.filaments
            )
            or any(
                fact.filament_key not in keys for fact in [*data.source_facts, *data.unmapped_facts]
            )
        ):
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
    return {name: value for name, value in changes.items() if getattr(proposal, name) != value}


@router.patch("/{proposal_id}", response_model=CatalogCurationDetail)
async def patch_proposal(
    proposal_id: int, request: CatalogCurationPatch, admin: Admin, db: Database
):
    proposal = await _proposal(db, proposal_id)
    effective_changes = _validated_patch(proposal, request)
    if isinstance(proposal.rework, dict) and not effective_changes:
        return proposal
    result = await db.execute(
        update(CatalogCurationProposal)
        .where(
            CatalogCurationProposal.id == proposal_id,
            CatalogCurationProposal.revision == request.revision,
            CatalogCurationProposal.status == "draft",
        )
        .values(
            **effective_changes,
            revision=request.revision + 1,
            updated_at=datetime.now(timezone.utc),
            updated_by_user_id=admin.id,
            updated_by_service_account_id=None,
        )
    )
    if result.rowcount != 1:
        await db.rollback()
        raise_error(409, ERR_CATALOG_CURATION_STALE)
    await db.commit()
    return await _proposal(db, proposal_id)


@router.post(
    "/{source_id}/rework",
    response_model=CatalogCurationDetail,
    status_code=201,
)
async def rework_proposal(
    source_id: int,
    request: CatalogCurationReworkRequest,
    admin: Admin,
    db: Database,
):
    source = await _proposal(db, source_id, lock=True)
    if (
        source.status != "applied"
        or source.applied_batch_id is None
        or source.revision != request.revision
    ):
        raise_error(409, ERR_CATALOG_CURATION_STALE)
    batch = await db.get(CatalogImportBatch, source.applied_batch_id)
    if batch is None:
        raise_error(422, ERR_CATALOG_CURATION_INVALID)
    returned_to = source.created_by_service_account_id if request.action == "return" else None
    if request.action == "return":
        if returned_to is None:
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
        account = await db.get(CatalogCurationServiceAccount, returned_to)
        if (
            account is None
            or account.revoked_at is not None
            or CATALOG_DRAFT not in (account.scopes or [])
        ):
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
        expires_at = account.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise_error(422, ERR_CATALOG_CURATION_INVALID)

    existing = (
        await db.execute(
            select(CatalogCurationProposal.id, CatalogCurationProposal.rework).where(
                CatalogCurationProposal.rework["source_id"].as_integer() == source_id
            )
        )
    ).all()
    target_draft = None
    if request.draft_id is not None:
        if not any(item.id == request.draft_id for item in existing):
            raise_error(409, ERR_CATALOG_CURATION_STALE)
        target_draft = await _proposal(db, request.draft_id, lock=True)
        if target_draft.status != "draft" or target_draft.revision != request.draft_revision:
            raise_error(409, ERR_CATALOG_CURATION_STALE)
        current_keys = set((target_draft.rework or {}).get("keys", []))
        if current_keys != set(request.keys):
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
        if target_draft.created_by_user_id != admin.id:
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
        if request.action == "save" and target_draft.returned_to_service_account_id is not None:
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
        if request.action == "return" and target_draft.returned_to_service_account_id not in {
            None,
            returned_to,
        }:
            raise_error(422, ERR_CATALOG_CURATION_INVALID)
    try:
        payload = await build_rework_payload(
            db,
            source,
            batch,
            request,
            existing=target_draft,
        )
        data = CatalogCurationCreate.model_validate(
            {field: payload[field] for field in CatalogCurationCreate.model_fields}
        )
        _validate(data)
    except (ValueError, TypeError):
        raise_error(422, ERR_CATALOG_CURATION_INVALID)
    overlaps = {
        key
        for proposal in existing
        if target_draft is None or proposal.id != target_draft.id
        for key in proposal.rework.get("keys", [])
    }
    if overlaps.intersection(request.keys):
        raise_error(409, ERR_CATALOG_CURATION_STALE)

    if target_draft is None:
        proposal = CatalogCurationProposal(
            **data.model_dump(mode="json"),
            rework=payload["rework"],
            returned_to_service_account_id=returned_to,
            created_by_user_id=admin.id,
            updated_by_user_id=admin.id,
        )
        db.add(proposal)
    else:
        proposal = target_draft
        proposal.title = data.title
        proposal.draft = data.draft.model_dump(mode="json")
        proposal.evidence = [item.model_dump(mode="json") for item in data.evidence]
        proposal.unmapped_facts = [item.model_dump(mode="json") for item in data.unmapped_facts]
        proposal.source_facts = [item.model_dump(mode="json") for item in data.source_facts]
        proposal.coverage_note = data.coverage_note
        proposal.rework = payload["rework"]
        proposal.returned_to_service_account_id = returned_to
        proposal.revision += 1
        proposal.updated_at = datetime.now(timezone.utc)
        proposal.updated_by_user_id = admin.id
        proposal.updated_by_service_account_id = None
    await db.commit()
    await db.refresh(proposal)
    if request.action == "return":
        await enqueue_if_quotable(db, proposal)
    return proposal


@router.post("/{proposal_id}/preview", response_model=CatalogCurationPreview)
async def preview_proposal(
    proposal_id: int, request: CatalogCurationRevision, admin: Admin, db: Database
):
    proposal = await _proposal(db, proposal_id)
    _require_revision(proposal, request.revision)
    gate = await quote_gate(db, proposal)
    draft, plan = await build_curation_plan(db, proposal, admin_user_id=admin.id, gate=gate)
    summary = summarize(plan)
    facts_by_key: dict[str, list[dict]] = {}
    for fact in gated_source_facts(getattr(proposal, "source_facts", []) or [], gate):
        facts_by_key.setdefault(fact["filament_key"], []).append(fact)
    source_facts_review = []
    for row in proposal.draft.get("filaments", []):
        key = str(row.get("filament_key") or "").strip()
        if row.get("mode") not in {"create", "update"} or row.get("enabled", True) is False:
            continue
        facts = facts_by_key.get(key, [])
        mapped = sum(fact["disposition"] == "mapped" for fact in facts)
        unsupported = sum(fact["disposition"] == "unsupported" for fact in facts)
        unresolved = sum(fact["disposition"] == "unresolved" for fact in facts)
        total = len(facts)
        captured = mapped + unsupported
        coverage_percent = (captured * 100 // total) if total else 0
        source_facts_review.append(
            CatalogSourceFactReview(
                filament_key=key,
                total=total,
                mapped=mapped,
                unsupported=unsupported,
                unresolved=unresolved,
                captured=captured,
                coverage_percent=coverage_percent,
            )
        )
    token, expires = None, None
    if summary["error"] == 0:
        token, expires = issue_confirmation(
            user_id=admin.id,
            draft_hash=proposal_digest(proposal),
            calculated_plan_digest=plan_digest(plan),
        )
    return CatalogCurationPreview(
        proposal_id=proposal.id,
        revision=proposal.revision,
        draft=draft,
        rows=_public_rows(plan),
        summary=summary,
        unmapped_facts=proposal.unmapped_facts,
        source_facts=getattr(proposal, "source_facts", []) or [],
        source_facts_review=source_facts_review,
        confirmation_token=token,
        confirmation_expires_at=expires,
    )


async def _quote_report(
    db: AsyncSession, proposal: CatalogCurationProposal, claims: list | None = None
) -> CatalogQuoteCheckReport:
    if claims is None:
        claims = await proposal_claims(db, proposal)
    states = claim_states(
        claims, await load_checks(db, proposal.id), await load_confirmations(db, proposal.id)
    )
    return CatalogQuoteCheckReport(
        items=[
            CatalogQuoteCheckItem(
                scope=state.claim.scope,
                sheet=state.claim.sheet,
                key=state.claim.key,
                field=state.claim.field,
                status=state.status,
                reason=state.reason,
                url=state.url,
                checked_at=state.checked_at,
                confirmed=state.confirmed,
                gating=state.claim.gating,
            )
            for state in states
            if state.status != VERIFIED
        ],
        summary=CatalogQuoteCheckSummary(**summarize_states(states)),
        job_pending=await job_pending(db, proposal.id),
    )


@router.get("/{proposal_id}/quote-checks", response_model=CatalogQuoteCheckReport)
async def get_quote_checks(proposal_id: int, admin: Admin, db: Database):
    return await _quote_report(db, await _proposal(db, proposal_id))


@router.post(
    "/{proposal_id}/verify-sources", response_model=CatalogQuoteCheckReport, status_code=202
)
async def verify_sources(proposal_id: int, admin: Admin, db: Database):
    """Queue a server-side check of every quote; repeating the request coalesces."""
    proposal = await _proposal(db, proposal_id)
    if not await proposal_claims(db, proposal):
        raise_error(422, ERR_CATALOG_CURATION_NO_QUOTES)
    await enqueue_quote_check(db, proposal_id)
    await db.commit()
    return await _quote_report(db, await _proposal(db, proposal_id))


@router.post(
    "/{proposal_id}/quote-checks/image-confirmation", response_model=CatalogQuoteCheckReport
)
async def confirm_image_claim(
    proposal_id: int, request: CatalogQuoteImageConfirmation, admin: Admin, db: Database
):
    """Record (or withdraw) an administrator's "checked by eye" for one image claim."""
    proposal = await _proposal(db, proposal_id, lock=True)
    if proposal.status != "draft":
        raise_error(409, ERR_CATALOG_CURATION_STALE)
    identity = (request.scope, request.sheet, request.key, request.field)
    claims = await proposal_claims(db, proposal)
    claim = next((item for item in claims if item.identity == identity), None)
    if claim is None:
        raise_error(422, ERR_CATALOG_CURATION_INVALID)
    state = claim_states([claim], await load_checks(db, proposal_id))[0]
    if state.status != "image_only":
        raise_error(422, ERR_CATALOG_CURATION_INVALID)
    confirmations = await load_confirmations(db, proposal_id)
    existing = confirmations.get(identity)
    if request.confirmed:
        if existing is None:
            existing = CatalogImageConfirmation(
                proposal_id=proposal_id,
                scope=request.scope,
                sheet=request.sheet,
                key=request.key,
                field=request.field,
            )
            db.add(existing)
        existing.claim_hash = claim.claim_hash
        existing.confirmed_by_user_id = admin.id
        existing.confirmed_at = datetime.now(timezone.utc)
    elif existing is not None:
        await db.delete(existing)
    await db.commit()
    return await _quote_report(db, await _proposal(db, proposal_id), claims)


@router.post("/{proposal_id}/apply", response_model=CatalogImportApplyResponse)
async def apply_proposal(
    proposal_id: int, request: CatalogCurationApply, admin: Admin, db: Database
):
    try:
        proposal = await _proposal(db, proposal_id, lock=True)
        _require_revision(proposal, request.revision)
        draft, plan = await build_curation_plan(db, proposal, admin_user_id=admin.id)
        verify_confirmation(
            token=request.confirmation_token,
            user_id=admin.id,
            draft_hash=proposal_digest(proposal),
            calculated_plan_digest=plan_digest(plan),
        )
        batch = await apply_plan(db, draft, plan, admin_user_id=admin.id, curation=True)
        applied_filaments = {
            row.get("key"): row.get("target_id")
            for row in batch.plan_snapshot.get("rows", [])
            if row.get("sheet") == "Filaments"
            and row.get("status") not in {"error", "skipped"}
            and row.get("target_id") is not None
        }
        for fact in proposal.unmapped_facts or []:
            action = fact.get("public_action", "none")
            if action == "none":
                continue
            target_id = applied_filaments.get(fact.get("filament_key"))
            if target_id is None:
                # Disabled/skipped materials must never receive public facts.
                continue
            filament = await db.get(Filament, target_id)
            if filament is None:
                raise CatalogMasterImportError(
                    "ERR_CATALOG_IMPORT_STALE", "Filament disappeared"
                )
            properties = list(filament.additional_properties or [])
            property_key = str(fact["property_name"]).strip().casefold()
            kept = [
                item
                for item in properties
                if str(item.get("property_name", "")).strip().casefold() != property_key
            ]
            if action == "publish":
                kept.append(
                    {
                        "property_name": fact["property_name"],
                        "value_summary": fact["value_summary"],
                        "source_urls": [str(url) for url in fact["source_urls"]],
                        "kind": fact["kind"],
                    }
                )
            filament.additional_properties = kept
        batch.plan_snapshot = {
            **batch.plan_snapshot,
            "curation": {
                "proposal_id": proposal.id,
                "revision": proposal.revision,
                "title": proposal.title,
                "draft": proposal.draft,
                "evidence": proposal.evidence,
                "unmapped_facts": proposal.unmapped_facts,
                "source_facts": getattr(proposal, "source_facts", []) or [],
                "coverage_note": proposal.coverage_note,
            },
        }
        proposal.status = "applied"
        proposal.applied_batch_id = batch.id
        proposal.updated_at = datetime.now(timezone.utc)
        proposal.updated_by_user_id = admin.id
        await db.commit()
        return CatalogImportApplyResponse(batch_id=batch.id, summary=batch.summary)
    except CatalogMasterImportError as exc:
        await db.rollback()
        _raise_service_error(exc)
    except IntegrityError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise_error(409, ERR_CATALOG_CURATION_STALE)


async def _service_proposal(
    db: AsyncSession, proposal_id: int, account_id: int, *, lock: bool = False
):
    statement = select(CatalogCurationProposal).where(
        CatalogCurationProposal.id == proposal_id,
        (CatalogCurationProposal.created_by_service_account_id == account_id)
        | (CatalogCurationProposal.returned_to_service_account_id == account_id),
    )
    if lock:
        statement = statement.with_for_update()
    proposal = await db.scalar(statement.execution_options(populate_existing=True))
    if proposal is None:
        raise_error(404, ERR_CATALOG_CURATION_NOT_FOUND)
    return proposal


@service_router.post("", response_model=CatalogCurationDetail, status_code=201)
async def service_create_proposal(
    data: CatalogCurationCreate, account: ServiceAccount, db: Database
):
    _validate(data)
    proposal = CatalogCurationProposal(
        **data.model_dump(mode="json"),
        created_by_service_account_id=account.id,
        updated_by_service_account_id=account.id,
    )
    db.add(proposal)
    await db.commit()
    await db.refresh(proposal)
    await enqueue_if_quotable(db, proposal)
    return proposal


@service_router.get("", response_model=CatalogCurationList)
async def service_list_proposals(
    account: ServiceAccount,
    db: Database,
    offset: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
):
    return await _list_proposals(
        db,
        offset,
        size,
        (CatalogCurationProposal.created_by_service_account_id == account.id)
        | (CatalogCurationProposal.returned_to_service_account_id == account.id),
    )


@service_router.get("/{proposal_id}", response_model=CatalogCurationDetail)
async def service_get_proposal(
    proposal_id: int, account: ServiceAccount, db: Database
):
    return await _service_proposal(db, proposal_id, account.id)


@service_router.patch("/{proposal_id}", response_model=CatalogCurationDetail)
async def service_patch_proposal(
    proposal_id: int,
    request: CatalogCurationPatch,
    account: ServiceAccount,
    db: Database,
):
    proposal = await _service_proposal(db, proposal_id, account.id)
    effective_changes = _validated_patch(proposal, request)
    if isinstance(proposal.rework, dict) and not effective_changes:
        return proposal
    result = await db.execute(
        update(CatalogCurationProposal)
        .where(
            CatalogCurationProposal.id == proposal_id,
            (CatalogCurationProposal.created_by_service_account_id == account.id)
            | (CatalogCurationProposal.returned_to_service_account_id == account.id),
            CatalogCurationProposal.revision == request.revision,
            CatalogCurationProposal.status == "draft",
        )
        .values(
            **effective_changes,
            revision=request.revision + 1,
            updated_at=datetime.now(timezone.utc),
            updated_by_user_id=None,
            updated_by_service_account_id=account.id,
            rework=(
                {
                    **proposal.rework,
                    "state": "ready",
                    "version": proposal.rework.get("version", 1) + 1,
                }
                if isinstance(proposal.rework, dict) and effective_changes
                else proposal.rework
            ),
        )
    )
    if result.rowcount != 1:
        await db.rollback()
        raise_error(409, ERR_CATALOG_CURATION_STALE)
    await db.commit()
    proposal = await _service_proposal(db, proposal_id, account.id)
    await enqueue_if_quotable(db, proposal)
    return proposal
