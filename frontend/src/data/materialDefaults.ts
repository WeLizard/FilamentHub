/**
 * Typical temperatures for a material type, used to prefill a new preset.
 *
 * Only the two required temperatures are prefilled: the person sees and edits
 * them on the first tab. Everything else (flow, fan, retraction, pressure
 * advance, volumetric speed, shrink...) is left empty, so Orca takes it from
 * the parent material profile and the printer. A form value the person never
 * typed must not land in a preset: a hardcoded 5 mm retraction overrode a
 * Bambu A1's 0.8 mm and broke prints (production, 2026-12-08).
 */

export interface MaterialDefaults {
  extruder_temp: number;
  bed_temp: number;
}

export const MATERIAL_DEFAULTS: Record<string, MaterialDefaults> = {
  ABS: { extruder_temp: 270, bed_temp: 90 },
  PLA: { extruder_temp: 210, bed_temp: 60 },
  PETG: { extruder_temp: 240, bed_temp: 80 },
  TPU: { extruder_temp: 230, bed_temp: 60 },
  ASA: { extruder_temp: 270, bed_temp: 100 },
  PA: { extruder_temp: 260, bed_temp: 80 },
  PC: { extruder_temp: 280, bed_temp: 110 },
  PVA: { extruder_temp: 200, bed_temp: 60 },
};

export function getMaterialDefaults(materialType: string): MaterialDefaults | null {
  return MATERIAL_DEFAULTS[materialType.toUpperCase()] || null;
}

/** Prefill the required temperatures of a new preset for this material type. */
export function applyMaterialDefaults(
  materialType: string,
  setters: {
    setExtruderTemp: (value: number) => void;
    setBedTemp: (value: number) => void;
  },
): void {
  const defaults = getMaterialDefaults(materialType);
  if (!defaults) return;
  setters.setExtruderTemp(defaults.extruder_temp);
  setters.setBedTemp(defaults.bed_temp);
}

// Порядок базовых типов в выпадающих списках: сначала распространённые
// «короткие» типы, затем (по алфавиту) подробные варианты (PLA Max, PLA Pro,
// -CF/-GF и т.д.). Список легко переупорядочить под предпочтения.
export const BASE_TYPE_PRIORITY = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC', 'PVA', 'PET', 'HIPS', 'PP'];

export function sortMaterialTypes(types: string[]): string[] {
  const priorityIndex = (type: string): number => {
    const i = BASE_TYPE_PRIORITY.indexOf(type.toUpperCase());
    return i === -1 ? Number.MAX_SAFE_INTEGER : i;
  };
  return [...types].sort((a, b) => {
    const diff = priorityIndex(a) - priorityIndex(b);
    return diff !== 0 ? diff : a.localeCompare(b);
  });
}

