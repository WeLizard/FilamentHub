"""Agent keys as an administrator issues, edits and audits them."""

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.agent_scopes import CATALOG_DRAFT, AgentScope


def _unique_scopes(value: list[str]) -> list[str]:
    return list(dict.fromkeys(value))


def _validate_expiration(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Expiration must include a timezone")
    normalized = value.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if normalized <= now or normalized > now + timedelta(days=365):
        raise ValueError("Expiration must be within the next 365 days")
    return normalized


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
        return _validate_expiration(value)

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


class AgentConnectStart(BaseModel):
    """What an agent sends to ask for a key: who it is and what it wants."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    scopes: list[AgentScope] = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Name must not be blank")
        return value

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[str]) -> list[str]:
        return _unique_scopes(value)


class AgentConnectStarted(BaseModel):
    # Shown to the administrator; useless without the device code.
    user_code: str
    # The agent's secret half. It becomes the key on approval: keep it like one.
    device_code: str
    verification_url: str
    expires_in: int
    interval: int


class AgentConnectPoll(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_code: str = Field(min_length=16, max_length=128)


class AgentConnectPollResult(BaseModel):
    # pending | approved | rejected | expired | delivered
    status: str
    interval: int | None = None
    # Only in the single "approved" answer.
    token: str | None = None
    scopes: list[str] | None = None
    key_expires_at: datetime | None = None


class AgentConnectRequestItem(BaseModel):
    id: int
    user_code: str
    # Written by the agent: untrusted text.
    name: str
    requested_scopes: list[str]
    client_ip: str | None
    country_code: str | None
    created_at: datetime
    expires_at: datetime


class AgentConnectRequestList(BaseModel):
    items: list[AgentConnectRequestItem]
    available_scopes: list[str]


class AgentConnectApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: list[AgentScope] = Field(min_length=1)
    # A term, not a date: the server counts it from its own clock, so a
    # browser clock a few seconds ahead cannot push "365 days" past the limit.
    days: int = Field(ge=1, le=365)

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[str]) -> list[str]:
        return _unique_scopes(value)
