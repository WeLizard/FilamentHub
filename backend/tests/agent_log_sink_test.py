"""The log sink must never slow or break logging, and must group one error as one."""

import logging
import sys
import time

import pytest

from app.services import agent_log_sink
from app.services.agent_log_sink import AgentLogSink, build_event


def record(message: str, *args, name: str = "app.services.sync", exc_info=None) -> logging.LogRecord:
    return logging.LogRecord(name, logging.ERROR, __file__, 10, message, args, exc_info)


def raised(order_id: int):
    """An exception thrown inside our own package, so it has an app frame."""
    try:
        agent_log_sink.message_template(order_id)
    except AttributeError:
        return sys.exc_info()


def test_one_error_with_different_numbers_is_one_group():
    first = build_event(record("Sync of printer %d failed after %s s", 17, "2.5", exc_info=raised(17)))
    second = build_event(record("Sync of printer %d failed after %s s", 9031, "11.0", exc_info=raised(9031)))
    other = build_event(record("Sync of printer %d failed after %s s", 17, "2.5", name="app.services.other"))
    assert first["fp"] == second["fp"]
    assert first["fp"] != other["fp"]
    assert first["template"] == "Sync of printer <n> failed after <n> s"
    assert first["exc_type"] == "AttributeError"
    assert first["frame"] == "app/services/agent_log_sink.py:message_template"


def test_event_text_is_scrubbed_before_it_leaves_the_process():
    event = build_event(
        record(
            "Login for %s failed with Bearer abcdefghijklmnop, path C:\\Users\\Ivan\\x",
            "ivan@example.com",
            exc_info=raised(1),
        )
    )
    assert "ivan@example.com" not in event["message"]
    assert "abcdefghijklmnop" not in event["message"]
    assert "Users\\[user]" in event["message"]
    assert "[email]" in event["template"]


def test_logging_does_not_wait_for_an_unreachable_redis():
    sink = AgentLogSink(redis_url="redis://127.0.0.1:1/0", queue_size=50)
    try:
        started = time.perf_counter()
        for index in range(2_000):
            sink.handle(record("Failure %d", index))
        assert time.perf_counter() - started < 2.0
        deadline = time.monotonic() + 5
        while sink.dropped < 1_950 and time.monotonic() < deadline:
            time.sleep(0.05)
        # Everything beyond the queue is dropped at once; the rest after Redis refuses.
        assert sink.dropped >= 1_950
    finally:
        sink.close()


def test_install_keeps_stderr_output_and_hears_uvicorn(monkeypatch: pytest.MonkeyPatch):
    root = logging.getLogger()
    uvicorn_logger = logging.getLogger("uvicorn")
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(uvicorn_logger, "handlers", [])
    monkeypatch.setattr(uvicorn_logger, "propagate", False)
    monkeypatch.setattr(agent_log_sink.settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(agent_log_sink, "_installed", None)
    agent_log_sink.install_log_sink()
    try:
        sink = agent_log_sink._installed
        assert sink is not None
        stderr = [h for h in root.handlers if type(h) is logging.StreamHandler]
        assert len(stderr) == 1 and stderr[0].stream is sys.stderr
        assert stderr[0].level == logging.WARNING
        assert sink in root.handlers and sink in uvicorn_logger.handlers
    finally:
        agent_log_sink.uninstall_log_sink()
    assert agent_log_sink._installed is None
