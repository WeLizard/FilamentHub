import asyncio
import sys

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.brand import Brand
from app.services import brand_logo_process as process, brand_logo_worker as worker
from app.services.brand_logo_assets import PreparedLogo, read_logo_display
from app.services.brand_logo_process import LogoChildFailure, LogoProcessingBusy, logo_file_lock, run_logo_child


@pytest.mark.skipif(sys.platform != 'linux', reason='Production shared-volume lock uses flock')
@pytest.mark.asyncio
async def test_scan_lock_excludes_a_second_linux_process(tmp_path):
    code = ('from pathlib import Path; import sys\n'
            'from app.services.brand_logo_worker import scan_lock\n'
            'with scan_lock(Path(sys.argv[1])) as locked: print(locked)')
    with worker.scan_lock(tmp_path) as locked:
        assert locked
        child = await asyncio.create_subprocess_exec(
            sys.executable, '-c', code, str(tmp_path), stdout=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(child.communicate(), timeout=12)
        assert out == b'False\n'
    with worker.scan_lock(tmp_path) as locked:
        assert locked


@pytest.mark.skipif(sys.platform != 'linux', reason='Worker uses a shared Linux filesystem lock')
@pytest.mark.asyncio
async def test_failed_image_does_not_stop_scan_and_stale_url_is_not_published(db_session, tmp_path, monkeypatch, caplog):
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False, autoflush=False)
    urls = [f'https://brand.example/{index}.png' for index in range(3)]
    brands = [Brand(name=f'Scan {index}', slug=f'scan-{index}', logo_url=url) for index, url in enumerate(urls)]
    db_session.add_all(brands)
    await db_session.commit()
    stale_brand_id = brands[1].id
    prepared = PreparedLogo(b'test prepared image', '#202329')

    async def prepare(url, path, root):
        assert path is None
        if url == urls[0]:
            raise TimeoutError('secret source detail')
        if url == urls[1]:
            async with session_factory() as session:
                brand = await session.get(Brand, stale_brand_id)
                brand.logo_url = 'https://brand.example/new.png'
                await session.commit()
        return prepared, b'original'

    monkeypatch.setattr(worker, 'prepare_source', prepare)
    await worker.scan_logo_batch(session_factory, tmp_path)
    assert read_logo_display(urls[0], root=tmp_path) is None
    assert read_logo_display(urls[1], root=tmp_path) is None
    assert read_logo_display(urls[2], root=tmp_path) is not None
    assert f'brand_id={brands[0].id}' in caplog.text
    assert 'exception=TimeoutError' in caplog.text
    assert 'secret source detail' not in caplog.text


@pytest.mark.asyncio
async def test_timed_out_child_is_killed_and_reaped(monkeypatch, tmp_path):
    start = asyncio.create_subprocess_exec
    children = []

    async def start_slow(*args, **kwargs):
        child = await start(sys.executable, '-c', 'import time; time.sleep(60)', **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(worker.asyncio, 'create_subprocess_exec', start_slow)
    monkeypatch.setattr(worker, 'SOURCE_DEADLINE', 0.1)
    with pytest.raises(TimeoutError) as failure:
        await worker.prepare_source('https://brand.example/logo.png', None, tmp_path)
    assert children and children[0].returncode is not None
    assert failure.value.returncode == children[0].returncode


@pytest.mark.asyncio
async def test_failed_child_provides_its_class_and_exit_code(tmp_path):
    source = tmp_path / 'malformed-logo'
    source.write_bytes(b'Not a supported image')
    with pytest.raises(LogoChildFailure) as failure:
        await worker.prepare_source('/uploads/brands/malformed.png', source, tmp_path)
    assert failure.value.returncode == 1
    assert failure.value.child_exception == 'ValueError'
    assert failure.value.child_stage == 'decode'
    assert str(source) not in str(failure.value)


@pytest.mark.asyncio
async def test_parent_bounds_child_output_and_reaps_process(tmp_path, monkeypatch):
    start = asyncio.create_subprocess_exec
    children = []

    async def write_excess(*_args, **kwargs):
        child = await start(sys.executable, '-c', 'import sys; sys.stdout.buffer.write(b"x" * 1024)', **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', write_excess)
    monkeypatch.setattr(process, 'MAX_CHILD_OUTPUT_BYTES', 64)
    with pytest.raises(OSError) as failure:
        await run_logo_child({}, tmp_path)
    assert failure.value.child_exception == 'BufferError'
    assert children and children[0].returncode is not None


@pytest.mark.asyncio
async def test_expected_pipe_error_reaches_per_source_handler(tmp_path, monkeypatch):
    async def broken_stderr(*_args):
        raise OSError('secret source detail')

    monkeypatch.setattr(process, '_track_child_stage', broken_stderr)
    with pytest.raises(OSError) as failure:
        await run_logo_child({}, tmp_path)
    assert failure.value.child_exception == 'OSError'
    assert 'secret source detail' not in str(failure.value)


@pytest.mark.asyncio
async def test_upload_and_background_share_processing_capacity(tmp_path, monkeypatch):
    async def unexpected_spawn(*args, **kwargs):
        pytest.fail('A second image process started while the shared lock was occupied')

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', unexpected_spawn)
    with logo_file_lock(tmp_path, 'process.lock') as owned:
        assert owned
        with pytest.raises(LogoProcessingBusy):
            await run_logo_child({'upload': 'unused'}, tmp_path, lock_wait=0.1)
        with pytest.raises(LogoProcessingBusy):
            await worker.prepare_source('https://brand.example/logo.png', None, tmp_path)
