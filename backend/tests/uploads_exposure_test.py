"""The uploads mount must never hand out anything but user-facing files."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.main import PublicStaticFiles, app


@pytest.mark.parametrize(
    "path",
    [
        "database_dumps/backup.sql",
        "database_dumps/nested/backup.sql.gz",
        "brand_requests/proof.pdf",
        "printer_requests/proof.pdf",
        "wiki_media/ab/asset.webp",
    ],
)
def test_protected_prefixes_cover_what_must_not_be_public(path: str):
    assert path.startswith(PublicStaticFiles._protected_prefixes)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/uploads/database_dumps/filamenthub_backup_20251214_195555.sql",
        "/uploads/database_dumps/anything.sql.gz",
    ],
)
async def test_a_database_dump_is_never_served(client: AsyncClient, path: str):
    response = await client.get(path)
    assert response.status_code == 404


def test_managed_wiki_media_is_never_served_by_the_public_uploads_mount(tmp_path):
    media_dir = tmp_path / "wiki_media" / "ab"
    media_dir.mkdir(parents=True)
    (media_dir / "asset.webp").write_bytes(b"private staged image")
    static_app = Starlette()
    static_app.mount("/uploads", PublicStaticFiles(directory=tmp_path))

    with TestClient(static_app) as client:
        response = client.get("/uploads/wiki_media/ab/asset.webp")

    assert response.status_code == 404


@pytest.mark.parametrize("path", [
    "brand_logo_internal/source.svg",
    "%62rand_logo_internal/source.svg",
    "BRAND_LOGO_INTERNAL/source.svg",
    "brand_logos/%2e%2e/brand_logo_internal/source.svg",
])
def test_original_logo_processing_data_is_private(tmp_path, path):
    internal = tmp_path / "brand_logo_internal"
    internal.mkdir()
    (internal / "source.svg").write_bytes(b"private")
    mixed_case = tmp_path / "BRAND_LOGO_INTERNAL"
    mixed_case.mkdir(exist_ok=True)
    (mixed_case / "source.svg").write_bytes(b"private")
    (tmp_path / "brand_logos").mkdir()
    static_app = Starlette()
    static_app.mount("/uploads", PublicStaticFiles(directory=tmp_path))
    with TestClient(static_app) as client:
        assert client.get(f"/uploads/{path}").status_code == 404


@pytest.mark.parametrize("directory", ["brands", "brand_logos"])
def test_legacy_svg_does_not_become_a_public_same_origin_document(tmp_path, directory):
    target = tmp_path / directory
    target.mkdir()
    (target / "original.svg").write_bytes(b"<svg/>")
    static_app = Starlette()
    static_app.mount("/uploads", PublicStaticFiles(directory=tmp_path))
    with TestClient(static_app) as client:
        assert client.get(f"/uploads/{directory}/original.svg").status_code == 404


@pytest.mark.parametrize("directory", ["avatars", "brand_logos"])
@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_versioned_public_images_are_immutable(tmp_path, directory: str, method: str):
    image_dir = tmp_path / directory
    image_dir.mkdir()
    (image_dir / "1_deadbeef.webp").write_bytes(b"image")
    static_app = Starlette()
    static_app.mount("/uploads", PublicStaticFiles(directory=tmp_path))

    with TestClient(static_app) as client:
        response = client.request(method, f"/uploads/{directory}/1_deadbeef.webp")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested", "status"),
    [("bytes=0-4", 206), ("bytes=0-1,3-4", 200), ("bytes=" + "1" * 50_000, 200)],
)
async def test_only_a_plain_byte_range_reaches_the_file_server(
    client: AsyncClient, requested: str, status: int
):
    """A long Range header held a worker for seconds; two ranges broke the answer."""
    uploads = next(route.app for route in app.routes if getattr(route, "name", "") == "uploads")
    name = f"avatars/range-{uuid4().hex}.webp"
    target = Path(uploads.directory) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"0123456789")
    try:
        response = await client.get(f"/uploads/{name}", headers={"Range": requested})
    finally:
        target.unlink()
    assert response.status_code == status
    assert response.content == (b"01234" if status == 206 else b"0123456789")
