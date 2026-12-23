"""Rate limiting setup with Redis backend."""

import hashlib
import logging
import math
import time
from ipaddress import ip_network

from fastapi import Request
from fastapi.responses import JSONResponse
from limits import RateLimitItemPerMinute
from limits.storage import storage_from_string
from limits.strategies import FixedWindowRateLimiter
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.config import settings
from app.core.errors import ERR_TOO_MANY_REQUESTS

logger = logging.getLogger(__name__)


def client_key(request: Request) -> str:
    """Count requests per person, not per proxy.

    The backend is reachable only through nginx, so the socket peer is the same
    address for every visitor and each limit would otherwise be shared by the
    whole site. The real address arrives in a header nginx sets, trusted only
    when the peer is the proxy itself, so it cannot be spoofed from outside.

    Imported inside the function because the region service pulls in settings
    and the GeoIP reader, which must not load while the limiter is constructed.
    """
    from app.services.request_region_service import get_request_client_ip

    client_ip = get_request_client_ip(request)
    if client_ip is None:
        return get_remote_address(request)
    if client_ip.version == 6 and client_ip.ipv4_mapped is None:
        # One subscriber holds a whole /64, so a single address of it is not a
        # person: counting addresses would hand out a fresh budget per request.
        return str(ip_network((client_ip, 64), strict=False))
    return str(client_ip)


def adapter_token_key(request: Request) -> str:
    """Rate-limit one bridge credential without storing or logging its secret."""
    token = request.headers.get("X-FilamentHub-Bridge-Token")
    if token:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return f"bridge:{digest}"
    return client_key(request)


def edge_node_token_key(request: Request) -> str:
    """Rate-limit one Edge node without storing or logging its secret."""
    token = request.headers.get("X-FilamentHub-Edge-Token")
    if token:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return f"edge-node:{digest}"
    return client_key(request)


limiter = Limiter(
    key_func=client_key,
    storage_uri=settings.REDIS_URL,
)

_shared_limiter: FixedWindowRateLimiter | None = None


def shared_limiter() -> FixedWindowRateLimiter:
    """The counter for limits that are not tied to one route and one address."""
    global _shared_limiter
    if _shared_limiter is None:
        _shared_limiter = FixedWindowRateLimiter(storage_from_string(settings.REDIS_URL))
    return _shared_limiter


def _seconds_until_reset(request: Request, exc: RateLimitExceeded) -> int:
    window = exc.limit.limit.get_expiry()
    try:
        item, identifiers = request.state.view_rate_limit
        reset_time = limiter.limiter.get_window_stats(item, *identifiers).reset_time
    except Exception:
        return window
    return min(window, max(1, math.ceil(reset_time - time.time())))


def rate_limit_exceeded_response(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Refuse in the same shape as every other error, so the page can explain it."""
    return JSONResponse(
        {
            "detail": {"code": ERR_TOO_MANY_REQUESTS},
            # Kept for clients that read the limiter's own wording.
            "error": f"Rate limit exceeded: {exc.detail}",
        },
        status_code=429,
        headers={"Retry-After": str(_seconds_until_reset(request, exc))},
    )


def hit_service_key_limit(account_id: int, bucket: str, per_minute: int) -> bool:
    """Count one request of an agent key against a bucket shared by all its routes.

    Returns False once the key is over its limit. The count lives in Redis so every
    worker sees the same number; if Redis is unreachable the request is allowed and
    a warning is logged, because the agent only reads and drafts.
    """
    if not limiter.enabled:
        return True
    try:
        return shared_limiter().hit(
            RateLimitItemPerMinute(per_minute), "agent-key", bucket, str(account_id)
        )
    except Exception:
        logger.warning("Agent key rate limit check failed; request allowed", exc_info=True)
        return True
