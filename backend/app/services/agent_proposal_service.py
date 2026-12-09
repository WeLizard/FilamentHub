"""Filing agent proposals and closing them through the administrator's actions.

An agent files; only an administrator closes. Kinds that prepare an action
(reply, broadcast, correction) are accepted inside that action's transaction,
so "accepted" always means the action really happened.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_scopes import CAMPAIGN_PROPOSALS_PER_DAY, PROPOSALS_PER_DAY
from app.core.errors import (
    ERR_AGENT_PROPOSAL_INVALID,
    ERR_AGENT_PROPOSAL_LIMIT,
    ERR_AGENT_PROPOSAL_NOT_FOUND,
    ERR_AGENT_PROPOSAL_NOT_PENDING,
    raise_error,
)
from app.models.agent_proposal import AgentProposal
from app.models.feedback import Feedback
from app.models.filament_correction_request import FilamentCorrectionRequest
from app.models.orca_schema_observation import OrcaSchemaObservation
from app.models.user import User

# A draft nobody looked at for a month describes a situation that has moved on.
PROPOSAL_TTL = timedelta(days=30)

# kind -> (target_type, model holding the target, request field with its id)
_TARGETS = {
    "feedback_reply": ("feedback", Feedback, "feedback_id"),
    "correction_resolution": ("correction_request", FilamentCorrectionRequest, "correction_request_id"),
    "orca_schema_placement": ("orca_schema_observation", OrcaSchemaObservation, "observation_id"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _target(data) -> tuple[str | None, str | None]:
    if data.kind in _TARGETS:
        target_type, _, field = _TARGETS[data.kind]
        return target_type, str(getattr(data, field))
    if data.kind == "log_issue":
        # The groups expire from Redis within 14 days; the first one names the issue.
        return "log_group", data.payload.fingerprints[0]
    return None, None


async def _check_limits(db: AsyncSession, account_id: int, kind: str) -> None:
    since = _now() - timedelta(days=1)
    recent = select(func.count(AgentProposal.id)).where(
        AgentProposal.created_by_service_account_id == account_id,
        AgentProposal.created_at >= since,
    )
    if (await db.scalar(recent) or 0) >= PROPOSALS_PER_DAY:
        raise_error(429, ERR_AGENT_PROPOSAL_LIMIT, params={"limit": PROPOSALS_PER_DAY})
    if kind == "campaign":
        campaigns = await db.scalar(recent.where(AgentProposal.kind == "campaign"))
        if (campaigns or 0) >= CAMPAIGN_PROPOSALS_PER_DAY:
            raise_error(429, ERR_AGENT_PROPOSAL_LIMIT, params={"limit": CAMPAIGN_PROPOSALS_PER_DAY})


async def _existing(db: AsyncSession, account_id: int, key: str) -> AgentProposal | None:
    return await db.scalar(
        select(AgentProposal).where(
            AgentProposal.created_by_service_account_id == account_id,
            AgentProposal.idempotency_key == key,
        )
    )


async def file_proposal(db: AsyncSession, account_id: int, data) -> tuple[AgentProposal, bool]:
    """Store a proposal; returns it and whether it is new (False on a repeat)."""
    if (found := await _existing(db, account_id, data.idempotency_key)) is not None:
        return found, False

    target_type, target_ref = _target(data)
    if data.kind in _TARGETS:
        _, model, field = _TARGETS[data.kind]
        if await db.get(model, getattr(data, field)) is None:
            raise_error(404, ERR_AGENT_PROPOSAL_INVALID, params={"reason": "target_missing"})
    await _check_limits(db, account_id, data.kind)

    if target_type is not None:
        # A newer reading of the same thread replaces the older draft.
        await db.execute(
            update(AgentProposal)
            .where(
                AgentProposal.created_by_service_account_id == account_id,
                AgentProposal.kind == data.kind,
                AgentProposal.target_type == target_type,
                AgentProposal.target_ref == target_ref,
                AgentProposal.status == "pending",
            )
            .values(status="superseded")
        )
    proposal = AgentProposal(
        kind=data.kind,
        target_type=target_type,
        target_ref=target_ref,
        payload=data.payload.model_dump(mode="json"),
        rationale=data.rationale.strip(),
        evidence=list(data.evidence),
        status="pending",
        created_by_service_account_id=account_id,
        idempotency_key=data.idempotency_key,
    )
    db.add(proposal)
    try:
        await db.commit()
    except IntegrityError:
        # Two retries raced; the other one stored it.
        await db.rollback()
        found = await _existing(db, account_id, data.idempotency_key)
        if found is None:
            raise
        return found, False
    await db.refresh(proposal)
    return proposal, True


async def expire_stale(db: AsyncSession) -> None:
    """Mark month-old pending drafts expired; cheap, run before the admin reads the queue."""
    result = await db.execute(
        update(AgentProposal)
        .where(AgentProposal.status == "pending", AgentProposal.created_at < _now() - PROPOSAL_TTL)
        .values(status="expired")
    )
    if result.rowcount:
        await db.commit()


async def lock_pending(
    db: AsyncSession, proposal_id: int, *, kind: str | None = None, target_ref: str | None = None
) -> AgentProposal:
    """Lock a pending proposal; with kind and target, check it belongs to that action."""
    proposal = await db.scalar(
        select(AgentProposal).where(AgentProposal.id == proposal_id).with_for_update()
    )
    if proposal is None:
        raise_error(404, ERR_AGENT_PROPOSAL_NOT_FOUND)
    if kind is not None and proposal.kind != kind:
        raise_error(400, ERR_AGENT_PROPOSAL_INVALID, params={"reason": "kind_mismatch"})
    if target_ref is not None and proposal.target_ref != target_ref:
        raise_error(400, ERR_AGENT_PROPOSAL_INVALID, params={"reason": "target_mismatch"})
    if proposal.status != "pending":
        raise_error(409, ERR_AGENT_PROPOSAL_NOT_PENDING)
    return proposal


def close(proposal: AgentProposal, admin: User, status: str, note: str | None = None) -> None:
    """Record the administrator's decision; the caller commits."""
    proposal.status = status
    proposal.review_note = note
    proposal.reviewed_by_user_id = admin.id
    proposal.reviewed_at = _now()


async def accept_for_action(
    db: AsyncSession, proposal_id: int | None, *, kind: str, target_ref: str | None, admin: User
) -> None:
    """Accept the proposal an action came from, inside that action's transaction."""
    if proposal_id is None:
        return
    proposal = await lock_pending(db, proposal_id, kind=kind, target_ref=target_ref)
    close(proposal, admin, "accepted")


async def accept_sent_campaign(db: AsyncSession, campaign_public_id: str, admin: User) -> None:
    """A broadcast prepared from a proposal was confirmed: the proposal is done."""
    proposals = await db.scalars(
        select(AgentProposal)
        .where(
            AgentProposal.kind == "campaign",
            AgentProposal.status == "pending",
            AgentProposal.result_ref == campaign_public_id,
        )
        .with_for_update()
    )
    for proposal in proposals:
        close(proposal, admin, "accepted")
