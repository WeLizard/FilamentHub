import type { PrinterEconomics, PrinterEconomicsUpdate } from '../../api/client';
import type { PowerPart } from './PowerPartsBreakdown';

export interface EconomicsValues {
  purchaseCost: number;
  lifeHours: number;
  powerWatts: number;
  maintenance: number;
  rate: number;
}

export type EconomicsField = keyof EconomicsValues;

export const USAGE_OPTIONS = ['occasional', 'regular', 'intensive'] as const;
export type Usage = (typeof USAGE_OPTIONS)[number];
export const USAGE_HOURS: Record<Usage, number> = {
  occasional: 3000,
  regular: 7000,
  intensive: 12000,
};

export const usageForLifeHours = (lifeHours: number): Usage | null =>
  USAGE_OPTIONS.find((option) => USAGE_HOURS[option] === lifeHours) ?? null;

export const sameCurrency = (left: string | null | undefined, right: string | null | undefined): boolean =>
  Boolean(
    left
    && right
    && left.trim().toUpperCase() === right.trim().toUpperCase(),
  );

export const resolveEditableMoneyValue = (
  rawValue: number | null,
  rawCurrency: string | null | undefined,
  fallbackValue: number,
  fallbackCurrency: string | null | undefined,
  appliedCurrency: string | null | undefined,
  editorCurrency: string,
): number => {
  if (
    rawValue != null
    && sameCurrency(rawCurrency, editorCurrency)
    && sameCurrency(appliedCurrency, editorCurrency)
  ) {
    return rawValue;
  }
  return sameCurrency(fallbackCurrency, editorCurrency) ? fallbackValue : 0;
};

export const calculateDepreciationPerHour = (
  purchaseCost: number,
  lifeHours: number,
  residualValue: number | null = null,
): number => lifeHours > 0
  ? Math.max(0, purchaseCost - Math.max(0, residualValue ?? 0)) / lifeHours
  : 0;

export const resolveEditableMachineRate = (
  saved: PrinterEconomics,
  editorCurrency: string,
): number => {
  if (!sameCurrency(saved.readiness?.money_currency, editorCurrency)) return 0;
  const resolvedRate = saved.readiness?.required_fields.find(
    (field) => field.key === 'machine_hour_rate',
  );
  if (
    typeof resolvedRate?.value === 'number'
    && sameCurrency(resolvedRate.source_currency, editorCurrency)
  ) {
    return resolvedRate.value;
  }
  if (
    saved.machine_hour_rate != null
    && sameCurrency(saved.economics_currency, editorCurrency)
  ) {
    return saved.machine_hour_rate;
  }
  return sameCurrency(saved.calculator_currency, editorCurrency)
    ? saved.effective_machine_hour_rate
    : 0;
};

export const printerEconomicsPatchForField = (
  field: EconomicsField,
  value: number | null,
  currency?: { stored: string | null | undefined; editor: string },
): PrinterEconomicsUpdate => {
  let patch: PrinterEconomicsUpdate;
  switch (field) {
    case 'purchaseCost':
      patch = { purchase_cost: value };
      break;
    case 'lifeHours':
      return { useful_life_hours: value == null || value <= 0 ? null : Math.round(value) };
    case 'powerWatts':
      return { average_power_watts: value == null || value <= 0 ? null : value };
    case 'maintenance':
      patch = { maintenance_cost_per_hour: value };
      break;
    case 'rate':
      patch = { machine_hour_rate: value };
      break;
  }
  if (
    currency
    && (!currency.stored || currency.stored.trim().toUpperCase() !== currency.editor.trim().toUpperCase())
  ) {
    patch.economics_currency = currency.editor;
  }
  return patch;
};

const POWER_PART_API_FIELDS = {
  hotend: 'power_hotend_w',
  bed: 'power_bed_w',
  steppers: 'power_steppers_w',
  electronics: 'power_electronics_w',
} as const satisfies Record<PowerPart, keyof PrinterEconomicsUpdate>;

/**
 * The server only uses a complete breakdown, so editing one part saves all four:
 * parts nobody typed keep what the form showed for them.
 */
export const printerPowerPartsPatch = (
  parts: Record<PowerPart, number | null>,
  fallback: Partial<Record<PowerPart, number>>,
): PrinterEconomicsUpdate => {
  const patch: PrinterEconomicsUpdate = {};
  for (const part of Object.keys(POWER_PART_API_FIELDS) as PowerPart[]) {
    patch[POWER_PART_API_FIELDS[part]] = parts[part] ?? fallback[part] ?? 0;
  }
  return patch;
};
