"""Which endpoint answered a request, as its full address template."""

import re

from fastapi.routing import iter_route_contexts
from starlette.requests import Request


def _templates(app) -> dict[int, list[tuple[str, re.Pattern[str]]]]:
    """Full templates of every route, worked out once per application.

    A matched route knows only its own ending ("/{filament_id}"): the prefixes it
    was included under live in the application's route tree, and one router may be
    included under several of them.
    """
    known = getattr(app.state, "route_templates", None)
    if known is None:
        known = {}
        for context in iter_route_contexts(app.routes):
            if context.path is not None:
                known.setdefault(id(context.original_route), []).append(
                    (context.path, context.path_regex)
                )
        app.state.route_templates = known
    return known


def route_template(request: Request) -> str | None:
    """The template of the matched route, such as "/api/v1/filaments/{filament_id}"."""
    route = request.scope.get("route")
    if route is None:
        return None
    candidates = _templates(request.app).get(id(route), [])
    if len(candidates) == 1:
        return candidates[0][0]
    return next(
        (template for template, pattern in candidates if pattern.match(request.scope["path"])),
        None,
    )
