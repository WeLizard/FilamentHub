"""Serve one byte range at a time and ignore every other ``Range`` header.

Starlette 0.46 read the header with an expression whose time grew with the
square of its length, so one anonymous request to any served file could hold a
worker for seconds, and declared a wrong length for several ranges at once.
The installed version is fixed; nothing we serve needs more than one range, so
the limit stays. A server may ignore ``Range``: the whole file is sent instead.
"""

from starlette.types import ASGIApp, Receive, Scope, Send

# "bytes=" and two numbers. Browsers and download managers send nothing longer.
MAX_RANGE_HEADER_BYTES = 128


def _is_served(value: bytes) -> bool:
    return len(value) <= MAX_RANGE_HEADER_BYTES and b"," not in value


class RangeHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and any(
            name == b"range" and not _is_served(value) for name, value in scope["headers"]
        ):
            scope = {**scope, "headers": [item for item in scope["headers"] if item[0] != b"range"]}
        await self.app(scope, receive, send)
