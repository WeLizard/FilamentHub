import type { PrinterEconomics, UserSpool } from '../api/client';
import type { CalculatorEstimateRequest, CalculatorGcodeParseResponse, CalculatorMaterialLineRequest, CalculatorPreflightRequest, CalculatorPrintJobRequest, Filament } from '../types/api';
import { calculatorOutputQuantityPerRun, canSplitCalculatorObjectGroups, createDefaultJobConfig, type CalculatorJobConfig } from './calculatorBatch';
import type { ParsedJobState } from './calculatorGcode';
import { pickPrimaryParsedMaterial, type MaterialMatchConfidence } from './calculatorMaterialMatcher';
import type { CalculatorFormState } from './calculatorSettings';
import { normalizeCurrency } from './currency';
import { isEconomicsFieldMissing } from './economicsReadiness';

export interface MaterialSelectionSnapshot {
  id: number | null;
  name: string;
  brand_name: string | null;
  material_type: string | null;
  color_name: string | null;
}

export interface AutoMaterialMatchNotice {
  confidence: MaterialMatchConfidence;
  method: 'stable_id' | 'managed_preset' | 'attributes';
  source: 'catalog' | 'spool';
  requiresSpoolChoice?: boolean;
}

export interface CalculatorMaterialLineState extends CalculatorMaterialLineRequest {
  selectionValue: string;
  fileName: string;
  plateIndex: number | null;
  confidence: MaterialMatchConfidence | null;
  evidenceSource: 'gcode' | 'manual';
  lengthMm: number | null;
  volumeCm3: number | null;
  mappingSource: 'explicit' | 'automatic' | 'unresolved';
  requiresSpoolChoice: boolean;
  priceResolved: boolean;
}

export const buildFilamentLabel = (filament: Pick<MaterialSelectionSnapshot, 'brand_name' | 'name' | 'material_type'>): string =>
  [filament.brand_name, filament.name, filament.material_type].filter(Boolean).join(' · ');

export const deriveCatalogFilamentDefaults = (
  filament: Filament,
): { spoolPrice: number | null; spoolWeightKg: number | null } => {
  const spoolWeightKg = filament.spool_weight ? Number((filament.spool_weight / 1000).toFixed(3)) : null;
  const spoolPrice =
    filament.price_per_kg != null
      ? Number((((filament.spool_weight ?? 1000) * filament.price_per_kg) / 1000).toFixed(2))
      : null;

  return { spoolPrice, spoolWeightKg };
};

export const deriveUserSpoolDefaults = (
  spool: UserSpool,
): { spoolPrice: number | null; spoolWeightKg: number | null } => {
  const spoolWeightKg =
    spool.initial_weight_g > 0 ? Number((spool.initial_weight_g / 1000).toFixed(3)) : null;
  const spoolPrice =
    spool.price != null
      ? Number(spool.price.toFixed(2))
      : spool.filament?.price_per_kg != null
        ? Number(((spool.initial_weight_g * spool.filament.price_per_kg) / 1000).toFixed(2))
        : null;

  return { spoolPrice, spoolWeightKg };
};

export const resolveUserSpoolPriceCurrency = (spool: UserSpool): string | null => {
  if (spool.price != null) {
    // Prices created before per-spool currency was persisted were entered under
    // the old fixed RUB label. Keep that meaning instead of relabelling them.
    return normalizeCurrency(spool.currency || spool.extra?.currency || 'RUB');
  }
  return spool.filament?.currency ? normalizeCurrency(spool.filament.currency) : null;
};

export const buildSpoolLabel = (spool: UserSpool): string => {
  if (!spool.filament) {
    return `#${spool.id}`;
  }

  return `${buildFilamentLabel(spool.filament)} · ${Math.round(spool.remaining_weight_g)} g`;
};

export const resolveMaterialRoleWeights = (
  line: CalculatorMaterialLineRequest,
): NonNullable<CalculatorMaterialLineRequest['role_weights_g']> => {
  const roleWeights = { ...(line.role_weights_g ?? {}) };
  if (line.support_weight_g != null && roleWeights.support == null) {
    roleWeights.support = line.support_weight_g;
  }
  return roleWeights;
};

export const isMachineRateMissing = (
  economics: PrinterEconomics | null,
  accountMachineHourRate: number,
): boolean => {
  if (!economics) {
    return accountMachineHourRate <= 0;
  }
  const readinessMissing = isEconomicsFieldMissing(economics.readiness, 'machine_hour_rate');
  if (readinessMissing != null) {
    return readinessMissing;
  }
  const rateSource = economics.sources?.rate;
  return rateSource ? rateSource === 'none' : economics.effective_machine_hour_rate <= 0;
};

export const isJobMachineRateMissing = (
  config: CalculatorJobConfig,
  orderEconomics: PrinterEconomics | null,
  accountMachineHourRate: number,
  jobEconomics: Map<number, PrinterEconomics>,
): boolean => {
  const economics = config.physicalPrinterId === ''
    ? orderEconomics
    : jobEconomics.get(config.physicalPrinterId) ?? null;
  return isMachineRateMissing(economics, accountMachineHourRate);
};

export const buildEstimateRequest = (
  form: CalculatorFormState,
  materialLines: CalculatorMaterialLineState[] = [],
  parsedJobs: ParsedJobState[] = [],
  jobConfigs: CalculatorJobConfig[] = [],
  printerEconomics: PrinterEconomics | null = null,
  calculationCurrency: string | null = null,
  jobPrinterEconomics: Map<number, PrinterEconomics> = new Map(),
): CalculatorEstimateRequest => {
  const requestData: CalculatorEstimateRequest = {
    currency: calculationCurrency ?? undefined,
    pricing_method: 'combined',
    quantity: form.quantity,
    round_to_nearest: form.roundToNearest || undefined,
    rounding_mode: form.roundingMode,
  };

  if (materialLines.length > 0) {
    requestData.material_lines = materialLines.map((line) => {
      const roleWeights = resolveMaterialRoleWeights(line);
      const hasRoleWeights = Object.keys(roleWeights).length > 0;
      return {
        line_id: line.line_id,
        job_key: line.job_key,
        tool_index: line.tool_index,
        label: line.label,
        weight_g: line.weight_g,
        spool_price: line.spool_price,
        spool_weight_kg: line.spool_weight_kg,
        delivery_cost: line.delivery_cost,
        price_source: line.price_source,
        spool_id: line.spool_id,
        filament_id: line.filament_id,
        density_g_cm3: line.density_g_cm3 != null && line.density_g_cm3 > 0
          ? line.density_g_cm3
          : null,
        abrasiveness: line.abrasiveness != null && line.abrasiveness >= 0.5
          ? line.abrasiveness
          : undefined,
        role_weights_g: hasRoleWeights ? roleWeights : undefined,
        role_weight_source: hasRoleWeights
          ? line.role_weight_source ?? line.support_weight_source
          : undefined,
      };
    });
  } else {
    if (form.weightG > 0) {
      requestData.weight_g = form.weightG;
    }
    requestData.supports_weight_g = form.supportsWeightG || undefined;
    requestData.supports_loss_coefficient = form.supportsLossCoefficient || undefined;
    requestData.spool_price = form.spoolPrice;
    requestData.spool_weight_kg = form.spoolWeightKg;
    requestData.delivery_cost = form.deliveryCost || undefined;
  }
  if (parsedJobs.length > 0) {
    const configsByJob = new Map(jobConfigs.map((config) => [config.jobKey, config]));
    requestData.print_jobs = parsedJobs.map<CalculatorPrintJobRequest>((job) => {
      const config = configsByJob.get(job.key) ?? createDefaultJobConfig(job);
      const groups = job.parsed.object_groups ?? [];
      const quoteMode = config.quoteMode === 'groups'
        && groups.length > 1
        && !canSplitCalculatorObjectGroups(groups)
        ? 'set'
        : config.quoteMode;
      const jobEconomics = config.physicalPrinterId === ''
        ? null
        : jobPrinterEconomics.get(config.physicalPrinterId) ?? null;
      const jobEconomicsUsable = Boolean(
        jobEconomics
        && (
          !jobEconomics.calculator_currency
          || !calculationCurrency
          || normalizeCurrency(jobEconomics.calculator_currency) === normalizeCurrency(calculationCurrency)
        ),
      );
      return {
        job_key: job.key,
        repeats: Math.max(1, Math.floor(config.repeats)),
        output_quantity_per_run: calculatorOutputQuantityPerRun(groups, quoteMode),
        print_time_seconds: Math.max(0, config.printTimeSeconds),
        quote_mode: quoteMode,
        ...(config.physicalPrinterId !== ''
          ? { physical_printer_id: config.physicalPrinterId }
          : {}),
        // The plate's own temperatures decide how hard this machine's heaters worked.
        bed_temperature_c: job.parsed.bed_temperature_other_layers_c ?? null,
        nozzle_temperature_c: job.parsed.nozzle_temperature_other_layers_c ?? null,
        ...(jobEconomicsUsable && jobEconomics
          ? {
              printing_rate_per_hour: jobEconomics.calculator_printing_rate_per_hour,
              amortization_rate_per_hour: jobEconomics.calculator_amortization_rate_per_hour,
              power_hotend_w: jobEconomics.power_hotend_w,
              power_bed_w: jobEconomics.power_bed_w,
              power_steppers_w: jobEconomics.power_steppers_w,
              power_electronics_w: jobEconomics.power_electronics_w,
              ...(jobEconomics.calculator_printer_power_w
                ? { printer_power_w: jobEconomics.calculator_printer_power_w }
                : {}),
            }
          : {}),
      };
    });
    requestData.quantity = requestData.print_jobs.reduce(
      (sum, job) => sum + job.output_quantity_per_run * job.repeats,
      0,
    );
  }
  requestData.time_hours = form.timeHours;
  requestData.time_minutes = form.timeMinutes;
  requestData.time_sec = form.timeSec || undefined;

  requestData.electricity_cost_per_kwh = form.electricityCostPerKwh;
  if (form.printerPowerW > 0) {
    requestData.printer_power_w = form.printerPowerW;
    // Parts of the order-wide machine, used when a plate names no printer of its own.
    requestData.power_hotend_w = form.powerHotendW || null;
    requestData.power_bed_w = form.powerBedW || null;
    requestData.power_steppers_w = form.powerSteppersW || null;
    requestData.power_electronics_w = form.powerElectronicsW || null;
  }

  if (form.scanningPrice > 0) {
    requestData.scanning_price = form.scanningPrice;
  }

  if (form.modelingRatePerHour) {
    requestData.modeling_hours = form.modelingHours;
    requestData.modeling_minutes = form.modelingMinutes;
    requestData.modeling_rate_per_hour = form.modelingRatePerHour;
  }

  if (form.postprocessingRatePerHour) {
    requestData.postprocessing_hours = form.postprocessingHours;
    requestData.postprocessing_minutes = form.postprocessingMinutes;
    requestData.postprocessing_rate_per_hour = form.postprocessingRatePerHour;
  }

  // The rate a person sets is the whole hour their customer pays for — the same meaning
  // it has for a chosen machine. Wear and power are billed as lines of their own, so only
  // what is left above them rides on the printing rate.
  if (form.printingRatePerHour) {
    const machineCostPerHour =
      (form.amortizationRatePerHour || 0)
      + ((form.printerPowerW || 0) / 1000) * (form.electricityCostPerKwh || 0);
    requestData.printing_rate_per_hour = Math.max(
      0,
      Math.round((form.printingRatePerHour - machineCostPerHour) * 100) / 100,
    );
  }

  if (form.amortizationRatePerHour) {
    requestData.amortization_rate_per_hour = form.amortizationRatePerHour;
  }

  requestData.overhead_percent = form.overheadPercent || undefined;
  requestData.markup_percent = form.markupPercent || undefined;
  requestData.tax_rate_percent = form.taxRatePercent || undefined;
  requestData.urgency_coefficient = form.urgencyCoefficient !== 1.0 ? form.urgencyCoefficient : undefined;
  requestData.complexity_coefficient = form.complexityCoefficient !== 1.0 ? form.complexityCoefficient : undefined;
  requestData.volume_discount_coefficient =
    form.volumeDiscountCoefficient !== 1.0 ? form.volumeDiscountCoefficient : undefined;
  requestData.fixed_costs = form.fixedCosts || undefined;
  requestData.bed_prep_cost_per_print = form.bedPrepCostPerPrint || undefined;
  requestData.min_order_price = form.minOrderPrice || undefined;

  const printerCurrencyMatches =
    !printerEconomics?.calculator_currency
    || !calculationCurrency
    || normalizeCurrency(printerEconomics.calculator_currency) === normalizeCurrency(calculationCurrency);
  if (printerEconomics && printerCurrencyMatches) {
    requestData.printer_power_w = printerEconomics.calculator_printer_power_w || undefined;
    requestData.printing_rate_per_hour = printerEconomics.calculator_printing_rate_per_hour;
    requestData.amortization_rate_per_hour = printerEconomics.calculator_amortization_rate_per_hour;
  }

  return requestData;
};

export const buildPreflightRequest = (
  estimateRequest: CalculatorEstimateRequest,
  materialLines: CalculatorMaterialLineState[],
  selectedSpool: UserSpool | null,
  selectedCatalogFilament: Filament | null,
  spoolIdsByLine: Record<string, number[]>,
  safetyBufferPercent: number,
  parsedGcode: CalculatorGcodeParseResponse | null = null,
  manualAutoMatch: AutoMaterialMatchNotice | null = null,
  parsedJobs: ParsedJobState[] = [],
  physicalPrinterId: number | '' = '',
): CalculatorPreflightRequest | null => {
  const primaryParsedMaterial = pickPrimaryParsedMaterial(parsedGcode);
  const lines = materialLines.length > 0
    ? materialLines.map((line) => {
        const selectedIds = spoolIdsByLine[line.line_id]
          ?? (line.spool_id ? [line.spool_id] : []);
        const explicitPreflightSelection = Object.prototype.hasOwnProperty.call(
          spoolIdsByLine,
          line.line_id,
        );
        return {
          line_id: line.line_id,
          job_key: line.job_key,
          tool_index: line.tool_index,
          label: line.label,
          weight_g: line.weight_g,
          length_mm: line.lengthMm,
          volume_cm3: line.volumeCm3,
          filament_id: line.filament_id,
          spool_ids: selectedIds,
          evidence_source: line.evidenceSource,
          mapping_source: explicitPreflightSelection
            ? selectedIds.length > 0 ? 'explicit' as const : 'unresolved' as const
            : line.mappingSource,
          mapping_confidence: explicitPreflightSelection ? null : line.confidence,
        };
      })
    : estimateRequest.weight_g && estimateRequest.weight_g > 0
      ? [{
          line_id: 'manual',
          job_key: null,
          tool_index: null,
          label: null,
          weight_g: estimateRequest.weight_g
            + (estimateRequest.supports_weight_g ?? 0)
              * (estimateRequest.supports_loss_coefficient ?? 1.2),
          length_mm: primaryParsedMaterial?.length_mm ?? null,
          volume_cm3: primaryParsedMaterial?.volume_cm3 ?? null,
          filament_id: selectedSpool?.filament_id ?? selectedCatalogFilament?.id ?? null,
          spool_ids: spoolIdsByLine.manual
            ?? (selectedSpool ? [selectedSpool.id] : []),
          evidence_source: parsedGcode ? 'gcode' as const : 'manual' as const,
          mapping_source: Object.prototype.hasOwnProperty.call(spoolIdsByLine, 'manual')
            ? (spoolIdsByLine.manual?.length ?? 0) > 0 ? 'explicit' as const : 'unresolved' as const
            : manualAutoMatch
              ? 'automatic' as const
              : selectedSpool || selectedCatalogFilament
                ? 'explicit' as const
                : 'unresolved' as const,
          mapping_confidence: manualAutoMatch?.confidence ?? null,
        }]
      : [];

  if (lines.length === 0) return null;
  const machineJobs = parsedJobs.length > 0
    ? parsedJobs
    : parsedGcode
      ? [{ key: null, parsed: parsedGcode, printerProfileId: null }]
      : [];
  return {
    lines,
    print_jobs: estimateRequest.print_jobs ?? [],
    physical_printer_id: physicalPrinterId === '' ? null : physicalPrinterId,
    machine_evidence: machineJobs.map((job) => {
      const temperatures = [
        job.parsed.nozzle_temperature_first_layer_c,
        job.parsed.nozzle_temperature_other_layers_c,
      ].filter((value): value is number => value != null && value > 0);
      return {
        job_key: job.key,
        printer_profile_id: job.printerProfileId ?? null,
        printer_settings_id: job.parsed.printer_settings_id ?? null,
        nozzle_diameter_mm: job.parsed.nozzle_diameter_mm ?? null,
        max_nozzle_temperature_c: temperatures.length > 0 ? Math.max(...temperatures) : null,
        source: job.printerProfileId != null ? 'orca_plugin' as const : 'gcode' as const,
      };
    }),
    quantity: estimateRequest.quantity ?? 1,
    safety_buffer_percent: safetyBufferPercent,
  };
};
