import type { CalculatorProfileResponse, CalculatorProfileUpdate, PricingMethod, RoundingMode } from '../types/api';
import { CALCULATOR_DEFAULTS_STORAGE_KEY } from './calculatorDefaults';
import { normalizeCurrency } from './currency';
import { safeStorage } from './storage';

export interface CalculatorFormState {
  selectedFilamentId: number | '';
  pricingMethod: PricingMethod;
  weightG: number;
  supportsWeightG: number;
  supportsLossCoefficient: number;
  spoolPrice: number;
  spoolWeightKg: number;
  deliveryCost: number;
  timeHours: number;
  timeMinutes: number;
  timeSec: number;
  pricePerHour: number;
  electricityCostPerKwh: number;
  printerPowerW: number;
  powerHotendW: number;
  powerBedW: number;
  powerSteppersW: number;
  powerElectronicsW: number;
  scanningPrice: number;
  modelingHours: number;
  modelingMinutes: number;
  modelingRatePerHour: number;
  postprocessingHours: number;
  postprocessingMinutes: number;
  postprocessingRatePerHour: number;
  printingRatePerHour: number;
  amortizationRatePerHour: number;
  maintenanceCostPerHour: number;
  printerPurchasePrice: number;
  printerUsefulHours: number;
  quantity: number;
  overheadPercent: number;
  markupPercent: number;
  taxRatePercent: number;
  urgencyCoefficient: number;
  complexityCoefficient: number;
  volumeDiscountCoefficient: number;
  fixedCosts: number;
  bedPrepCostPerPrint: number;
  minOrderPrice: number;
  roundToNearest: number;
  roundingMode: RoundingMode;
}

export const DEFAULT_FORM_STATE: CalculatorFormState = {
  selectedFilamentId: '',
  pricingMethod: 'combined',
  weightG: 0,
  supportsWeightG: 0,
  supportsLossCoefficient: 1.2,
  spoolPrice: 0,
  spoolWeightKg: 1,
  deliveryCost: 0,
  timeHours: 0,
  timeMinutes: 0,
  timeSec: 0,
  pricePerHour: 170,
  electricityCostPerKwh: 6,
  printerPowerW: 350,
  powerHotendW: 0,
  powerBedW: 0,
  powerSteppersW: 0,
  powerElectronicsW: 0,
  scanningPrice: 0,
  modelingHours: 0,
  modelingMinutes: 0,
  modelingRatePerHour: 934,
  postprocessingHours: 0,
  postprocessingMinutes: 0,
  postprocessingRatePerHour: 100,
  printingRatePerHour: 170,
  amortizationRatePerHour: 16,
  maintenanceCostPerHour: 0,
  printerPurchasePrice: 0,
  printerUsefulHours: 0,
  quantity: 1,
  overheadPercent: 20,
  markupPercent: 30,
  taxRatePercent: 0,
  urgencyCoefficient: 1.0,
  complexityCoefficient: 1.0,
  volumeDiscountCoefficient: 1.0,
  fixedCosts: 0,
  bedPrepCostPerPrint: 0,
  minOrderPrice: 0,
  roundToNearest: 10,
  roundingMode: 'up',
};

export type CalculatorStaticSettingKey =
  | 'electricityCostPerKwh'
  | 'printerPowerW'
  | 'powerHotendW'
  | 'powerBedW'
  | 'powerSteppersW'
  | 'powerElectronicsW'
  | 'modelingRatePerHour'
  | 'postprocessingRatePerHour'
  | 'printingRatePerHour'
  | 'amortizationRatePerHour'
  | 'maintenanceCostPerHour'
  | 'printerPurchasePrice'
  | 'printerUsefulHours'
  | 'overheadPercent'
  | 'markupPercent'
  | 'taxRatePercent'
  | 'fixedCosts'
  | 'bedPrepCostPerPrint'
  | 'minOrderPrice'
  | 'roundToNearest'
  | 'roundingMode';
export type CalculatorStaticSettings = Pick<CalculatorFormState, CalculatorStaticSettingKey>;

const STATIC_SETTING_API_KEYS: Record<CalculatorStaticSettingKey, keyof CalculatorProfileUpdate> = {
  electricityCostPerKwh: 'electricity_cost_per_kwh',
  printerPowerW: 'printer_power_w',
  powerHotendW: 'power_hotend_w',
  powerBedW: 'power_bed_w',
  powerSteppersW: 'power_steppers_w',
  powerElectronicsW: 'power_electronics_w',
  modelingRatePerHour: 'modeling_rate_per_hour',
  postprocessingRatePerHour: 'postprocessing_rate_per_hour',
  printingRatePerHour: 'printing_rate_per_hour',
  amortizationRatePerHour: 'amortization_rate_per_hour',
  maintenanceCostPerHour: 'maintenance_cost_per_hour',
  printerPurchasePrice: 'printer_purchase_price',
  printerUsefulHours: 'printer_useful_hours',
  overheadPercent: 'overhead_percent',
  markupPercent: 'markup_percent',
  taxRatePercent: 'tax_rate_percent',
  fixedCosts: 'fixed_costs',
  bedPrepCostPerPrint: 'bed_prep_cost_per_print',
  minOrderPrice: 'min_order_price',
  roundToNearest: 'round_to_nearest',
  roundingMode: 'rounding_mode',
};

export const calculatorProfilePatchForField = <K extends CalculatorStaticSettingKey>(
  field: K,
  value: CalculatorFormState[K],
): CalculatorProfileUpdate => ({
  [STATIC_SETTING_API_KEYS[field]]:
    field === 'printerUsefulHours' ? Math.round(value as number) : value,
} as CalculatorProfileUpdate);

export const mergeCalculatorProfilePatches = (
  current: CalculatorProfileUpdate,
  next: CalculatorProfileUpdate,
): CalculatorProfileUpdate => ({ ...current, ...next });

export const isLatestCalculatorProfileRequest = (
  requestSequence: number,
  latestSequence: number,
): boolean => requestSequence === latestSequence;

export const calculatorCurrencyFromProfile = (
  profile: Pick<CalculatorProfileResponse, 'currency'>,
): string => normalizeCurrency(profile.currency);

export const calculatorCurrencyAfterFailedSave = (
  visibleCurrency: string,
  confirmedCurrency: string,
  requestChangedCurrency: boolean,
  requestSequence: number,
  latestSequence: number,
): string => (
  requestChangedCurrency && isLatestCalculatorProfileRequest(requestSequence, latestSequence)
    ? confirmedCurrency
    : visibleCurrency
);

export const extractStaticSettings = (form: CalculatorFormState): CalculatorStaticSettings => ({
  electricityCostPerKwh: form.electricityCostPerKwh,
  printerPowerW: form.printerPowerW,
  powerHotendW: form.powerHotendW,
  powerBedW: form.powerBedW,
  powerSteppersW: form.powerSteppersW,
  powerElectronicsW: form.powerElectronicsW,
  modelingRatePerHour: form.modelingRatePerHour,
  postprocessingRatePerHour: form.postprocessingRatePerHour,
  printingRatePerHour: form.printingRatePerHour,
  amortizationRatePerHour: form.amortizationRatePerHour,
  maintenanceCostPerHour: form.maintenanceCostPerHour,
  printerPurchasePrice: form.printerPurchasePrice,
  printerUsefulHours: form.printerUsefulHours,
  overheadPercent: form.overheadPercent,
  markupPercent: form.markupPercent,
  taxRatePercent: form.taxRatePercent,
  fixedCosts: form.fixedCosts,
  bedPrepCostPerPrint: form.bedPrepCostPerPrint,
  minOrderPrice: form.minOrderPrice,
  roundToNearest: form.roundToNearest,
  roundingMode: form.roundingMode,
});

export const profileToStaticSettings = (
  profile: CalculatorProfileResponse,
): CalculatorStaticSettings => ({
  electricityCostPerKwh: profile.electricity_cost_per_kwh,
  printerPowerW: profile.printer_power_w,
  powerHotendW: profile.power_hotend_w,
  powerBedW: profile.power_bed_w,
  powerSteppersW: profile.power_steppers_w,
  powerElectronicsW: profile.power_electronics_w,
  modelingRatePerHour: profile.modeling_rate_per_hour,
  postprocessingRatePerHour: profile.postprocessing_rate_per_hour,
  printingRatePerHour: profile.printing_rate_per_hour,
  amortizationRatePerHour: profile.amortization_rate_per_hour,
  maintenanceCostPerHour: profile.maintenance_cost_per_hour,
  printerPurchasePrice: profile.printer_purchase_price,
  printerUsefulHours: profile.printer_useful_hours,
  overheadPercent: profile.overhead_percent,
  markupPercent: profile.markup_percent,
  taxRatePercent: profile.tax_rate_percent,
  fixedCosts: profile.fixed_costs,
  bedPrepCostPerPrint: profile.bed_prep_cost_per_print,
  minOrderPrice: profile.min_order_price,
  roundToNearest: profile.round_to_nearest,
  roundingMode: profile.rounding_mode as RoundingMode,
});

export const reconcileCalculatorProfileForm = (
  current: CalculatorFormState,
  profile: CalculatorProfileResponse,
): CalculatorFormState => ({
  ...current,
  ...profileToStaticSettings(profile),
});

export const loadStoredCalculatorDefaults = (): CalculatorStaticSettings => {
  const fallback = extractStaticSettings(DEFAULT_FORM_STATE);

  if (typeof window === 'undefined') {
    return fallback;
  }

  try {
    const raw = safeStorage.get(CALCULATOR_DEFAULTS_STORAGE_KEY);
    if (!raw) {
      return fallback;
    }

    const parsed = JSON.parse(raw) as Partial<Record<CalculatorStaticSettingKey, unknown>>;
    const numberOrFallback = (value: unknown, defaultValue: number): number =>
      typeof value === 'number' && Number.isFinite(value) ? value : defaultValue;

    return {
      electricityCostPerKwh: numberOrFallback(parsed.electricityCostPerKwh, fallback.electricityCostPerKwh),
      printerPowerW: numberOrFallback(parsed.printerPowerW, fallback.printerPowerW),
      powerHotendW: numberOrFallback(parsed.powerHotendW, fallback.powerHotendW),
      powerBedW: numberOrFallback(parsed.powerBedW, fallback.powerBedW),
      powerSteppersW: numberOrFallback(parsed.powerSteppersW, fallback.powerSteppersW),
      powerElectronicsW: numberOrFallback(parsed.powerElectronicsW, fallback.powerElectronicsW),
      modelingRatePerHour: numberOrFallback(parsed.modelingRatePerHour, fallback.modelingRatePerHour),
      postprocessingRatePerHour: numberOrFallback(parsed.postprocessingRatePerHour, fallback.postprocessingRatePerHour),
      printingRatePerHour: numberOrFallback(parsed.printingRatePerHour, fallback.printingRatePerHour),
      amortizationRatePerHour: numberOrFallback(parsed.amortizationRatePerHour, fallback.amortizationRatePerHour),
      maintenanceCostPerHour: numberOrFallback(parsed.maintenanceCostPerHour, fallback.maintenanceCostPerHour),
      printerPurchasePrice: numberOrFallback(parsed.printerPurchasePrice, fallback.printerPurchasePrice),
      printerUsefulHours: numberOrFallback(parsed.printerUsefulHours, fallback.printerUsefulHours),
      overheadPercent: numberOrFallback(parsed.overheadPercent, fallback.overheadPercent),
      markupPercent: numberOrFallback(parsed.markupPercent, fallback.markupPercent),
      taxRatePercent: numberOrFallback(parsed.taxRatePercent, fallback.taxRatePercent),
      fixedCosts: numberOrFallback(parsed.fixedCosts, fallback.fixedCosts),
      bedPrepCostPerPrint: numberOrFallback(parsed.bedPrepCostPerPrint, fallback.bedPrepCostPerPrint),
      minOrderPrice: numberOrFallback(parsed.minOrderPrice, fallback.minOrderPrice),
      roundToNearest: numberOrFallback(parsed.roundToNearest, fallback.roundToNearest),
      roundingMode:
        parsed.roundingMode === 'up' || parsed.roundingMode === 'nearest' || parsed.roundingMode === 'down'
          ? parsed.roundingMode
          : fallback.roundingMode,
    };
  } catch {
    return fallback;
  }
};

export const saveStoredCalculatorDefaults = (data: CalculatorStaticSettings): void => {
  if (typeof window === 'undefined') {
    return;
  }

  safeStorage.set(CALCULATOR_DEFAULTS_STORAGE_KEY, JSON.stringify(data));
};
