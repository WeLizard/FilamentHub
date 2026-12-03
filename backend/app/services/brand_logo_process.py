"""One bounded image subprocess at a time across workers sharing uploads."""

import asyncio
import json
import re
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from time import monotonic

from app.services.brand_logo_assets import PRIVATE_LOGO_DIR

SOURCE_DEADLINE = 10
UPLOAD_LOCK_WAIT = 12
MAX_CHILD_OUTPUT_BYTES = 4 * 1024 * 1024
CHILD_STAGES = {b'startup', b'read', b'decode', b'prepare', b'serialize'}


class LogoProcessingBusy(RuntimeError):
    pass


class LogoChildFailure(ValueError):
    def __init__(self, returncode: int, child_exception: str | None, child_stage: str):
        super().__init__('Logo source could not be prepared')
        self.returncode = returncode
        self.child_exception = child_exception
        self.child_stage = child_stage


class LogoChildTimeout(TimeoutError):
    def __init__(self, returncode: int | None, child_stage: str):
        super().__init__('Logo source exceeded the processing deadline')
        self.returncode = returncode
        self.child_stage = child_stage


class LogoChildTransportError(OSError):
    def __init__(self, returncode: int | None, child_exception: str, child_stage: str):
        super().__init__('Could not read the logo processor response')
        self.returncode = returncode
        self.child_exception = child_exception
        self.child_stage = child_stage


def _reported_exception(output: bytes) -> str | None:
    if not output or len(output) > 256:
        return None
    try:
        report = json.loads(output)
    except ValueError:
        return None
    value = report.get('error_class') if isinstance(report, dict) else None
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', value):
        return value
    return None


async def _track_child_stage(stream: asyncio.StreamReader, stage: list[str]) -> None:
    pending = b''
    while chunk := await stream.read(512):
        *lines, pending = (pending + chunk).split(b'\n')
        for line in lines:
            name = line.removeprefix(b'logo-stage=')
            if line.startswith(b'logo-stage=') and name in CHILD_STAGES:
                stage[0] = name.decode('ascii')
        pending = pending[-64:]


async def _read_child_output(stream: asyncio.StreamReader) -> bytes:
    data = bytearray()
    while chunk := await stream.read(min(65_536, MAX_CHILD_OUTPUT_BYTES + 1 - len(data))):
        data.extend(chunk)
        if len(data) > MAX_CHILD_OUTPUT_BYTES:
            raise BufferError('Logo processor response exceeds the byte limit')
    return bytes(data)


async def _send_child_input(stream: asyncio.StreamWriter, payload: bytes) -> None:
    try:
        stream.write(payload)
        await stream.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        stream.close()


async def _communicate_with_stage(child: asyncio.subprocess.Process, payload: bytes, stage: list[str]) -> bytes:
    tasks = (
        asyncio.create_task(_read_child_output(child.stdout)),
        asyncio.create_task(_track_child_stage(child.stderr, stage)),
        asyncio.create_task(_send_child_input(child.stdin, payload)),
        asyncio.create_task(child.wait()),
    )
    try:
        stdout, *_ = await asyncio.gather(*tasks)
        return stdout
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _discard_channel(stream: asyncio.StreamReader) -> None:
    while await stream.read(65_536):
        pass


async def _stop_child(child: asyncio.subprocess.Process) -> None:
    if child.returncode is None:
        with suppress(ProcessLookupError):
            child.kill()
    child.stdin.close()
    await asyncio.gather(
        child.wait(), _discard_channel(child.stdout), _discard_channel(child.stderr), return_exceptions=True,
    )


@contextmanager
def logo_file_lock(root: Path, name: str):
    private = root / PRIVATE_LOGO_DIR
    private.mkdir(parents=True, exist_ok=True)
    with (private / name).open('ab+') as lock:
        if sys.platform == 'win32':
            import msvcrt

            if lock.tell() == 0:
                lock.write(b'\0')
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
            else:
                try:
                    yield True
                finally:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                try:
                    yield True
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)


async def _run_child(payload: bytes, deadline: float) -> dict:
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        sys.executable, '-m', 'app.services.brand_logo_source',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    ))
    child = None
    stage = ['spawn']
    completed = False
    try:
        try:
            async with asyncio.timeout(deadline):
                child = await asyncio.shield(spawn)
                stdout = await _communicate_with_stage(child, payload, stage)
                completed = True
        finally:
            if child is None:
                with suppress(OSError):
                    child = await spawn
            if child is not None and not completed:
                await _stop_child(child)
    except TimeoutError as exc:
        raise LogoChildTimeout(child.returncode if child is not None else None, stage[0]) from exc
    except (OSError, EOFError, BufferError) as exc:
        raise LogoChildTransportError(
            child.returncode if child is not None else None, type(exc).__name__, stage[0],
        ) from exc

    if child.returncode != 0:
        raise LogoChildFailure(child.returncode, _reported_exception(stdout), stage[0])
    return json.loads(stdout)


async def run_logo_child(
    request: dict, root: Path, *, deadline: float = SOURCE_DEADLINE, lock_wait: float = 0,
) -> dict:
    end = monotonic() + lock_wait
    while True:
        with logo_file_lock(root, 'process.lock') as owned:
            if owned:
                return await _run_child(json.dumps(request).encode(), deadline)
        remaining = end - monotonic()
        if remaining <= 0:
            raise LogoProcessingBusy('Shared logo processor is occupied')
        await asyncio.sleep(min(0.1, remaining))
