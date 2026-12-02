#!/usr/bin/env python3
"""Give one development account the whole chain the product is about.

    catalog printer -> Orca configuration -> print profile
          |                  |
    physical printer -> feed system -> slot -> spool -> catalog filament -> preset

The other dev seeds write rows straight into the database. This one goes through
the HTTP API with the account's own token, the way the website does, so a
request the site depends on and the server refuses shows up here as a failed
step instead of as a screen that quietly has nothing to show. Only lookups
("does it exist already?") read the database.

Re-running it creates nothing twice. It never deletes or rewrites existing rows.
Development only: it refuses any database that is not local and named "dev".

Run inside the dev backend container, where the application is importable
(PowerShell)::

    docker cp scripts/seed_dev_full_chain.py filamenthub_backend_dev:/tmp/seed_dev_full_chain.py
    docker exec filamenthub_backend_dev python /tmp/seed_dev_full_chain.py --user-id 9
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path
from typing import Any

_repository_backend = Path(__file__).resolve().parent.parent / "backend"
BACKEND_DIR = _repository_backend if _repository_backend.is_dir() else Path.cwd()
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

for stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")

LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres-dev"}
MARK = "dev full chain"

CATALOG_PRINTERS: tuple[dict[str, Any], ...] = (
    {
        "name": "Bambu Lab P1S",
        "manufacturer": "Bambu Lab",
        "model": "P1S",
        "slug": "bambu-lab-p1s",
        "technology": "FDM",
        "build_volume_x": 256,
        "build_volume_y": 256,
        "build_volume_z": 256,
        "nozzle_diameter": 0.4,
    },
    {
        "name": "Voron 2.4 350",
        "manufacturer": "Voron",
        "model": "2.4 350",
        "slug": "voron-2-4-350",
        "technology": "FDM",
        "build_volume_x": 350,
        "build_volume_y": 350,
        "build_volume_z": 340,
        "nozzle_diameter": 0.4,
    },
)

# key, name, catalog printer slug, nozzle
CONFIGURATIONS = (
    ("p1s-04", "Bambu Lab P1S 0.4 nozzle", "bambu-lab-p1s", 0.4),
    ("p1s-06", "Bambu Lab P1S 0.6 nozzle", "bambu-lab-p1s", 0.6),
    ("voron-04", "Voron 2.4 350 0.4 nozzle", "voron-2-4-350", 0.4),
)

# key, name, layer height, configuration keys
PRINT_PROFILES = (
    ("p1s-020", "0.20mm Standard @P1S", 0.2, ("p1s-04", "p1s-06")),
    ("voron-020", "0.20mm Standard @Voron", 0.2, ("voron-04",)),
)

# name, catalog printer slug, configuration keys, feed (name, kind, slot labels)
PHYSICAL_PRINTERS = (
    ("P1S в мастерской", "bambu-lab-p1s", ("p1s-04", "p1s-06"), ("AMS", "ams", ("1", "2", "3", "4"))),
    ("Voron 2.4", "voron-2-4-350", ("voron-04",), ("Прямая подача", "direct_feed", ("1",))),
)

# comment suffix, initial g, used g
SPOOLS = (("A", 1000.0, 150.0), ("B", 1000.0, 940.0), ("C", 750.0, 0.0), ("D", 1000.0, 400.0))


class Step:
    def __init__(self) -> None:
        self.failed = 0

    def ok(self, what: str, state: str) -> None:
        print(f"  [{state:7}] {what}")

    def fail(self, what: str, response: Any) -> None:
        self.failed += 1
        print(f"  [FAILED ] {what}: HTTP {response.status_code} {response.text[:300]}")


async def seed(user_id: int, base_url: str) -> int:
    import httpx
    from sqlalchemy import select

    from app.core.config import settings
    from app.core.security import create_access_token
    from app.db.session import AsyncSessionLocal
    from app.models.filament import Filament
    from app.models.preset import Preset
    from app.models.print_profile import PrintProfile
    from app.models.printer import Printer
    from app.models.printer_profile import PrinterProfile
    from app.models.user import User, UserRole
    from app.models.user_printer_device import UserPrinterDevice
    from app.models.user_spool import UserSpool

    if settings.POSTGRES_HOST not in LOCAL_DB_HOSTS or "dev" not in settings.POSTGRES_DB.lower():
        print(f"Refusing: {settings.POSTGRES_HOST}/{settings.POSTGRES_DB} is not a local dev database.")
        return 2

    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        admin = await db.scalar(select(User).where(User.role == UserRole.ADMIN).order_by(User.id))
        if user is None or admin is None:
            print("Refusing: the account or an administrator account does not exist.")
            return 2
        filaments = list(
            (
                await db.execute(
                    select(Filament).where(Filament.active.is_(True)).order_by(Filament.id).limit(len(SPOOLS))
                )
            ).scalars()
        )
        if len(filaments) < len(SPOOLS):
            print("Refusing: the dev catalogue has too few active filaments.")
            return 2
        filament_ids = [filament.id for filament in filaments]
        user_token = {"Authorization": "Bearer " + create_access_token({"sub": user.email})}
        admin_token = {"Authorization": "Bearer " + create_access_token({"sub": admin.email})}

    step = Step()
    prefix = f"dev-chain-u{user_id}"

    async def one(model: Any, *where: Any) -> Any:
        async with AsyncSessionLocal() as db:
            return await db.scalar(select(model).where(*where).order_by(model.id))

    async with httpx.AsyncClient(base_url=base_url, timeout=60) as http:
        print("Catalog printers")
        printer_ids: dict[str, int] = {}
        for definition in CATALOG_PRINTERS:
            row = await one(Printer, Printer.slug == definition["slug"])
            if row is None:
                response = await http.post("/admin/printers", json=definition, headers=admin_token)
                if response.status_code >= 300:
                    step.fail(definition["name"], response)
                    continue
                printer_ids[definition["slug"]] = response.json()["id"]
                step.ok(definition["name"], "created")
            else:
                printer_ids[definition["slug"]] = row.id
                step.ok(definition["name"], "exists")

        print("Orca configurations")
        config_ids: dict[str, int] = {}
        for key, name, printer_slug, nozzle in CONFIGURATIONS:
            slug = f"{prefix}-{key}"
            row = await one(PrinterProfile, PrinterProfile.slug == slug)
            if row is None:
                response = await http.post(
                    "/printer-profiles/",
                    headers=user_token,
                    json={
                        "name": name,
                        "slug": slug,
                        "printer_id": printer_ids.get(printer_slug),
                        "nozzle_diameters": [nozzle],
                        "printable_height_mm": 250,
                        "notes": MARK,
                        "orcaslicer_settings": {"nozzle_diameter": [str(nozzle)], "printer_variant": str(nozzle)},
                    },
                )
                if response.status_code >= 300:
                    step.fail(name, response)
                    continue
                config_ids[key] = response.json()["id"]
                step.ok(name, "created")
            else:
                config_ids[key] = row.id
                step.ok(name, "exists")

        print("Print profiles")
        for key, name, layer, config_keys in PRINT_PROFILES:
            slug = f"{prefix}-{key}"
            if await one(PrintProfile, PrintProfile.slug == slug) is not None:
                step.ok(name, "exists")
                continue
            response = await http.post(
                "/print-profiles/",
                headers=user_token,
                json={
                    "name": name,
                    "slug": slug,
                    "layer_height_mm": layer,
                    "default_nozzle": "0.4",
                    "notes": MARK,
                    "printer_profile_ids": [config_ids[k] for k in config_keys if k in config_ids],
                    "orcaslicer_settings": {"layer_height": str(layer)},
                },
            )
            step.ok(name, "created") if response.status_code < 300 else step.fail(name, response)

        print("Physical printers")
        device_ids: list[int] = []
        for name, printer_slug, config_keys, (feed_name, feed_kind, labels) in PHYSICAL_PRINTERS:
            row = await one(UserPrinterDevice, UserPrinterDevice.user_id == user_id, UserPrinterDevice.name == name)
            if row is not None:
                device_ids.append(row.id)
                step.ok(name, "exists")
                continue
            response = await http.post(
                "/physical-printers",
                headers=user_token,
                json={
                    "name": name,
                    "printer_id": printer_ids.get(printer_slug),
                    "printer_profile_ids": [config_ids[k] for k in config_keys if k in config_ids],
                    "request_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{prefix}-{printer_slug}")),
                    "material_system": {
                        "name": feed_name,
                        "kind": feed_kind,
                        "provider": "manual",
                        "slots": [
                            {"provider_index": index, "label": label, "kind": "slot"}
                            for index, label in enumerate(labels)
                        ],
                    },
                },
            )
            if response.status_code >= 300:
                step.fail(name, response)
                continue
            device_ids.append(response.json()["id"])
            step.ok(name, "created")

        print("Spools")
        spool_ids: list[int] = []
        for (suffix, initial, used), filament_id in zip(SPOOLS, filament_ids, strict=True):
            comment = f"{MARK} {suffix}"
            row = await one(UserSpool, UserSpool.user_id == user_id, UserSpool.comment == comment)
            if row is not None:
                spool_ids.append(row.id)
                step.ok(comment, "exists")
                continue
            response = await http.post(
                "/spools",
                headers=user_token,
                json={
                    "filament_id": filament_id,
                    "initial_weight_g": initial,
                    "used_weight_g": used,
                    "state": "active",
                    "source": "catalog",
                    "comment": comment,
                    "price": 1890,
                    "currency": "RUB",
                },
            )
            if response.status_code >= 300:
                step.fail(comment, response)
                continue
            spool_ids.append(response.json()["id"])
            step.ok(comment, "created")

        print("Presets")
        preset_ids: list[int] = []
        for index, filament_id in enumerate(filament_ids[:3]):
            name = f"Dev chain preset {index + 1}"
            row = await one(Preset, Preset.user_id == user_id, Preset.name == name)
            if row is not None:
                preset_ids.append(row.id)
                step.ok(name, "exists")
                continue
            response = await http.post(
                "/presets/",
                headers=user_token,
                json={
                    "name": name,
                    "description": MARK,
                    "filament_id": filament_id,
                    "extruder_temp": 240,
                    "bed_temp": 75,
                    "flow_rate": 0.97,
                    "fan_speed": 40,
                    "printer_ids": [printer_ids[slug] for slug in ("bambu-lab-p1s",) if slug in printer_ids],
                },
            )
            if response.status_code >= 300:
                step.fail(name, response)
                continue
            preset_ids.append(response.json()["id"])
            step.ok(name, "created")

        print("Spools in slots")
        free_spools = list(spool_ids)
        for device_id in device_ids:
            response = await http.get(f"/physical-printers/{device_id}", headers=user_token)
            if response.status_code >= 300:
                step.fail(f"printer {device_id}", response)
                continue
            printer = response.json()
            slots = [slot for system in printer["material_systems"] for slot in system["slots"] if slot["active"]]
            held = {slot["assignment"]["spool_id"] for slot in slots if slot.get("assignment")}
            free_spools = [spool_id for spool_id in free_spools if spool_id not in held]
            # The last slot of a multi-slot system stays empty on purpose.
            for slot in slots[: max(1, len(slots) - 1)]:
                label = f"{printer['name']} · slot {slot['label'] or slot['provider_index']}"
                if slot.get("assignment") and slot["assignment"].get("spool_id"):
                    step.ok(label, "exists")
                    continue
                if not free_spools:
                    break
                spool_id = free_spools.pop(0)
                response = await http.patch(
                    f"/physical-printers/{device_id}/material-slots/{slot['id']}",
                    headers=user_token,
                    json={
                        "expected_revision": slot["assignment_revision"],
                        "expected_spool_id": None,
                        "spool_id": spool_id,
                        "preset_id": preset_ids[0] if preset_ids else None,
                    },
                )
                step.ok(label, "created") if response.status_code < 300 else step.fail(label, response)

        print("A print")
        if device_ids and spool_ids:
            response = await http.post(
                "/print-jobs",
                headers=user_token,
                json={
                    "idempotency_key": f"{prefix}-first-print",
                    "title": "Dev chain bracket",
                    "physical_printer_id": device_ids[0],
                    "estimated_duration_s": 5400,
                    "materials": [{"spool_id": spool_ids[0], "planned_weight_g": 42}],
                },
            )
            step.ok("Dev chain bracket", "sent") if response.status_code < 300 else step.fail("print job", response)

    print("Done." if step.failed == 0 else f"Done with {step.failed} failed step(s).")
    return 0 if step.failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user-id", type=int, required=True, help="the dev account that receives the chain")
    parser.add_argument(
        "--api",
        default=os.environ.get("FH_API_BASE", "http://localhost:8000/api/v1"),
        help="base URL of the dev API as seen from where the script runs",
    )
    arguments = parser.parse_args()
    return asyncio.run(seed(arguments.user_id, arguments.api))


if __name__ == "__main__":
    raise SystemExit(main())
