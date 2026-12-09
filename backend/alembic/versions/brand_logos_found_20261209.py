"""Brand logos: give existing brands the logos found for them on 2026-12-09.

Data only. ``alembic/data/brand_logos_20261209`` holds one WebP per brand and a
manifest of brand id and name. A logo is stored the way the admin upload stores
it (the file plus its prepared display copy in the uploads volume) and set only
on a brand with that id and the same name that still has no logo, so a renamed
brand or one whose logo was set meanwhile is left alone. Running it twice does
nothing new.

The downgrade leaves the logos in place: they are ordinary brand data by then,
and an administrator may already have kept or replaced them.
"""

import json
import logging
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "brand_logos_found_20261209"
down_revision = "agent_proposals"
branch_labels = None
depends_on = None

SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "brand_logos_20261209"
logger = logging.getLogger("alembic.runtime.migration")


def assign_seed_logos(bind, seed_dir: Path = SEED_DIR) -> list[int]:
    """Store and assign the seed logos; return the ids of brands that got one."""
    manifest = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
    assigned: list[int] = []
    for item in manifest["items"]:
        brand = bind.execute(
            sa.text("SELECT name, logo_url FROM brands WHERE id = :id"), {"id": item["brand_id"]},
        ).first()
        if brand is None or brand.logo_url or brand.name.casefold() != item["name"].casefold():
            continue
        # Imported here: databases without these brands (dev, tests) never need
        # the image code, so a later refactor of it cannot break this revision.
        from app.services.brand_logo_assets import prepare_logo
        from app.services.file_service import persist_brand_logo

        content = (seed_dir / item["file"]).read_bytes()
        try:
            logo_url = persist_brand_logo(
                item["brand_id"], (content, ".webp", prepare_logo(content, ".webp"), content),
            )
        except Exception:
            # One unreadable file must not stop a deploy; the brand keeps no logo.
            logger.warning("Seed logo for brand %s was not stored", item["brand_id"], exc_info=True)
            continue
        bind.execute(
            sa.text("UPDATE brands SET logo_url = :url WHERE id = :id AND logo_url IS NULL"),
            {"url": logo_url, "id": item["brand_id"]},
        )
        assigned.append(item["brand_id"])
    return assigned


def upgrade() -> None:
    assigned = assign_seed_logos(op.get_bind())
    logger.info("Seed logos assigned to %d brands", len(assigned))


def downgrade() -> None:
    pass
