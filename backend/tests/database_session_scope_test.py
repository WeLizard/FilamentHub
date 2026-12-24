"""A change is saved before the person hears that it is saved."""

from fastapi.routing import iter_route_contexts

from app.db.session import get_db
from app.main import app


def _sessions(dependant):
    for dependency in dependant.dependencies:
        if dependency.call is get_db:
            yield dependency
        yield from _sessions(dependency)


def test_every_endpoint_saves_before_it_answers():
    """`get_db` commits after the endpoint returns, and FastAPI by default does that
    after the answer has left: a refused commit would follow a "saved". One plain
    `Depends(get_db)` also gives the request a second session next to the first."""
    checked = 0
    late = []
    for route in iter_route_contexts(app.routes):
        dependant = getattr(route.original_route, "dependant", None)
        if dependant is None:
            continue
        for session in _sessions(route.dependant):
            checked += 1
            if session.scope != "function":
                late.append(route.path)

    assert checked > 300
    assert not late, f'write Depends(get_db, scope="function"): {sorted(set(late))}'
