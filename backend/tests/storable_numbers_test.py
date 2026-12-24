"""No request may store a number that breaks every later answer with that row in it."""

import typing
from decimal import Decimal

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.numbers import parse_number
from app.db.value_guard import UnstorableValueError
from app.models.user_spool import UserSpool
from app.schemas.helper_report import HelperReport


def _models(annotation, found: set) -> None:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in found:
            found.add(annotation)
            for field in annotation.model_fields.values():
                _models(field.annotation, found)
        return
    for argument in typing.get_args(annotation):
        _models(argument, found)


def _holds_a_float(annotation) -> bool:
    if isinstance(annotation, type):
        return annotation in (float, Decimal)
    return any(_holds_a_float(argument) for argument in typing.get_args(annotation))


def test_no_request_model_accepts_infinity() -> None:
    """A new schema built on pydantic's own BaseModel would take ``1e999`` again."""
    from app.main import app

    def parameters(dependant):
        yield from (*dependant.query_params, *dependant.path_params, *dependant.body_params)
        for dependency in dependant.dependencies:
            yield from parameters(dependency)

    requests: set = set()
    for route in iter_route_contexts(app.routes):
        if isinstance(route.original_route, APIRoute):
            for parameter in parameters(route.dependant):
                assert not _holds_a_float(parameter.field_info.annotation), route.path
                _models(parameter.field_info.annotation, requests)
    assert requests

    accepting = []
    for model in requests:
        # A report from a printer is cleaned instead of refused: its queue would stop.
        if issubclass(model, HelperReport):
            continue
        for name, field in model.model_fields.items():
            if not _holds_a_float(field.annotation):
                continue
            kind = field.annotation
            if field.metadata:
                kind = typing.Annotated[(kind, *field.metadata)]
            try:
                TypeAdapter(kind, config=model.model_config).validate_python(float("inf"))
            except ValueError:
                continue
            accepting.append(f"{model.__module__}.{model.__name__}.{name}")
    assert accepting == []


@pytest.mark.asyncio
async def test_an_infinite_price_is_refused_with_a_readable_answer(
    auth_client, db_session: AsyncSession
) -> None:
    created = await auth_client.post("/api/v1/spools", json={"initial_weight_g": 1000})
    assert created.status_code == 201, created.text
    path = f"/api/v1/spools/{created.json()['id']}"

    for sent in ("1e999", "-1e999", "NaN", '"Infinity"', "1e300"):
        refused = await auth_client.patch(
            path, content=f'{{"price": {sent}}}', headers={"Content-Type": "application/json"}
        )
        assert refused.status_code == 422, (sent, refused.text)
        assert refused.json()["detail"][0]["loc"] == ["body", "price"]
    assert (await auth_client.get("/api/v1/spools")).status_code == 200

    # Whatever path a number takes, the database is the last one to see it.
    spool = (await db_session.execute(select(UserSpool))).scalars().one()
    spool.price = float("inf")
    with pytest.raises(UnstorableValueError):
        await db_session.flush()


def test_text_that_is_not_a_usable_number_reads_as_no_number() -> None:
    assert parse_number(" 1,75 ") == 1.75
    for text in ("inf", "-Infinity", "nan", "1e999", "1e300", "", "about 20", None, True):
        assert parse_number(text) is None, text


def test_a_printer_that_does_not_know_a_duration_is_still_heard() -> None:
    from app.schemas.printer_usage import PrinterUsageEvent

    event = PrinterUsageEvent.model_validate(
        {
            "event_id": "e-1",
            "job_id": "job-1",
            "outcome": "completed",
            "file_name": "part\x00.gcode",
            "duration_s": float("inf"),
        }
    )
    assert (event.duration_s, event.file_name) == (None, "part.gcode")
