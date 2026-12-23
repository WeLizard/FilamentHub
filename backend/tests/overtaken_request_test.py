"""The same thing done twice at once: a reason for the person, a retry for a program."""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import ERR_CHANGED_AT_THE_SAME_TIME
from app.main import _refused_write_handler

pytestmark = pytest.mark.asyncio


class _DatabaseRefusal(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("refused")
        self.sqlstate = sqlstate


def _request(headers: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(method="POST", url=SimpleNamespace(path="/api/v1/x"), headers=headers)


def _refusal(sqlstate: str) -> IntegrityError:
    return IntegrityError("INSERT", {}, _DatabaseRefusal(sqlstate))


async def test_a_double_click_is_told_that_it_is_already_done():
    answer = await _refused_write_handler(
        _request({"origin": "https://example.com"}), _refusal("23505")
    )

    assert answer.status_code == 409
    assert json.loads(answer.body)["detail"]["code"] == ERR_CHANGED_AT_THE_SAME_TIME


async def test_a_printer_helper_still_repeats_its_report():
    """Helpers drop a report for good on a 409, and with it the filament it counted."""
    with pytest.raises(IntegrityError):
        await _refused_write_handler(_request({}), _refusal("23505"))


async def test_a_broken_link_between_rows_stays_a_server_error():
    with pytest.raises(IntegrityError):
        await _refused_write_handler(
            _request({"origin": "https://example.com"}), _refusal("23503")
        )
