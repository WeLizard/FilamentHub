import type {
  FilamentChemicalGuidance,
  FilamentEnclosureRequirement,
} from '../types/api';

export interface FilamentHandlingFormValue {
  dryingRequired: boolean;
  dryingTemperatureC: number | '';
  dryingDurationHours: number | '';
  enclosureRequirement: FilamentEnclosureRequirement;
  chamberTemperatureC: number | '';
  bedAdhesivesText: string;
  chemicals: FilamentChemicalGuidance[];
}

export function parseBedAdhesives(value: string): string[] {
  const seen = new Set<string>();
  return value
    .split(/[\n,;]+/)
    .map((item) => item.trim())
    .filter((item) => {
      const key = item.toLocaleLowerCase();
      if (!item || seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, 12);
}

export function normalizeChemicalGuidance(
  chemicals: FilamentChemicalGuidance[],
): FilamentChemicalGuidance[] {
  return chemicals
    .filter((item) => item.name.trim())
    .map((item) => ({
      name: item.name.trim(),
      purpose: item.purpose?.trim() || null,
      safety_note: item.safety_note?.trim() || null,
      hazardous: item.hazardous,
    }))
    .slice(0, 12);
}

export function isHandlingGuidanceComplete(value: FilamentHandlingFormValue): boolean {
  if (value.dryingRequired && (
    value.dryingTemperatureC === '' || value.dryingDurationHours === ''
  )) {
    return false;
  }
  return value.enclosureRequirement !== 'active' || value.chamberTemperatureC !== '';
}

const OFFICIAL_SAFETY_REFERENCE_URLS: Record<string, string> = {
  ru: 'https://protect.gost.ru/gost/details/c4ca13fd-c6ba-4707-bc0a-0aa53cb4a22c',
  en: 'https://unece.org/transport/documents/2025/09/standards/globally-harmonized-system-classification-and-labelling',
  zh: 'https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=67992CA972A4CF9222095CA06064724A',
};

export function chemicalSafetyReferenceUrl(language: string): string {
  const locale = language.split('-')[0];
  return OFFICIAL_SAFETY_REFERENCE_URLS[locale] ?? OFFICIAL_SAFETY_REFERENCE_URLS.en;
}
