"""Agent keys as an administrator issues, edits and audits them."""

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.agent_scopes import CATALOG_DRAFT, AgentScope


def _unique_scopes(value: list[str]) -> list[str]:
    return list(dict.fromkeys(value))


class AgentServiceAccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    expires_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc) + timedelta(days=90)
    )
    # Catalog drafts were the only thing a key could do before scopes existed;
    # callers that do not name scopes keep getting exactly that.
    scopes: list[AgentScope] = Field(default_factory=lambda: [CATALOG_DRAFT])

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name must not be blank")
        return value

    @field_validator("expires_at")
    @classmethod
    def validate_expiration(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Expiration must include a timezone")
        normalized = value.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if normalized <= now or normalized > now + timedelta(days=365):
            raise ValueError("Expiration must be within the next 365 days")
        return normalized

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[str]) -> list[str]:
        return _unique_scopes(value)


class AgentServiceAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # An empty list suspends the key without revoking it.
    scopes: list[AgentScope]

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[str]) -> list[str]:
        return _unique_scopes(value)


class AgentServiceAccountSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    scopes: list[str]
    created_by_user_id: int | None
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None


class AgentServiceAccountCreated(BaseModel):
    account: AgentServiceAccountSummary
    # The cleartext credential is intentionally available only in this response.
    token: str


class AgentServiceAccountList(BaseModel):
    items: list[AgentServiceAccountSummary]
    total: int
    available_scopes: list[str]


class AgentAccessLogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    service_account_id: int
    account_name: str
    method: str
    route: str
    object_ref: str | None
    status_code: int
    row_count: int | None
    occurred_at: datetime


class AgentAccessLogList(BaseModel):
    items: list[AgentAccessLogItem]
    total: int
