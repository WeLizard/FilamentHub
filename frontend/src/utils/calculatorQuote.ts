import type { TFunction } from 'i18next';
import type { CalculatorEstimateResponse, CalculatorGcodeParseResponse } from '../types/api';
import { canSplitCalculatorObjectGroups, createDefaultJobConfig, formatHoursShort, toHours, type CalculatorJobConfig } from './calculatorBatch';
import { buildFilamentLabel, type CalculatorMaterialLineState, type MaterialSelectionSnapshot } from './calculatorEstimate';
import type { ParsedJobState } from './calculatorGcode';
import type { CalculatorFormState } from './calculatorSettings';

const GCODE_FILE_SUFFIXES = ['.gcode.3mf', '.gcode.gz', '.gcode', '.txt'];

export const quoteTitleFromFileName = (fileName: string, fallback: string): string => {
  const leafName = fileName.split(/[\\/]/).pop()?.trim() ?? '';
  const lowerName = leafName.toLocaleLowerCase();
  const matchedSuffix = GCODE_FILE_SUFFIXES.find((suffix) => lowerName.endsWith(suffix));
  const withoutSuffix = matchedSuffix
    ? leafName.slice(0, Math.max(0, leafName.length - matchedSuffix.length))
    : leafName;
  return withoutSuffix.trim() || fallback;
};

export const allocateRoundedTotal = (total: number, rawWeights: number[]): number[] => {
  if (rawWeights.length === 0) return [];

  const safeTotal = Number.isFinite(total) ? Math.max(0, total) : 0;
  const weights = rawWeights.map((weight) => (
    Number.isFinite(weight) && weight > 0 ? weight : 0
  ));
  const weightTotal = weights.reduce((sum, weight) => sum + weight, 0);
  const normalizedWeights = weightTotal > 0
    ? weights
    : weights.map(() => 1);
  const normalizedTotal = normalizedWeights.reduce((sum, weight) => sum + weight, 0);

  let allocated = 0;
  return normalizedWeights.map((weight, index) => {
    if (index === normalizedWeights.length - 1) {
      return Number((safeTotal - allocated).toFixed(2));
    }
    const value = Number(((safeTotal * weight) / normalizedTotal).toFixed(2));
    allocated += value;
    return value;
  });
};

/** Make the quantity × cent-priced unit values reproduce the saved line amount. */
export const normalizeQuoteLineUnitPrice = <T extends {
  quantity: number;
  unitPrice: number;
  totalPrice: number;
}>(line: T): T[] | null => {
  if (!Number.isFinite(line.quantity) || line.quantity <= 0 || !Number.isFinite(line.totalPrice) || line.totalPrice < 0) return null;
  const totalCents = Math.round(line.totalPrice * 100 + Number.EPSILON);
  if (Number.isInteger(line.quantity)) {
    const lowUnitCents = Math.floor(totalCents / line.quantity);
    const highCount = totalCents - lowUnitCents * line.quantity;
    const lowCount = line.quantity - highCount;
    const normalized: T[] = [];
    if (lowCount > 0) normalized.push({
      ...line,
      quantity: lowCount,
      unitPrice: lowUnitCents / 100,
      totalPrice: lowCount * lowUnitCents / 100,
    });
    if (highCount > 0) normalized.push({
      ...line,
      quantity: highCount,
      unitPrice: (lowUnitCents + 1) / 100,
      totalPrice: highCount * (lowUnitCents + 1) / 100,
    });
    return normalized;
  }

  const unitCents = Math.round(line.unitPrice * 100 + Number.EPSILON);
  const apiLineCents = Math.round(line.quantity * unitCents);
  return apiLineCents === totalCents
    ? [{ ...line, unitPrice: unitCents / 100, totalPrice: totalCents / 100 }]
    : null;
};

export interface QuoteLineItem {
  title: string;
  details: string[];
  quantity: number;
  unitPrice: number;
  totalPrice: number;
  sourceData?: Record<string, unknown> | null;
}

const normalizeQuoteLineItems = (items: QuoteLineItem[]): QuoteLineItem[] => items.flatMap((item) => {
  const normalized = normalizeQuoteLineUnitPrice(item);
  if (!normalized) throw new Error('quoteQuantityPriceUnrepresentable');
  return normalized;
});

export const buildQuoteLineItems = (
  t: TFunction,
  form: CalculatorFormState,
  result: CalculatorEstimateResponse,
  parsedGcode: CalculatorGcodeParseResponse | null,
  selectedFilament: MaterialSelectionSnapshot | null,
  parsedJobs: ParsedJobState[] = [],
  materialLines: CalculatorMaterialLineState[] = [],
  jobConfigs: CalculatorJobConfig[] = [],
): QuoteLineItem[] => {
  const quantity = Math.max(1, result.quantity);
  const fallbackTitle = t('profilePage.calculator.quoteDefaultItemTitle');
  const jobs = parsedJobs.length > 0
    ? parsedJobs
    : parsedGcode
      ? [{ key: 'single-job', parsed: parsedGcode }]
      : [];

  if (jobs.length === 0) {
    const details = [
      selectedFilament ? buildFilamentLabel(selectedFilament) : null,
      form.weightG > 0
        ? `${t('profilePage.calculator.quoteWeight')}: ${form.weightG.toFixed(2)} ${t('profilePage.calculator.grams')}`
        : null,
      toHours(form.timeHours, form.timeMinutes, form.timeSec) > 0
        ? `${t('profilePage.calculator.quotePrintTime')}: ${formatHoursShort(
            toHours(form.timeHours, form.timeMinutes, form.timeSec),
            t('profilePage.calc.h'),
            t('profilePage.calc.min'),
          )}`
        : null,
    ].filter(Boolean) as string[];
    const totalPrice = result.cost_final || result.cost_total;
    return normalizeQuoteLineItems([{
      title: quoteTitleFromFileName(parsedGcode?.file_name ?? '', fallbackTitle),
      details,
      quantity,
      unitPrice: totalPrice / quantity,
      totalPrice,
    }]);
  }

  const configsByJob = new Map(jobConfigs.map((config) => [config.jobKey, config]));
  const getConfig = (job: ParsedJobState): CalculatorJobConfig => configsByJob.get(job.key) ?? {
    ...createDefaultJobConfig(job),
    repeats: quantity,
  };
  const totalPrintSeconds = jobs.reduce((sum, job) => {
    const config = getConfig(job);
    return sum + config.printTimeSeconds * config.repeats;
  }, 0);
  const totalWeightG = jobs.reduce((sum, job) => {
    const config = getConfig(job);
    return sum + (job.parsed.total_filament_weight_g ?? 0) * config.repeats;
  }, 0);
  const timeDrivenCost =
    result.cost_electricity
    + result.cost_printing
    + result.cost_amortization
    + (result.cost_monitoring ?? 0);
  const weightDrivenCost = (result.cost_waste ?? 0) + (result.cost_nozzle_wear ?? 0);
  const materialCostsByJob = new Map<string, number>();
  for (const lineCost of result.material_line_costs ?? []) {
    if (!lineCost.job_key) continue;
    materialCostsByJob.set(
      lineCost.job_key,
      (materialCostsByJob.get(lineCost.job_key) ?? 0) + lineCost.cost,
    );
  }

  const drafts = jobs.flatMap((job, index) => {
    const parsed = job.parsed;
    const config = getConfig(job);
    const groups = parsed.object_groups ?? [];
    const homogeneousObjectGroup = groups.length === 1 ? groups[0] : null;
    const canSplitMixedGroups = canSplitCalculatorObjectGroups(groups);
    const splitByGroups = Boolean(
      homogeneousObjectGroup
      || (config.quoteMode === 'groups' && canSplitMixedGroups),
    );
    const materialNames = Array.from(new Set(
      parsed.materials
        .filter((material) => (material.weight_g ?? 0) > 0 || parsed.materials.length === 1)
        .map((material) => {
          const materialName = material.type || material.name || material.settings_id;
          if (!materialName) return null;
          const vendor = material.vendor && material.vendor.toLocaleLowerCase() !== 'generic'
            ? material.vendor
            : null;
          return [vendor, materialName].filter(Boolean).join(' ');
        })
        .filter((value): value is string => Boolean(value)),
    ));
    if (materialNames.length === 0) {
      materialNames.push(...Array.from(new Set(
        materialLines
          .filter((line) => line.job_key === job.key && Boolean(line.label))
          .map((line) => line.label!),
      )));
    }

    const jobWeightG = (parsed.total_filament_weight_g ?? 0) * config.repeats;
    const jobPrintSeconds = config.printTimeSeconds * config.repeats;
    const commonDetails = [
      materialNames.length > 0 ? materialNames.join(' / ') : null,
      jobWeightG > 0
        ? `${t('profilePage.calculator.quoteWeight')}: ${jobWeightG.toFixed(2)} ${t('profilePage.calculator.grams')}`
        : null,
      jobPrintSeconds > 0
        ? `${t('profilePage.calculator.quotePrintTime')}: ${formatHoursShort(
            jobPrintSeconds / 3600,
            t('profilePage.calc.h'),
            t('profilePage.calc.min'),
          )}`
        : null,
    ].filter(Boolean) as string[];
    const materialCost = materialCostsByJob.get(job.key)
      ?? (jobs.length === 1 ? result.cost_material : 0);
    const score = materialCost
      + (totalPrintSeconds > 0 ? timeDrivenCost * (jobPrintSeconds / totalPrintSeconds) : 0)
      + (totalWeightG > 0 ? weightDrivenCost * (jobWeightG / totalWeightG) : 0);
    const plateSuffix = parsed.plate_index != null
      ? ` · ${t('profilePage.calculator.parsedPlateOption', { index: parsed.plate_index })}`
      : '';
    const defaultTitle = homogeneousObjectGroup && homogeneousObjectGroup.count > 1
      ? homogeneousObjectGroup.name
      : `${quoteTitleFromFileName(parsed.file_name, `${fallbackTitle} ${index + 1}`)}${plateSuffix}`;

    if (!splitByGroups) {
      return [{
        title: defaultTitle,
        details: commonDetails,
        quantity: config.repeats,
        score,
      }];
    }

    const rawShares = groups.map((group) => (
      groups.length === 1 ? 1 : Math.max(0, group.extrusion_share ?? 0)
    ));
    const shareTotal = rawShares.reduce((sum, share) => sum + share, 0) || 1;
    return groups.map((group, groupIndex) => {
      const share = rawShares[groupIndex] / shareTotal;
      const groupWeightG = jobWeightG * share;
      const groupMaterialNames = Object.keys(group.material_weights_g ?? {})
        .map(Number)
        .map((toolIndex) => {
          const parsedMaterial = parsed.materials.find((material) => material.tool_index === toolIndex);
          if (!parsedMaterial) return null;
          const materialName = parsedMaterial.type || parsedMaterial.name || parsedMaterial.settings_id;
          if (!materialName) return null;
          const vendor = parsedMaterial.vendor && parsedMaterial.vendor.toLocaleLowerCase() !== 'generic'
            ? parsedMaterial.vendor
            : null;
          return [vendor, materialName].filter(Boolean).join(' ');
        })
        .filter((value): value is string => Boolean(value));
      const details = groups.length === 1
        ? commonDetails
        : [
            groupMaterialNames.length > 0
              ? Array.from(new Set(groupMaterialNames)).join(' / ')
              : materialNames.length > 0
                ? materialNames.join(' / ')
                : null,
            groupWeightG > 0
              ? `${t('profilePage.calculator.quoteWeight')}: ${groupWeightG.toFixed(2)} ${t('profilePage.calculator.grams')}`
              : null,
          ].filter(Boolean) as string[];
      return {
        title: group.name || defaultTitle,
        details,
        quantity: Math.max(1, group.count) * config.repeats,
        score: score * share,
      };
    });
  });

  const allocatedTotals = allocateRoundedTotal(
    result.cost_final || result.cost_total,
    drafts.map((draft) => draft.score),
  );

  return normalizeQuoteLineItems(drafts.map((draft, index) => ({
    title: draft.title,
    details: draft.details,
    quantity: draft.quantity,
    unitPrice: allocatedTotals[index] / draft.quantity,
    totalPrice: allocatedTotals[index],
  })));
};

export const buildQuoteIncludedItems = (t: TFunction, result: CalculatorEstimateResponse): string[] => {
  const included: string[] = [];

  if (result.cost_material > 0) {
    included.push(t('profilePage.calculator.quoteIncluded.materials'));
  }
  if (result.cost_electricity > 0 || result.cost_amortization > 0) {
    included.push(t('profilePage.calculator.quoteIncluded.equipment'));
  }
  if (result.cost_printing > 0) {
    included.push(t('profilePage.calculator.quoteIncluded.printing'));
  }
  if (result.cost_modeling > 0 || (result.cost_scanning ?? 0) > 0) {
    included.push(t('profilePage.calculator.quoteIncluded.modeling'));
  }
  if (result.cost_postprocessing > 0) {
    included.push(t('profilePage.calculator.quoteIncluded.postprocessing'));
  }

  return included.length > 0 ? included : [t('profilePage.calculator.quoteIncluded.none')];
};
