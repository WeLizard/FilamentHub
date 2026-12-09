"""What an agent may propose, and how proposals look to the agent and the admin.

Each kind has its own payload, validated with the same rules as the
administrator's action it prepares, so an accepted draft never fails there.
"""

import base64
import binascii
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.filament_correction import FilamentCorrectionResolve
from app.schemas.notification_campaign import NotificationCampaignDraft

ProposalKind = Literal[
    "feedback_reply", "campaign", "correction_resolution", "orca_schema_placement", "log_issue", "brand_logo"
]
ProposalStatus = Literal["pending", "accepted", "rejected", "superseded", "expired"]
# The kinds an administrator accepts by acting on them, not with a button.
ACTION_KINDS = frozenset({"feedback_reply", "campaign", "correction_resolution"})

Language = Annotated[str, Field(min_length=2, max_length=8, pattern=r"^[a-z]{2}(-[A-Za-z]{2,4})?$")]
Fingerprint = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]


class FeedbackReplyPayload(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)
    # The status the thread should get after the reply, if any.
    status: Literal["open", "in_progress", "resolved", "closed"] | None = None
    language: Language | None = None

    @field_validator("message")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message cannot be blank")
        return value.strip()


class CampaignPayload(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=5_000)
    link: str | None = Field(default=None, max_length=500)
    language: Language | None = None

    @model_validator(mode="after")
    def _same_rules_as_the_broadcast_form(self) -> "CampaignPayload":
        draft = NotificationCampaignDraft(
            audience="selected",
            user_ids=self.user_ids,
            title=self.title,
            message=self.message,
            link=self.link,
        )
        self.user_ids, self.title, self.message, self.link = (
            draft.user_ids, draft.title, draft.message, draft.link,
        )
        return self


class CorrectionResolutionPayload(BaseModel):
    action: Literal["apply", "reject"]
    color_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    transparency: bool | None = None
    reason: str | None = Field(default=None, max_length=2000)
    sources: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _same_rules_as_the_resolve_form(self) -> "CorrectionResolutionPayload":
        FilamentCorrectionResolve(
            action=self.action,
            color_hex=self.color_hex,
            transparency=self.transparency,
            reason=self.reason,
        )
        if self.action == "apply" and self.color_hex is None and self.transparency is None:
            raise ValueError("apply needs color_hex or transparency")
        return self


class OrcaSchemaPlacementPayload(BaseModel):
    field_name: str = Field(min_length=1, max_length=120)
    # Where the field belongs in the editor, and what kind of value it holds,
    # in Orca's own terms (tab / group, coBool, coFloat ...).
    editor_section: str = Field(min_length=1, max_length=200)
    value_type: str = Field(min_length=1, max_length=60)
    default: str | None = Field(default=None, max_length=200)


class LogIssuePayload(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    fingerprints: list[Fingerprint] = Field(min_length=1, max_length=20)
    suspected_cause: str | None = Field(default=None, max_length=2000)


# A 2 MB image, the upload limit, as base64.
_IMAGE_BASE64_MAX = 2_800_000


class BrandLogoPayload(BaseModel):
    # The brand's name as the agent read it: a renamed or renumbered brand
    # must not receive another brand's logo.
    brand_name: str = Field(min_length=1, max_length=200)
    image_base64: str = Field(min_length=8, max_length=_IMAGE_BASE64_MAX)
    # Where the image was found, for the administrator to check.
    source_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://")

    def image_bytes(self) -> bytes:
        return base64.b64decode(self.image_base64, validate=True)

    @field_validator("image_base64")
    @classmethod
    def _decodable(cls, value: str) -> str:
        try:
            base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("image_base64 is not valid base64") from exc
        return value


class _ProposalBase(BaseModel):
    rationale: str = Field(min_length=1, max_length=4000)
    evidence: list[Annotated[str, Field(max_length=1000)]] = Field(default_factory=list, max_length=20)
    # Same key again returns the first proposal instead of a second one.
    idempotency_key: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._:\-]+$")


class FeedbackReplyProposal(_ProposalBase):
    kind: Literal["feedback_reply"]
    feedback_id: int = Field(gt=0)
    payload: FeedbackReplyPayload


class CampaignProposal(_ProposalBase):
    kind: Literal["campaign"]
    payload: CampaignPayload


class CorrectionResolutionProposal(_ProposalBase):
    kind: Literal["correction_resolution"]
    correction_request_id: int = Field(gt=0)
    payload: CorrectionResolutionPayload


class OrcaSchemaPlacementProposal(_ProposalBase):
    kind: Literal["orca_schema_placement"]
    observation_id: int = Field(gt=0)
    payload: OrcaSchemaPlacementPayload


class LogIssueProposal(_ProposalBase):
    kind: Literal["log_issue"]
    payload: LogIssuePayload


class BrandLogoProposal(_ProposalBase):
    kind: Literal["brand_logo"]
    brand_id: int = Field(gt=0)
    payload: BrandLogoPayload


AgentProposalCreate = Annotated[
    FeedbackReplyProposal
    | CampaignProposal
    | CorrectionResolutionProposal
    | OrcaSchemaPlacementProposal
    | LogIssueProposal
    | BrandLogoProposal,
    Field(discriminator="kind"),
]


class AgentProposalOut(BaseModel):
    """A proposal as its own agent sees it."""

    id: int
    kind: ProposalKind
    status: ProposalStatus
    target_type: str | None
    target_ref: str | None
    payload: dict[str, Any]
    rationale: str
    evidence: list[str]
    review_note: str | None
    reviewed_at: datetime | None
    idempotency_key: str
    created_at: datetime


class AgentProposalList(BaseModel):
    total: int
    offset: int
    size: int
    items: list[AgentProposalOut]


class AdminAgentProposal(AgentProposalOut):
    """A proposal in the admin queue, with enough context to judge it."""

    agent_name: str
    # Subject of the thread, catalogue name, Orca field: what the target is.
    target_label: str | None
    reviewed_by_name: str | None
    result_ref: str | None
    # A pending brand logo: its preview as the site will show it, and the
    # brand's current logo if it has one (accepting replaces it).
    preview_url: str | None = None
    preview_background: str | None = None
    current_logo_url: str | None = None
    current_logo_background: str | None = None


class AdminAgentProposalList(BaseModel):
    total: int
    pending: int
    offset: int
    size: int
    items: list[AdminAgentProposal]


class AdminProposalReject(BaseModel):
    note: str = Field(min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("note cannot be blank")
        return value.strip()


class AdminProposalAccept(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class AdminProposalAcceptBatch(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)


class AdminProposalBatchFailure(BaseModel):
    id: int
    code: str


class AdminProposalBatchResult(BaseModel):
    accepted: list[int]
    failed: list[AdminProposalBatchFailure]
