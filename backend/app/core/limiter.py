"""Rate limiting setup with Redis backend."""

import hashlib
import logging

from fastapi import Request
from limits import RateLimitItemPerMinute
from limits.storage import storage_from_string
from limits.strategies import FixedWindowRateLimiter
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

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
    return str(client_ip) if client_ip is not None else get_remote_address(request)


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

_service_key_limiter: FixedWindowRateLimiter | None = None


def _service_limiter() -> FixedWindowRateLimiter:
    global _service_key_limiter
    if _service_key_limiter is None:
        _service_key_limiter = FixedWindowRateLimiter(storage_from_string(settings.REDIS_URL))
    return _service_key_limiter


def hit_service_key_limit(account_id: int, bucket: str, per_minute: int) -> bool:
    """Count one request of an agent key against a bucket shared by all its routes.

    Returns False once the key is over its limit. The count lives in Redis so every
    worker sees the same number; if Redis is unreachable the request is allowed and
    a warning is logged, because the agent only reads and drafts.
    """
    if not limiter.enabled:
        return True
    try:
        return _service_limiter().hit(
            RateLimitItemPerMinute(per_minute), "agent-key", bucket, str(account_id)
        )
    except Exception:
        logger.warning("Agent key rate limit check failed; request allowed", exc_info=True)
        return True
