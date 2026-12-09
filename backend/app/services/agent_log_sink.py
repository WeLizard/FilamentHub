"""Warnings and errors of every worker, grouped in Redis for the agent.

A logging handler turns each WARNING-or-worse record into a small scrubbed
event and drops it on a bounded in-memory queue; a daemon thread moves queued
events to Redis. Logging therefore never waits for Redis: when the queue is
full or Redis is down the event is dropped and counted.

Redis layout (everything expires after `RETENTION`):
- `fh:log:events` - a stream of raw events, capped near `STREAM_MAXLEN`;
- `fh:log:groups` - group fingerprints scored by the time last seen;
- `fh:log:group:<fp>` - hash: logger, level, template, exception, top frame,
  first and last seen, total count;
- `fh:log:group:<fp>:h:<yyyymmdd>` - hourly counts of one day;
- `fh:log:group:<fp>:revisions` - build revisions the group appeared in;
- `fh:log:group:<fp>:samples` - the latest `SAMPLES_KEPT` events;
- `fh:log:status` - last write time and the number of dropped events.
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.services.agent_redaction import redact

_APP_ROOT = Path(__file__).resolve().parents[1]

STREAM = "fh:log:events"
GROUPS = "fh:log:groups"
GROUP = "fh:log:group:"
STATUS = "fh:log:status"
STREAM_MAXLEN = 20_000
RETENTION_SECONDS = 14 * 24 * 3600
SAMPLES_KEPT = 20
QUEUE_SIZE = 1_000
BATCH_SIZE = 100
MESSAGE_LIMIT = 2_000
TRACEBACK_LIMIT = 8_000
TEMPLATE_LIMIT = 300

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX = re.compile(r"\b(?:0x)?(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}\b", re.I)
_QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"")
_NUMBER = re.compile(r"(?<![A-Za-z_])\d+(?:[.,:]\d+)*")


def message_template(message: str) -> str:
    """First line of a message with ids, quoted values and numbers replaced."""
    stripped = message.strip()
    first = stripped.splitlines()[0] if stripped else ""
    template = _UUID.sub("<id>", first)
    template = _QUOTED.sub("<str>", template)
    template = _HEX.sub("<hex>", template)
    template = _NUMBER.sub("<n>", template)
    return template[:TEMPLATE_LIMIT]


def _top_app_frame(exc_info: Any) -> str | None:
    """The deepest frame of our own code, as `app/path.py:function`."""
    if not exc_info or exc_info[2] is None:
        return None
    for frame in reversed(traceback.extract_tb(exc_info[2])):
        try:
            relative = Path(frame.filename).resolve().relative_to(_APP_ROOT.parent)
        except ValueError:
            continue
        if relative.parts and relative.parts[0] == _APP_ROOT.name:
            return f"{relative.as_posix()}:{frame.name}"
    return None


def fingerprint(logger_name: str, level: str, template: str, exc_type: str, frame: str) -> str:
    raw = "\x1f".join((logger_name, level, template, exc_type, frame))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_event(record: logging.LogRecord) -> dict[str, Any]:
    """A scrubbed, size-bounded event for one log record."""
    message = redact(record.getMessage()[:MESSAGE_LIMIT]) or ""
    exc_type = ""
    trace = ""
    if record.exc_info and record.exc_info[0] is not None:
        exc_type = record.exc_info[0].__name__
        trace = "".join(traceback.format_exception(*record.exc_info))[-TRACEBACK_LIMIT:]
    elif record.exc_text:
        trace = record.exc_text[-TRACEBACK_LIMIT:]
    frame = _top_app_frame(record.exc_info) or ""
    template = message_template(message)
    return {
        "fp": fingerprint(record.name, record.levelname, template, exc_type, frame),
        "ts": record.created,
        "level": record.levelname,
        "logger": record.name,
        "template": template,
        "exc_type": exc_type,
        "frame": frame,
        "message": message,
        "traceback": redact(trace) or "",
        "revision": settings.FH_BUILD_REVISION,
    }


def is_noise(template: str) -> bool:
    lowered = template.lower()
    return any(pattern.lower() in lowered for pattern in settings.AGENT_LOG_NOISE_PATTERNS)


def day_key(fp: str, moment: float) -> str:
    return f"{GROUP}{fp}:h:{datetime.fromtimestamp(moment, timezone.utc):%Y%m%d}"


class AgentLogSink(logging.Handler):
    """Queue WARNING-and-worse records for Redis without ever blocking the caller."""

    def __init__(self, redis_url: str | None = None, queue_size: int = QUEUE_SIZE) -> None:
        super().__init__(level=logging.WARNING)
        self._redis_url = redis_url or settings.REDIS_URL
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=queue_size)
        self._dropped = 0
        self._dropped_lock = threading.Lock()
        self._writer = threading.Thread(target=self._run, name="agent-log-sink", daemon=True)
        self._writer.start()

    @property
    def dropped(self) -> int:
        return self._dropped

    def _drop(self, count: int = 1) -> None:
        with self._dropped_lock:
            self._dropped += count

    def emit(self, record: logging.LogRecord) -> None:
        # The writer's own trouble is reported to stderr, never back into the queue.
        if threading.current_thread() is self._writer or record.name.startswith("redis"):
            return
        try:
            event = build_event(record)
        except Exception:  # noqa: BLE001 - a malformed record must not break logging
            self._drop()
            return
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self._drop()

    def close(self) -> None:
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        super().close()

    def _run(self) -> None:
        import redis

        client = redis.Redis.from_url(
            self._redis_url,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=1,
            client_name="fh-agent-log-sink",
        )
        backoff = 1.0
        while True:
            event = self._queue.get()
            if event is None:
                return
            batch = [event]
            while len(batch) < BATCH_SIZE:
                try:
                    more = self._queue.get_nowait()
                except queue.Empty:
                    break
                if more is None:
                    self._queue.put_nowait(None)
                    break
                batch.append(more)
            try:
                with self._dropped_lock:
                    dropped, self._dropped = self._dropped, 0
                try:
                    _write(client, batch, dropped)
                except Exception:
                    self._drop(dropped)
                    raise
                backoff = 1.0
            except Exception as exc:  # noqa: BLE001 - Redis down: drop, count, retry later
                self._drop(len(batch))
                print(f"agent log sink: Redis write failed ({type(exc).__name__})", file=sys.stderr)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60.0)


def _write(client: Any, batch: list[dict[str, Any]], dropped: int) -> None:
    now = time.time()
    pipe = client.pipeline(transaction=False)
    for event in batch:
        fp = event["fp"]
        group = f"{GROUP}{fp}"
        day = day_key(fp, event["ts"])
        hour = f"{datetime.fromtimestamp(event['ts'], timezone.utc):%H}"
        pipe.xadd(
            STREAM,
            {key: str(value) for key, value in event.items() if key != "traceback"},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        pipe.hset(
            group,
            mapping={
                "logger": event["logger"],
                "level": event["level"],
                "template": event["template"],
                "exc_type": event["exc_type"],
                "frame": event["frame"],
                "last_seen": event["ts"],
            },
        )
        pipe.hsetnx(group, "first_seen", event["ts"])
        pipe.hincrby(group, "count", 1)
        pipe.hincrby(day, hour, 1)
        pipe.sadd(f"{group}:revisions", event["revision"])
        pipe.lpush(f"{group}:samples", json.dumps(event, ensure_ascii=False))
        pipe.ltrim(f"{group}:samples", 0, SAMPLES_KEPT - 1)
        pipe.zadd(GROUPS, {fp: event["ts"]})
        for key in (group, day, f"{group}:revisions", f"{group}:samples"):
            pipe.expire(key, RETENTION_SECONDS)
    pipe.zremrangebyscore(GROUPS, "-inf", now - RETENTION_SECONDS)
    pipe.hset(STATUS, "last_write", now)
    if dropped:
        pipe.hincrby(STATUS, "dropped", dropped)
    pipe.execute()


_installed: AgentLogSink | None = None


def install_log_sink() -> None:
    """Attach the sink to this worker's logging; keeps today's stderr output.

    Application loggers have no handlers, so Python prints their warnings with
    its last-resort handler. Any handler on the root logger switches that off,
    so a plain stderr handler is added first to keep `docker logs` as it is.
    uvicorn logs unhandled request errors on its own non-propagating logger.
    """
    global _installed
    if _installed is not None or not settings.AGENT_LOG_SINK_ENABLED:
        return
    if not settings.REDIS_URL.startswith(("redis://", "rediss://", "unix://")):
        return  # CI runs with memory://: there is nowhere to write
    root = logging.getLogger()
    if not root.handlers:
        stderr = logging.StreamHandler(sys.stderr)
        stderr.setLevel(logging.WARNING)
        root.addHandler(stderr)
    _installed = AgentLogSink()
    root.addHandler(_installed)
    uvicorn_logger = logging.getLogger("uvicorn")
    if not uvicorn_logger.propagate:
        uvicorn_logger.addHandler(_installed)


def uninstall_log_sink() -> None:
    global _installed
    if _installed is None:
        return
    logging.getLogger().removeHandler(_installed)
    logging.getLogger("uvicorn").removeHandler(_installed)
    _installed.close()
    _installed = None


# --- Reading, for /service/logs ---------------------------------------------------

LEVELS = {"WARNING": logging.WARNING, "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}
_reader: Any = None


def _reader_client() -> Any:
    global _reader
    if _reader is None:
        from redis.asyncio import Redis

        _reader = Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=2,
            client_name="fh-agent-log-reader",
        )
    return _reader


def _moment(value: str | None) -> datetime | None:
    return datetime.fromtimestamp(float(value), timezone.utc) if value else None


def _days(since: datetime, until: datetime) -> list[str]:
    days, day = [], since.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= until:
        days.append(f"{day:%Y%m%d}")
        day += timedelta(days=1)
    return days


async def read_groups(fingerprints: list[str], since: datetime) -> list[dict[str, Any]]:
    """Groups with their count since `since`; expired groups are left out."""
    if not fingerprints:
        return []
    now = datetime.now(timezone.utc)
    days = _days(since, now)
    first_hour = since.replace(minute=0, second=0, microsecond=0)
    pipe = _reader_client().pipeline(transaction=False)
    for fp in fingerprints:
        pipe.hgetall(f"{GROUP}{fp}")
        pipe.smembers(f"{GROUP}{fp}:revisions")
        for day in days:
            pipe.hgetall(f"{GROUP}{fp}:h:{day}")
    results = await pipe.execute()
    step = 2 + len(days)
    groups = []
    for index, fp in enumerate(fingerprints):
        chunk = results[index * step:(index + 1) * step]
        data, revisions, hourly = chunk[0], chunk[1], chunk[2:]
        if not data:
            continue
        count = 0
        for day, hours in zip(days, hourly, strict=True):
            for hour, value in hours.items():
                start = datetime.strptime(f"{day}{hour}", "%Y%m%d%H").replace(tzinfo=timezone.utc)
                if start >= first_hour:
                    count += int(value)
        groups.append(
            {
                "fingerprint": fp,
                "logger": data.get("logger", ""),
                "level": data.get("level", "WARNING"),
                "template": data.get("template", ""),
                "exception_type": data.get("exc_type") or None,
                "top_frame": data.get("frame") or None,
                "count": count,
                "total": int(data.get("count", 0)),
                "first_seen_at": _moment(data.get("first_seen")) or now,
                "last_seen_at": _moment(data.get("last_seen")) or now,
                "revisions": sorted(revisions),
                "noise": is_noise(data.get("template", "")),
            }
        )
    return groups


async def recent_fingerprints(since: datetime) -> list[str]:
    return await _reader_client().zrevrangebyscore(GROUPS, "+inf", since.timestamp())


async def read_samples(fp: str) -> list[dict[str, Any]]:
    raw = await _reader_client().lrange(f"{GROUP}{fp}:samples", 0, SAMPLES_KEPT - 1)
    samples = []
    for item in raw:
        event = json.loads(item)
        samples.append(
            {
                "occurred_at": datetime.fromtimestamp(float(event["ts"]), timezone.utc),
                "level": event.get("level", ""),
                "logger": event.get("logger", ""),
                "revision": event.get("revision", ""),
                "message": event.get("message", ""),
                "traceback": event.get("traceback", ""),
            }
        )
    return samples


async def read_status() -> dict[str, Any]:
    pipe = _reader_client().pipeline(transaction=False)
    pipe.xlen(STREAM)
    pipe.zcard(GROUPS)
    pipe.hgetall(STATUS)
    stream_length, groups, status = await pipe.execute()
    return {
        "stream_length": stream_length,
        "groups": groups,
        "dropped": int(status.get("dropped", 0)),
        "last_write_at": _moment(status.get("last_write")),
        "revision": settings.FH_BUILD_REVISION,
    }
