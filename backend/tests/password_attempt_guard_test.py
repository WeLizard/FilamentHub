"""Guessing one account's password: stopped, without shutting its owner out."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter

from app.core.config import settings
from app.services import password_attempt_guard as guard


@pytest.fixture(autouse=True)
def _own_counters(monkeypatch):
    counters = FixedWindowRateLimiter(MemoryStorage())
    monkeypatch.setattr(guard, "limiter", SimpleNamespace(enabled=True))
    monkeypatch.setattr(guard, "shared_limiter", lambda: counters)
    monkeypatch.setattr(settings, "AUTH_TRUSTED_PROXY_NETWORKS", "")


def _from(address: str) -> SimpleNamespace:
    return SimpleNamespace(client=SimpleNamespace(host=address), headers={})


def _guesses_let_through(login: str, user_id: int | None, attempts: int = 40) -> int:
    passed = 0
    for number in range(attempts):
        try:
            guard.require_sign_in_attempt(_from(f"203.0.113.{number}"), login, user_id)
            passed += 1
        except HTTPException as refusal:
            assert refusal.status_code == 429
    return passed


def test_guesses_from_many_addresses_are_stopped_but_the_owner_still_gets_in():
    home = _from("198.51.100.7")
    guard.remember_familiar_address(home, 1)

    assert _guesses_let_through("owner@example.com", 1) == guard.SIGN_IN_LIMIT.amount

    guard.require_sign_in_attempt(home, "owner@example.com", 1)
    # Another account is not affected, and the familiar address is only the owner's.
    guard.require_sign_in_attempt(_from("203.0.113.1"), "other@example.com", 2)
    with pytest.raises(HTTPException):
        guard.require_sign_in_attempt(_from("192.0.2.1"), "owner@example.com", 1)


def test_the_refusal_does_not_tell_whether_the_account_exists():
    assert _guesses_let_through("nobody@example.com", None) == _guesses_let_through(
        "owner@example.com", 1
    )


def test_an_unreachable_counter_keeps_nobody_out(monkeypatch):
    def broken():
        raise ConnectionError

    monkeypatch.setattr(guard, "shared_limiter", broken)

    guard.require_sign_in_attempt(_from("203.0.113.1"), "owner@example.com", 1)
    guard.require_password_confirmation_attempt(1)
    guard.remember_familiar_address(_from("203.0.113.1"), 1)
