"""Set what the catalog says about materials, for tests without a catalog."""

from app.services import material_reference_service
from app.services.material_reference_service import MaterialReference, TypicalValue


def catalog_says(monkeypatch, **temperatures: tuple[float, float]) -> None:
    """Typical nozzle and bed temperatures per material, as the reference would load them."""
    groups = {
        code: {
            "nozzle": TypicalValue(nozzle, None, None, "catalog", code),
            "bed": TypicalValue(bed, None, None, "catalog", code),
        }
        for code, (nozzle, bed) in temperatures.items()
    }
    monkeypatch.setattr(material_reference_service, "_reference", MaterialReference(groups=groups))
