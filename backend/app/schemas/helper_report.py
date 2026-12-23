"""Reports from printer helpers that may be newer than this server.

The OrcaSlicer plugin, Edge and the OctoPrint bridge are released on their own
schedule, and a person may update one before the server is deployed. A helper
that sends a field or a value this server does not know yet must not have its
whole report refused: its printer would vanish from the site until the next
deploy. Models built on ``HelperReport`` therefore drop what they do not know,
name it in the log once per process, and keep checking everything they do know.

One kind of unknown field is still refused: a printer's address, access code or
key. Those never leave the person's computer, so a report carrying one is a
helper bug that must fail loudly rather than pass unnoticed.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, BeforeValidator, model_validator

logger = logging.getLogger(__name__)

# What was already named in the log, so a busy helper does not repeat it on
# every report. Bounded: a misbehaving client cannot grow it without limit.
_NOTED: set[tuple[str, str, str]] = set()
_NOTED_LIMIT = 512

# Unknown field names that are refused, not ignored: the printer's address and
# secrets stay on the person's computer.
_DEVICE_SECRET_FIELDS = frozenset({
    "access_code",
    "api_key",
    "apikey",
    "password",
    "secret",
    "host",
    "hostname",
    "ip",
    "ip_address",
    "print_host",
    "url",
})


def _usable(value: Any) -> Any:
    """What a printer sent, without the two things a database cannot keep.

    An infinite duration means the printer does not know it, and a NUL character means
    nothing. Refusing the report over either would only stop the printer's queue.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str) and "\x00" in value:
        return value.replace("\x00", "")
    return value


def note_ignored(where: str, kind: str, name: object) -> None:
    """Log once that a report carried something this server does not know."""
    text = str(name)[:64]
    key = (where, kind, text)
    if key in _NOTED or len(_NOTED) >= _NOTED_LIMIT:
        return
    _NOTED.add(key)
    logger.info(
        "Helper report: unknown %s ignored",
        kind,
        extra={"report_model": where, "unknown_name": text},
    )


class HelperReport(BaseModel):
    """A model whose unknown fields are dropped and named in the log."""

    model_config = {"extra": "ignore"}

    @model_validator(mode="before")
    @classmethod
    def _note_unknown_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            known: set[str] = set()
            for name, field in cls.model_fields.items():
                known.add(name)
                if field.alias:
                    known.add(field.alias)
                choices = getattr(field.validation_alias, "choices", None)
                if isinstance(field.validation_alias, str):
                    known.add(field.validation_alias)
                elif choices:
                    known.update(choice for choice in choices if isinstance(choice, str))
            for key in data:
                if key in known:
                    continue
                if isinstance(key, str) and key.strip().lower() in _DEVICE_SECRET_FIELDS:
                    # The value is not repeated in the error: it is the secret.
                    raise ValueError("a helper report must not carry printer address or secrets")
                note_ignored(cls.__name__, "field", key)
            return {key: _usable(value) for key, value in data.items()}
        return data


def known_value_or(allowed: Iterable[str], fallback: str, where: str) -> BeforeValidator:
    """A text value outside ``allowed`` becomes ``fallback`` instead of an error."""
    choices = frozenset(allowed)

    def coerce(value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            if value not in choices:
                note_ignored(where, "value", value)
                return fallback
        return value

    return BeforeValidator(coerce)


def known_members(allowed: Iterable[str], where: str) -> BeforeValidator:
    """Text items of a list that are outside ``allowed`` are left out."""
    choices = frozenset(allowed)

    def coerce(value: Any) -> Any:
        if not isinstance(value, list):
            return value
        kept = []
        for item in value:
            if isinstance(item, str) and item.strip() not in choices:
                note_ignored(where, "value", item)
                continue
            kept.append(item.strip() if isinstance(item, str) else item)
        return kept

    return BeforeValidator(coerce)
