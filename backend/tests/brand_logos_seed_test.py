"""The 2026-12-09 logo seed runs inside a production deploy: it must never
replace a logo or land on a different brand that took the same id."""

import importlib.util
import json
import shutil
from pathlib import Path

import sqlalchemy as sa

from app.services import file_service

MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "brand_logos_found_20261209.py"


def _migration():
    spec = importlib.util.spec_from_file_location("brand_logos_found_20261209", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_assigns_only_free_matching_brands_and_is_repeatable(tmp_path, monkeypatch):
    migration = _migration()
    shipped = json.loads((migration.SEED_DIR / "manifest.json").read_text(encoding="utf-8"))["items"][0]
    seed = tmp_path / "seed"
    seed.mkdir()
    for brand_id in (1, 2, 3):
        shutil.copy(migration.SEED_DIR / shipped["file"], seed / f"{brand_id}.webp")
    (seed / "manifest.json").write_text(json.dumps({"items": [
        {"brand_id": 1, "name": "Free Brand", "file": "1.webp"},
        {"brand_id": 2, "name": "Has Logo", "file": "2.webp"},
        {"brand_id": 3, "name": "Old Name", "file": "3.webp"},
    ]}), encoding="utf-8")
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(file_service, "get_upload_root_dir", lambda: uploads)

    engine = sa.create_engine("sqlite://")
    with engine.begin() as bind:
        bind.execute(sa.text("CREATE TABLE brands (id INTEGER PRIMARY KEY, name TEXT, logo_url TEXT)"))
        bind.execute(sa.text(
            "INSERT INTO brands VALUES (1, 'free brand', NULL), (2, 'Has Logo', '/uploads/brand_logos/2_keep.png'),"
            " (3, 'Renamed', NULL)"
        ))
        assert migration.assign_seed_logos(bind, seed) == [1]
        assert migration.assign_seed_logos(bind, seed) == []
        rows: dict[int, str | None] = {
            row.id: row.logo_url for row in bind.execute(sa.text("SELECT id, logo_url FROM brands"))
        }

    stored = rows[1] or ""
    assert stored.startswith("/uploads/brand_logos/1_") and stored.endswith(".webp")
    assert (uploads / stored.removeprefix("/uploads/")).is_file()
    assert rows[2] == "/uploads/brand_logos/2_keep.png"
    assert rows[3] is None
