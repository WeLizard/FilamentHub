"""The administrator's queue of agent proposals: read, reject, accept advice.

Proposals that prepare an action (a reply, a broadcast, a correction) are not
accepted here: the administrator opens them in that action's own screen, and
the action accepts them when it really happens. A brand logo is accepted here:
accepting stores it as the brand's logo. Several can be accepted at once.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_admin_user
from app.core.errors import ERR_AGENT_PROPOSAL_INVALID, ERR_AGENT_PROPOSAL_NOT_FOUND, raise_error
from app.db.session import get_db
from app.models.agent_proposal import AgentProposal
from app.models.brand import Brand
from app.models.catalog_curation_service_account import CatalogCurationServiceAccount
from app.models.feedback import Feedback
from app.models.filament_correction_request import FilamentCorrectionRequest
from app.models.orca_schema_observation import OrcaSchemaObservation
from app.models.user import User
from app.schemas.agent_proposal import (
    ACTION_KINDS,
    AdminAgentProposal,
    AdminAgentProposalList,
    AdminProposalAccept,
    AdminProposalAcceptBatch,
    AdminProposalBatchFailure,
    AdminProposalBatchResult,
    AdminProposalReject,
    ProposalKind,
    ProposalStatus,
)
from app.services import agent_proposal_service
from app.services.brand_logo_assets import read_logo_display

router = APIRouter(prefix="/admin/agent/proposals", tags=["admin", "agent"])
Admin = Annotated[User, Depends(get_current_admin_user)]
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]

# target_type -> (model, column naming the target for a person)
_LABELS = {
    "feedback": (Feedback, Feedback.subject),
    "correction_request": (FilamentCorrectionRequest, FilamentCorrectionRequest.filament_name),
    "orca_schema_observation": (OrcaSchemaObservation, OrcaSchemaObservation.field_name),
    "brand": (Brand, Brand.name),
}


async def _target_labels(db: AsyncSession, proposals: list[AgentProposal]) -> dict[tuple[str, str], str]:
    """One query per target type for the whole page, not one per row."""
    labels: dict[tuple[str, str], str] = {}
    for target_type, (model, column) in _LABELS.items():
        ids = {int(p.target_ref) for p in proposals if p.target_type == target_type and p.target_ref}
        if not ids:
            continue
        rows = await db.execute(select(model.id, column).where(model.id.in_(ids)))
        labels.update({(target_type, str(row_id)): label for row_id, label in rows})
    return labels


async def _admin_items(db: AsyncSession, proposals: list[AgentProposal]) -> list[AdminAgentProposal]:
    account_ids = {p.created_by_service_account_id for p in proposals}
    reviewer_ids = {p.reviewed_by_user_id for p in proposals if p.reviewed_by_user_id}
    agents = {
        row.id: row.name
        for row in (await db.execute(
            select(CatalogCurationServiceAccount.id, CatalogCurationServiceAccount.name)
            .where(CatalogCurationServiceAccount.id.in_(account_ids))
        ))
    } if account_ids else {}
    reviewers = {
        row.id: row.full_name or row.username
        for row in (await db.execute(
            select(User.id, User.full_name, User.username).where(User.id.in_(reviewer_ids))
        ))
    } if reviewer_ids else {}
    labels = await _target_labels(db, proposals)
    brand_ids = {int(p.target_ref) for p in proposals if p.kind == "brand_logo" and p.target_ref}
    current_logos = {
        row.id: row.logo_url
        for row in (await db.execute(select(Brand.id, Brand.logo_url).where(Brand.id.in_(brand_ids))))
    } if brand_ids else {}
    return [
        AdminAgentProposal(
            id=p.id,
            kind=p.kind,
            status=p.status,
            target_type=p.target_type,
            target_ref=p.target_ref,
            payload=p.payload,
            rationale=p.rationale,
            evidence=p.evidence or [],
            review_note=p.review_note,
            reviewed_at=p.reviewed_at,
            idempotency_key=p.idempotency_key,
            created_at=p.created_at,
            agent_name=agents.get(p.created_by_service_account_id, ""),
            target_label=labels.get((p.target_type or "", p.target_ref or "")),
            reviewed_by_name=reviewers.get(p.reviewed_by_user_id),
            result_ref=p.result_ref,
            **_logo_fields(p, current_logos),
        )
        for p in proposals
    ]


def _logo_fields(proposal: AgentProposal, current_logos: dict[int, str | None]) -> dict:
    if proposal.kind != "brand_logo":
        return {}
    pending = proposal.status == "pending" and agent_proposal_service.display_path(proposal) is not None
    current = current_logos.get(int(proposal.target_ref or 0))
    display = read_logo_display(current)
    return {
        "preview_url": f"/api/v1/admin/agent/proposals/{proposal.id}/logo" if pending else None,
        "preview_background": proposal.payload.get("background"),
        "current_logo_url": display.url if display else current,
        "current_logo_background": display.background if display else None,
    }


async def _one(db: AsyncSession, proposal: AgentProposal) -> AdminAgentProposal:
    return (await _admin_items(db, [proposal]))[0]


@router.get("", response_model=AdminAgentProposalList)
async def list_agent_proposals(
    admin: Admin,
    db: Database,
    kind: ProposalKind | None = None,
    status: ProposalStatus | Literal["all"] = "pending",
    offset: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
) -> AdminAgentProposalList:
    del admin
    await agent_proposal_service.expire_stale(db)
    statement = select(AgentProposal)
    if kind is not None:
        statement = statement.where(AgentProposal.kind == kind)
    if status != "all":
        statement = statement.where(AgentProposal.status == status)
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    pending = await db.scalar(
        select(func.count(AgentProposal.id)).where(AgentProposal.status == "pending")
    )
    proposals = list(
        await db.scalars(
            statement.order_by(AgentProposal.created_at.desc(), AgentProposal.id.desc())
            .offset(offset)
            .limit(size)
        )
    )
    return AdminAgentProposalList(
        total=total or 0,
        pending=pending or 0,
        offset=offset,
        size=size,
        items=await _admin_items(db, proposals),
    )


@router.post("/{proposal_id}/reject", response_model=AdminAgentProposal)
async def reject_agent_proposal(
    proposal_id: int, data: AdminProposalReject, admin: Admin, db: Database
) -> AdminAgentProposal:
    """Decline with a reason the agent reads on its next run."""
    proposal = await agent_proposal_service.lock_pending(db, proposal_id)
    agent_proposal_service.close(proposal, admin, "rejected", data.note)
    await db.commit()
    agent_proposal_service.discard_media([proposal.payload])
    await db.refresh(proposal)
    return await _one(db, proposal)


async def _accept(db: AsyncSession, proposal_id: int, admin: User, note: str | None) -> AgentProposal:
    proposal = await agent_proposal_service.lock_pending(db, proposal_id)
    if proposal.kind in ACTION_KINDS:
        raise_error(400, ERR_AGENT_PROPOSAL_INVALID, params={"reason": "action_required"})
    if proposal.kind == "brand_logo":
        await agent_proposal_service.accept_brand_logo(db, proposal, admin, note)
    else:
        agent_proposal_service.close(proposal, admin, "accepted", note)
        await db.commit()
    await db.refresh(proposal)
    return proposal


@router.post("/{proposal_id}/accept", response_model=AdminAgentProposal)
async def accept_agent_proposal(
    proposal_id: int, data: AdminProposalAccept, admin: Admin, db: Database
) -> AdminAgentProposal:
    """Accept advice (Orca field placement, a log issue) or a brand logo, which is then set."""
    note = data.note.strip() if data.note and data.note.strip() else None
    return await _one(db, await _accept(db, proposal_id, admin, note))


@router.post("/accept", response_model=AdminProposalBatchResult)
async def accept_agent_proposals(
    data: AdminProposalAcceptBatch, admin: Admin, db: Database
) -> AdminProposalBatchResult:
    """Accept the selected proposals one by one; one that fails does not stop the rest."""
    accepted: list[int] = []
    failed: list[AdminProposalBatchFailure] = []
    for proposal_id in dict.fromkeys(data.ids):
        try:
            await _accept(db, proposal_id, admin, None)
        except HTTPException as exc:
            await db.rollback()
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            failed.append(AdminProposalBatchFailure(id=proposal_id, code=str(detail.get("code", ERR_AGENT_PROPOSAL_INVALID))))
        else:
            accepted.append(proposal_id)
    return AdminProposalBatchResult(accepted=accepted, failed=failed)


@router.get("/{proposal_id}/logo", response_class=FileResponse)
async def agent_proposal_logo(proposal_id: int, admin: Admin, db: Database) -> FileResponse:
    """The prepared preview of a pending brand logo; never public."""
    del admin
    proposal = await db.get(AgentProposal, proposal_id)
    path = agent_proposal_service.display_path(proposal) if proposal is not None else None
    if path is None:
        raise_error(404, ERR_AGENT_PROPOSAL_NOT_FOUND)
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=3600"})

