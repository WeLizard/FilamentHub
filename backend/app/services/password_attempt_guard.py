"""Limits on guessing the password of one account.

The per-address limit on sign-in does not see guesses spread over many addresses,
so attempts are counted per account as well. A stranger must not be able to use
that count to keep the owner out: an address the account has already signed in
from is not counted here and stays under the per-address limit alone.
"""

import hashlib
import hmac
import logging

from fastapi import Request, status
from limits import RateLimitItem, RateLimitItemPerMinute

from app.core.config import settings
from app.core.errors import ERR_TOO_MANY_PASSWORD_ATTEMPTS, raise_error
from app.core.limiter import client_key, limiter, shared_limiter

logger = logging.getLogger(__name__)

WINDOW_MINUTES = 15
SIGN_IN_LIMIT = RateLimitItemPerMinute(20, WINDOW_MINUTES)
CONFIRMATION_LIMIT = RateLimitItemPerMinute(10, WINDOW_MINUTES)
FAMILIAR_ADDRESS_SECONDS = 30 * 24 * 60 * 60


def _digest(value: str) -> str:
    """Keep sign-in names and addresses out of the counter store in readable form."""
    return hmac.new(settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def _familiar_key(request: Request, user_id: int) -> str:
    return f"familiar-address/{user_id}/{_digest(client_key(request))}"


def remember_familiar_address(request: Request, user_id: int) -> None:
    """Note that the account's owner has just proved themselves from this address."""
    if not limiter.enabled:
        return
    try:
        storage = shared_limiter().storage
        key = _familiar_key(request, user_id)
        storage.clear(key)
        storage.incr(key, FAMILIAR_ADDRESS_SECONDS)
    except Exception:
        logger.warning("Could not remember a familiar sign-in address", exc_info=True)


def _is_familiar_address(request: Request, user_id: int) -> bool:
    try:
        return bool(shared_limiter().storage.get(_familiar_key(request, user_id)))
    except Exception:
        logger.warning("Could not look up a familiar sign-in address", exc_info=True)
        return False


def _require_attempt(item: RateLimitItem, *identifiers: str) -> None:
    try:
        allowed = shared_limiter().hit(item, *identifiers)
    except Exception:
        # The counter store being down must not keep everybody out.
        logger.warning("Password attempt count failed; attempt allowed", exc_info=True)
        return
    if not allowed:
        raise_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            ERR_TOO_MANY_PASSWORD_ATTEMPTS,
            params={"minutes": WINDOW_MINUTES},
            headers={"Retry-After": str(WINDOW_MINUTES * 60)},
        )


def require_sign_in_attempt(request: Request, login_value: str, user_id: int | None) -> None:
    """Count one sign-in attempt against the account and refuse once it has too many.

    A name nobody has is counted the same way, so the refusal does not tell whether
    an account exists.
    """
    if not limiter.enabled:
        return
    if user_id is not None and _is_familiar_address(request, user_id):
        return
    account = f"user:{user_id}" if user_id is not None else f"name:{_digest(login_value)}"
    _require_attempt(SIGN_IN_LIMIT, "sign-in", account)


def require_password_confirmation_attempt(user_id: int) -> None:
    """Count one entry of the current password inside an open session."""
    if limiter.enabled:
        _require_attempt(CONFIRMATION_LIMIT, "password-confirmation", str(user_id))
