"""Routes for an agent key: feedback, correction requests, Orca schema, logs, proposals.

Every read route needs one scope, returns pages of at most 100 rows and passes
user-written text through `redact`. Reading never touches the admin inbox state
(unread counters, statuses, read marks). The only write is filing a proposal for
an administrator; nothing an agent sends reaches users.
"""

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response, status
from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.agent_scopes import (
    CORRECTIONS_READ,
    FEEDBACK_READ,
    LOGS_READ,
    ORCA_SCHEMA_READ,
    PROPOSALS_WRITE,
)
from app.core.dependencies import require_service_scope
from app.core.errors import (
    ERR_AGENT_LOG_GROUP_NOT_FOUND,
    ERR_AGENT_LOGS_UNAVAILABLE,
    ERR_AGENT_PROPOSAL_NOT_FOUND,
    ERR_FEEDBACK_NOT_FOUND,
    raise_error,
)
from app.core.field_encryption import decrypt_field
from app.db.session import get_db
from app.models import (
    AgentProposal,
    CatalogCurationServiceAccount,
    Feedback,
    FeedbackMessage,
    FeedbackStatus,
    FeedbackType,
    FilamentCorrectionRequest,
    OrcaSchemaObservation,
    User,
)
from app.models.feedback import FeedbackMessageAttachment
from app.schemas.agent_proposal import (
    AgentProposalCreate,
    AgentProposalList,
    AgentProposalOut,
    ProposalKind,
    ProposalStatus,
)
from app.schemas.agent_service import (
    AgentCorrectionRequest,
    AgentCorrectionRequestList,
    AgentFeedbackItem,
    AgentFeedbackList,
    AgentFeedbackMessage,
    AgentFeedbackThread,
    AgentLogGroup,
    AgentLogGroupDetail,
    AgentLogGroupList,
    AgentLogSample,
    AgentLogStatus,
    AgentOrcaSchemaObservation,
    AgentOrcaSchemaObservationList,
    AgentPluginLog,
)
from app.services import agent_log_sink, agent_proposal_service
from app.services.agent_access_log import note_result, set_row_count
from app.services.agent_redaction import redact, redact_value

router = APIRouter(prefix="/service", tags=["agent-service"])
Database = Annotated[AsyncSession, Depends(get_db, scope="function")]
FeedbackReader = Annotated[
    CatalogCurationServiceAccount, Depends(require_service_scope(FEEDBACK_READ), scope="function")
]
CorrectionsReader = Annotated[
    CatalogCurationServiceAccount, Depends(require_service_scope(CORRECTIONS_READ), scope="function")
]
SchemaReader = Annotated[
    CatalogCurationServiceAccount, Depends(require_service_scope(ORCA_SCHEMA_READ), scope="function")
]
LogsReader = Annotated[CatalogCurationServiceAccount, Depends(require_service_scope(LOGS_READ), scope="function")]
ProposalWriter = Annotated[
    CatalogCurationServiceAccount, Depends(require_service_scope(PROPOSALS_WRITE), scope="function")
]
Offset = Annotated[int, Query(ge=0)]
Size = Annotated[int, Query(ge=1, le=100)]
UpdatedSince = Annotated[datetime | None, Query()]


async def _page(db: AsyncSession, statement: Select, offset: int, size: int) -> tuple[int, list]:
    total = await db.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
    rows = (await db.execute(statement.offset(offset).limit(size))).all()
    return int(total or 0), rows


# --- Feedback -------------------------------------------------------------------

_message_count = (
    select(func.count(FeedbackMessage.id))
    .where(FeedbackMessage.feedback_id == Feedback.id)
    .correlate(Feedback)
    .scalar_subquery()
)
_attachment_count = (
    select(func.count(FeedbackMessageAttachment.id))
    .join(FeedbackMessage, FeedbackMessage.id == FeedbackMessageAttachment.message_id)
    .where(FeedbackMessage.feedback_id == Feedback.id)
    .correlate(Feedback)
    .scalar_subquery()
)
_message_has_log = exists().where(
    FeedbackMessage.feedback_id == Feedback.id, FeedbackMessage.plugin_log_size.is_not(None)
)
_admin_replied = exists().where(
    FeedbackMessage.feedback_id == Feedback.id, FeedbackMessage.author_type == "admin"
)
# Lets the agent pick threads waiting for an answer without opening every one.
_last_author = (
    select(FeedbackMessage.author_type)
    .where(FeedbackMessage.feedback_id == Feedback.id)
    .order_by(FeedbackMessage.created_at.desc(), FeedbackMessage.id.desc())
    .limit(1)
    .correlate(Feedback)
    .scalar_subquery()
)

# Country and interface language decide the language of a reply or broadcast.
_user_country = (
    select(User.country).where(User.id == Feedback.user_id).correlate(Feedback).scalar_subquery()
)
_user_language = (
    select(User.legal_acceptance_language)
    .where(User.id == Feedback.user_id)
    .correlate(Feedback)
    .scalar_subquery()
)


def _feedback_item(
    feedback: Feedback,
    messages: int,
    attachments: int,
    log: bool,
    replied: bool,
    last: str | None,
    country: str | None,
    language: str | None,
):
    if last is None:  # threads older than the message table
        last = "admin" if feedback.admin_response else "user"
    return AgentFeedbackItem(
        id=feedback.id,
        type=feedback.type.value,
        status=feedback.status.value,
        source=feedback.source,
        source_url=redact(feedback.source_url),
        user_id=feedback.user_id,
        subject=redact(feedback.subject) or "",
        message_length=len(feedback.message or ""),
        message_count=messages,
        attachment_count=attachments,
        has_plugin_log=bool(feedback.plugin_log_size) or log,
        has_admin_reply=feedback.admin_response is not None or replied,
        last_author="admin" if last == "admin" else "user",
        user_country=country.upper() if country else None,
        user_language=language[:2].lower() if language else None,
        created_at=feedback.created_at,
        updated_at=feedback.updated_at,
    )


def _feedback_rows():
    return select(
        Feedback,
        _message_count,
        _attachment_count,
        _message_has_log,
        _admin_replied,
        _last_author,
        _user_country,
        _user_language,
    )


@router.get("/feedback", response_model=AgentFeedbackList)
async def list_feedback(
    request: Request,
    account: FeedbackReader,
    db: Database,
    offset: Offset = 0,
    size: Size = 50,
    feedback_status: Annotated[FeedbackStatus | None, Query(alias="status")] = None,
    feedback_type: Annotated[FeedbackType | None, Query(alias="type")] = None,
    source: Annotated[str | None, Query(max_length=50)] = None,
    updated_since: UpdatedSince = None,
) -> AgentFeedbackList:
    del account
    statement = _feedback_rows().order_by(Feedback.updated_at.desc(), Feedback.id.desc())
    if feedback_status is not None:
        statement = statement.where(Feedback.status == feedback_status)
    if feedback_type is not None:
        statement = statement.where(Feedback.type == feedback_type)
    if source is not None:
        statement = statement.where(Feedback.source == source)
    if updated_since is not None:
        statement = statement.where(Feedback.updated_at >= updated_since)
    total, rows = await _page(db, statement, offset, size)
    set_row_count(request, len(rows))
    return AgentFeedbackList(
        total=total,
        offset=offset,
        size=size,
        items=[_feedback_item(*row) for row in rows],
    )


@router.get("/feedback/{feedback_id}", response_model=AgentFeedbackThread)
async def read_feedback(
    request: Request, feedback_id: int, account: FeedbackReader, db: Database
) -> AgentFeedbackThread:
    del account
    row = (
        await db.execute(
            _feedback_rows()
            .options(selectinload(Feedback.messages).selectinload(FeedbackMessage.attachments))
            .where(Feedback.id == feedback_id)
        )
    ).first()
    if row is None:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_FEEDBACK_NOT_FOUND)
    feedback = row[0]
    messages = [
        AgentFeedbackMessage(
            id=message.id,
            author="admin" if message.author_type == "admin" else "user",
            text=redact(message.message) or "",
            attachment_count=len(message.attachments),
            has_plugin_log=message.plugin_log_size is not None,
            created_at=message.created_at,
        )
        for message in feedback.messages
    ]
    if not messages:
        # Threads older than the message table keep their text on the feedback row.
        messages.append(
            AgentFeedbackMessage(
                id=None, author="user", text=redact(feedback.message) or "",
                attachment_count=0, has_plugin_log=bool(feedback.plugin_log_size),
                created_at=feedback.created_at,
            )
        )
        if feedback.admin_response:
            messages.append(
                AgentFeedbackMessage(
                    id=None, author="admin", text=redact(feedback.admin_response) or "",
                    attachment_count=0, has_plugin_log=False,
                    created_at=feedback.admin_response_at or feedback.updated_at,
                )
            )
    set_row_count(request, len(messages))
    return AgentFeedbackThread(**_feedback_item(*row).model_dump(), messages=messages)


@router.get("/feedback/{feedback_id}/plugin-log", response_model=AgentPluginLog)
async def read_feedback_plugin_log(
    feedback_id: int,
    account: FeedbackReader,
    db: Database,
    message_id: Annotated[int | None, Query(ge=1)] = None,
) -> AgentPluginLog:
    """The log attached to the request itself, or to one reply with `message_id`."""
    del account
    if message_id is None:
        stored = await db.scalar(select(Feedback.plugin_log).where(Feedback.id == feedback_id))
    else:
        stored = await db.scalar(
            select(FeedbackMessage.plugin_log).where(
                FeedbackMessage.feedback_id == feedback_id, FeedbackMessage.id == message_id
            )
        )
    if not stored:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_FEEDBACK_NOT_FOUND)
    text = decrypt_field(stored)
    return AgentPluginLog(
        feedback_id=feedback_id,
        message_id=message_id,
        size_bytes=len(text.encode("utf-8")),
        text=redact(text) or "",
    )


# --- Filament correction requests -----------------------------------------------


@router.get("/catalog/correction-requests", response_model=AgentCorrectionRequestList)
async def list_correction_requests(
    request: Request,
    account: CorrectionsReader,
    db: Database,
    offset: Offset = 0,
    size: Size = 50,
    request_status: Annotated[
        Literal["pending", "applied", "rejected"] | None, Query(alias="status")
    ] = None,
    updated_since: UpdatedSince = None,
) -> AgentCorrectionRequestList:
    del account
    statement = select(FilamentCorrectionRequest).order_by(
        FilamentCorrectionRequest.created_at.desc(), FilamentCorrectionRequest.id.desc()
    )
    if request_status is not None:
        statement = statement.where(FilamentCorrectionRequest.status == request_status)
    if updated_since is not None:
        statement = statement.where(
            or_(
                FilamentCorrectionRequest.created_at >= updated_since,
                FilamentCorrectionRequest.resolved_at >= updated_since,
            )
        )
    total, rows = await _page(db, statement, offset, size)
    set_row_count(request, len(rows))
    return AgentCorrectionRequestList(
        total=total,
        offset=offset,
        size=size,
        items=[
            AgentCorrectionRequest(
                id=item.id,
                filament_id=item.filament_id,
                filament_name=item.filament_name,
                link=redact(item.link),
                request_message=redact(item.request_message) or "",
                source_urls=[redact(url) or "" for url in item.source_urls or []],
                original_color_hex=item.original_color_hex,
                original_transparency=item.original_transparency,
                status=item.status,
                resolution_reason=redact(item.resolution_reason),
                created_at=item.created_at,
                resolved_at=item.resolved_at,
            )
            for (item,) in rows
        ],
    )


# --- OrcaSlicer schema observations ---------------------------------------------


@router.get("/orca-schema/observations", response_model=AgentOrcaSchemaObservationList)
async def list_orca_schema_observations(
    request: Request,
    account: SchemaReader,
    db: Database,
    offset: Offset = 0,
    size: Size = 50,
    observation_status: Annotated[Literal["new", "reviewed"] | None, Query(alias="status")] = None,
    scope: Annotated[str | None, Query(max_length=20)] = None,
    updated_since: UpdatedSince = None,
) -> AgentOrcaSchemaObservationList:
    del account
    statement = select(OrcaSchemaObservation).order_by(
        OrcaSchemaObservation.last_seen_at.desc(), OrcaSchemaObservation.id.desc()
    )
    if observation_status is not None:
        statement = statement.where(OrcaSchemaObservation.status == observation_status)
    if scope is not None:
        statement = statement.where(OrcaSchemaObservation.scope == scope)
    if updated_since is not None:
        statement = statement.where(
            or_(
                OrcaSchemaObservation.last_seen_at >= updated_since,
                and_(
                    OrcaSchemaObservation.reviewed_at.is_not(None),
                    OrcaSchemaObservation.reviewed_at >= updated_since,
                ),
            )
        )
    total, rows = await _page(db, statement, offset, size)
    set_row_count(request, len(rows))
    return AgentOrcaSchemaObservationList(
        total=total,
        offset=offset,
        size=size,
        items=[
            AgentOrcaSchemaObservation(
                id=item.id,
                scope=item.scope,
                field_name=item.field_name,
                value_shape=item.value_shape,
                sample_value=redact_value(item.sample_value),
                status=item.status,
                occurrences=item.occurrences,
                registry_version=item.registry_version,
                first_source=item.first_source,
                last_source=item.last_source,
                first_seen_at=item.first_seen_at,
                last_seen_at=item.last_seen_at,
                reviewed_at=item.reviewed_at,
            )
            for (item,) in rows
        ],
    )


# --- Server and browser errors ---------------------------------------------------

LOG_RETENTION = timedelta(seconds=agent_log_sink.RETENTION_SECONDS)
Since = Annotated[datetime | None, Query(description="Default: 24 hours ago; at most 14 days.")]
Fingerprint = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]


def _since(value: datetime | None) -> datetime:
    now = datetime.now(timezone.utc)
    if value is None:
        return now - timedelta(hours=24)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return max(value, now - LOG_RETENTION)


def _logs_unavailable(exc: Exception) -> None:
    # Redis down, or not configured (CI runs with memory://).
    del exc
    raise_error(status.HTTP_503_SERVICE_UNAVAILABLE, ERR_AGENT_LOGS_UNAVAILABLE)


@router.get("/logs/groups", response_model=AgentLogGroupList)
async def list_log_groups(
    request: Request,
    account: LogsReader,
    since: Since = None,
    level: Annotated[Literal["WARNING", "ERROR", "CRITICAL"] | None, Query()] = None,
    include_noise: bool = False,
    offset: Offset = 0,
    size: Size = 50,
) -> AgentLogGroupList:
    """Groups seen since `since`, most frequent first; `level` is the minimum level."""
    del account
    start = _since(since)
    try:
        groups = await agent_log_sink.read_groups(
            await agent_log_sink.recent_fingerprints(start), start
        )
    except Exception as exc:  # noqa: BLE001
        _logs_unavailable(exc)
    minimum = agent_log_sink.LEVELS[level] if level else 0
    groups = [
        group
        for group in groups
        if agent_log_sink.LEVELS.get(group["level"], 0) >= minimum
        and (include_noise or not group["noise"])
    ]
    groups.sort(key=lambda group: (group["count"], group["last_seen_at"]), reverse=True)
    page = groups[offset:offset + size]
    set_row_count(request, len(page))
    return AgentLogGroupList(
        total=len(groups),
        offset=offset,
        size=size,
        since=start,
        items=[AgentLogGroup(**group) for group in page],
    )


@router.get("/logs/groups/{fingerprint}", response_model=AgentLogGroupDetail)
async def read_log_group(
    request: Request, fingerprint: Fingerprint, account: LogsReader, since: Since = None
) -> AgentLogGroupDetail:
    """One group and its latest examples, scrubbed, with tracebacks."""
    del account
    start = _since(since)
    try:
        groups = await agent_log_sink.read_groups([fingerprint], start)
        samples = await agent_log_sink.read_samples(fingerprint) if groups else []
    except Exception as exc:  # noqa: BLE001
        _logs_unavailable(exc)
    if not groups:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_AGENT_LOG_GROUP_NOT_FOUND)
    set_row_count(request, len(samples))
    return AgentLogGroupDetail(
        **groups[0], samples=[AgentLogSample(**sample) for sample in samples]
    )


@router.get("/logs/status", response_model=AgentLogStatus)
async def log_status(account: LogsReader) -> AgentLogStatus:
    """Whether the sink is writing: stream length, groups, dropped events, revision."""
    del account
    try:
        return AgentLogStatus(**await agent_log_sink.read_status())
    except Exception as exc:  # noqa: BLE001
        _logs_unavailable(exc)


# --- Proposals --------------------------------------------------------------------


def _proposal_out(proposal: AgentProposal) -> AgentProposalOut:
    return AgentProposalOut.model_validate(proposal, from_attributes=True)


@router.post("/proposals", response_model=AgentProposalOut, status_code=status.HTTP_201_CREATED)
async def create_proposal(
    request: Request,
    response: Response,
    data: Annotated[AgentProposalCreate, Body()],
    account: ProposalWriter,
    db: Database,
) -> AgentProposalOut:
    """File a draft for an administrator. The same idempotency_key returns the first one."""
    proposal, created = await agent_proposal_service.file_proposal(db, account.id, data)
    code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    response.status_code = code
    note_result(request, object_ref=f"proposal_id={proposal.id}", status_code=code)
    return _proposal_out(proposal)


@router.get("/proposals", response_model=AgentProposalList)
async def list_proposals(
    request: Request,
    account: ProposalWriter,
    db: Database,
    offset: Offset = 0,
    size: Size = 50,
    kind: ProposalKind | None = None,
    proposal_status: Annotated[ProposalStatus | None, Query(alias="status")] = None,
    updated_since: UpdatedSince = None,
) -> AgentProposalList:
    """Your own proposals, newest first, with the administrator's decision and note."""
    statement = (
        select(AgentProposal)
        .where(AgentProposal.created_by_service_account_id == account.id)
        .order_by(AgentProposal.created_at.desc(), AgentProposal.id.desc())
    )
    if kind is not None:
        statement = statement.where(AgentProposal.kind == kind)
    if proposal_status is not None:
        statement = statement.where(AgentProposal.status == proposal_status)
    if updated_since is not None:
        statement = statement.where(
            or_(AgentProposal.created_at >= updated_since, AgentProposal.reviewed_at >= updated_since)
        )
    total, rows = await _page(db, statement, offset, size)
    set_row_count(request, len(rows))
    return AgentProposalList(
        total=total, offset=offset, size=size, items=[_proposal_out(row[0]) for row in rows]
    )


@router.get("/proposals/{proposal_id}", response_model=AgentProposalOut)
async def read_proposal(proposal_id: int, account: ProposalWriter, db: Database) -> AgentProposalOut:
    """One of your proposals; another key's proposal is reported as not found."""
    proposal = await db.get(AgentProposal, proposal_id)
    if proposal is None or proposal.created_by_service_account_id != account.id:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_AGENT_PROPOSAL_NOT_FOUND)
    return _proposal_out(proposal)
