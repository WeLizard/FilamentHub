"""Maintain prepared logos from persisted brand sources on the shared volume."""

import asyncio
import base64
import json
import logging
from pathlib import Path
from time import monotonic, time

from sqlalchemy import select

from app.models.brand import Brand
from app.services import file_service
from app.services.brand_logo_assets import (
    PRIVATE_LOGO_DIR,
    PreparedLogo,
    atomic_write,
    defer_source,
    local_logo_path,
    read_logo_display,
    retained_logo_path,
    retry_after,
    save_logo_display,
    source_key,
)
from app.services.brand_logo_process import LogoProcessingBusy, logo_file_lock, run_logo_child

logger = logging.getLogger(__name__)
SCAN_INTERVAL = 15
RESCAN_INTERVAL = 300
SCAN_ROWS = 30
ATTEMPTS_PER_PASS = 3
SOURCE_DEADLINE = 10
FAILURE_RETRY = 3600
SOURCE_TTL = 86_400


def scan_lock(root: Path):
    """Use a process-wide filesystem authority across Linux service workers."""
    return logo_file_lock(root, 'scan.lock')


async def prepare_source(url: str, local_path: Path | None, root: Path) -> tuple[PreparedLogo, bytes]:
    result = await run_logo_child(
        {'url': url, 'local_path': str(local_path) if local_path else None}, root, deadline=SOURCE_DEADLINE,
    )
    return PreparedLogo(base64.b64decode(result['webp'], validate=True), result['background']), base64.b64decode(
        result['source'], validate=True,
    )


def _read_scan_state(root: Path) -> tuple[int, float]:
    try:
        record = json.loads((root / PRIVATE_LOGO_DIR / 'scan.json').read_bytes())
        return int(record['cursor']), float(record['next_scan'])
    except (OSError, ValueError, TypeError, KeyError):
        return 0, 0


def _write_scan_state(root: Path, cursor: int, delay: int) -> None:
    record = {'cursor': cursor, 'next_scan': time() + delay}
    atomic_write(root / PRIVATE_LOGO_DIR / 'scan.json', json.dumps(record).encode())


async def scan_logo_batch(session_factory, root: Path) -> None:
    with scan_lock(root) as owned:
        if not owned:
            return
        cursor, next_scan = _read_scan_state(root)
        if time() < next_scan:
            return
        _write_scan_state(root, cursor, SCAN_INTERVAL)
        async with session_factory() as session:
            result = await session.execute(
                select(Brand.id, Brand.logo_url)
                .where(Brand.id > cursor, Brand.logo_url.is_not(None), Brand.logo_url != '')
                .order_by(Brand.id).limit(SCAN_ROWS)
            )
            candidates = result.all()
        attempts = 0
        for brand_id, url in candidates:
            if attempts >= ATTEMPTS_PER_PASS:
                break
            cursor = brand_id
            key = source_key(url, root)
            if key is None:
                continue
            local_path = local_logo_path(url, root)
            if local_path and read_logo_display(url, root=root):
                continue
            if time() < retry_after(root, key):
                continue
            attempts += 1
            retained = retained_logo_path(url, root) if local_path else None
            source_path = retained if retained and retained.is_file() else local_path
            started = monotonic()
            try:
                prepared, original = await prepare_source(url, source_path, root)
            except LogoProcessingBusy:
                defer_source(root, key, SCAN_INTERVAL)
                continue
            except (TimeoutError, OSError, ValueError) as exc:
                defer_source(root, key, FAILURE_RETRY)
                logger.warning(
                    'Logo preparation deferred brand_id=%s elapsed_seconds=%.3f exception=%s child_exit=%s '
                    'child_exception=%s child_stage=%s',
                    brand_id, monotonic() - started, type(exc).__name__,
                    getattr(exc, 'returncode', None), getattr(exc, 'child_exception', None), getattr(exc, 'child_stage', None),
                )
                continue
            async with session_factory() as session:
                current = await session.scalar(select(Brand.logo_url).where(Brand.id == brand_id))
            if current == url:
                save_logo_display(url, prepared, root=root, expected_key=key, ttl=SOURCE_TTL,
                                  original=original if local_path is None else None)
        if not candidates or (cursor == candidates[-1][0] and len(candidates) < SCAN_ROWS):
            _write_scan_state(root, 0, RESCAN_INTERVAL)
        else:
            _write_scan_state(root, cursor, SCAN_INTERVAL)


async def run_brand_logo_worker(session_factory) -> None:
    while True:
        await asyncio.sleep(SCAN_INTERVAL)
        try:
            await scan_logo_batch(session_factory, file_service.get_upload_root_dir())
        except Exception:  # noqa: BLE001 — transient failures must not kill the worker
            logger.warning('Brand logo scan failed', exc_info=True)
