"""Strip secrets and personal contact data from text before an agent reads it.

Everything an agent key can read (feedback threads, plugin logs, correction
requests, schema samples) passes through `redact`. The patterns favour keeping
diagnostic value: dates, versions, printer LAN addresses and hashes stay, while
credentials, e-mail addresses, phone numbers and the user name in home-folder
paths are replaced with a bracketed marker.
"""

import re
from typing import Any

_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
# Our own issued credentials: fhca_ (agent), fhb_/fhpb_ (bridges), fhw_ (workstation) ...
_FH_TOKEN = re.compile(r"\bfh[a-z]{1,4}_[A-Za-z0-9_-]{16,}")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(access_token|refresh_token|id_token|token|api[_-]?key|apikey|key|password|passwd|pwd"
    r"|client_secret|secret|authorization)"
    r"(\"?'?\s*[:=]\s*\"?'?)"
    r"(?!\[)([^\s\"'&,;}<>]+)"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# International numbers written with a plus, and Russian mobiles written with 8 or 7.
_PHONE_INTERNATIONAL = re.compile(r"(?<![\w+])\+\d[\d\s().-]{8,18}\d(?!\w)")
_PHONE_RU = re.compile(r"(?<![\w.:/-])[78][\s(-]*9\d{2}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?![\w])")
_HOME_WINDOWS = re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)(?!\[user\])[^\\/\s\"']+")
_HOME_POSIX = re.compile(r"(/(?:home|Users)/)(?!\[user\])[^/\s\"']+")
# A random-looking credential with no prefix: long, mixed case and digits.
_OPAQUE_SECRET = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]{40,})(?=\S*\d)(?=\S*[a-z])(?=\S*[A-Z])[A-Za-z0-9_-]{40,}")

REDACTED = "[redacted]"


def redact(text: str | None) -> str | None:
    """Return the text with credentials, contacts and home-folder names masked."""
    if not text:
        return text
    text = _JWT.sub("[jwt]", text)
    text = _BEARER.sub(r"\1 [token]", text)
    text = _FH_TOKEN.sub("[key]", text)
    text = _SECRET_ASSIGNMENT.sub(rf"\1\2{REDACTED}", text)
    text = _EMAIL.sub("[email]", text)
    text = _PHONE_INTERNATIONAL.sub("[phone]", text)
    text = _PHONE_RU.sub("[phone]", text)
    text = _HOME_WINDOWS.sub(r"\1[user]", text)
    text = _HOME_POSIX.sub(r"\1[user]", text)
    return _OPAQUE_SECRET.sub("[token]", text)


def redact_value(value: Any) -> Any:
    """Redact every string inside a JSON-like value, keeping its shape."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    return value
