import type { ParsedJobState } from './calculatorGcode';

export interface CalculatorBatchSource {
  printTimeSeconds?: number | null;
  weightG?: number | null;
  objectCount?: number | null;
}

export interface CalculatorBatchSummary {
  jobCount: number;
  repeatCount: number;
  printRunCount: number;
  objectCountPerSet: number;
  outputObjectCount: number;
  printTimeSecondsPerSet: number;
  partyPrintTimeSeconds: number;
  weightGPerSet: number;
  partyWeightG: number;
}

export type CalculatorQuoteMode = 'set' | 'groups';

export interface CalculatorObjectGroupLike {
  count: number;
  extrusion_share?: number | null;
}

export interface CalculatorConfiguredJobSource extends CalculatorBatchSource {
  repeats: number;
  outputQuantityPerRun: number;
}

export interface CalculatorConfiguredBatchSummary {
  jobCount: number;
  printRunCount: number;
  physicalObjectCount: number;
  quoteQuantity: number;
  partyPrintTimeSeconds: number;
  partyWeightG: number;
}

const nonNegativeNumber = (value: number | null | undefined): number =>
  Number.isFinite(value) && (value ?? 0) > 0 ? Number(value) : 0;

export const buildCalculatorBatchSummary = (
  sources: CalculatorBatchSource[],
  repeats: number,
): CalculatorBatchSummary => {
  const repeatCount = Math.max(1, Math.floor(Number.isFinite(repeats) ? repeats : 1));
  const objectCountPerSet = sources.reduce(
    (sum, source) => sum + Math.max(1, Math.floor(nonNegativeNumber(source.objectCount))),
    0,
  );
  const printTimeSecondsPerSet = sources.reduce(
    (sum, source) => sum + nonNegativeNumber(source.printTimeSeconds),
    0,
  );
  const weightGPerSet = sources.reduce(
    (sum, source) => sum + nonNegativeNumber(source.weightG),
    0,
  );

  return {
    jobCount: sources.length,
    repeatCount,
    printRunCount: sources.length * repeatCount,
    objectCountPerSet,
    outputObjectCount: objectCountPerSet * repeatCount,
    printTimeSecondsPerSet,
    partyPrintTimeSeconds: printTimeSecondsPerSet * repeatCount,
    weightGPerSet,
    partyWeightG: weightGPerSet * repeatCount,
  };
};

export const canSplitCalculatorObjectGroups = (
  groups: CalculatorObjectGroupLike[],
): boolean => groups.length > 1 && groups.every(
  (group) => group.count > 0 && (group.extrusion_share ?? 0) > 0,
);

export const calculatorOutputQuantityPerRun = (
  groups: CalculatorObjectGroupLike[],
  quoteMode: CalculatorQuoteMode,
): number => {
  if (quoteMode !== 'groups' || groups.length === 0) return 1;
  return Math.max(1, groups.reduce((sum, group) => sum + Math.max(0, Math.floor(group.count)), 0));
};

export const buildConfiguredCalculatorBatchSummary = (
  sources: CalculatorConfiguredJobSource[],
): CalculatorConfiguredBatchSummary => sources.reduce<CalculatorConfiguredBatchSummary>(
  (summary, source) => {
    const repeats = Math.max(1, Math.floor(nonNegativeNumber(source.repeats)));
    const physicalObjectsPerRun = Math.max(1, Math.floor(nonNegativeNumber(source.objectCount)));
    const outputQuantityPerRun = Math.max(1, Math.floor(nonNegativeNumber(source.outputQuantityPerRun)));
    return {
      jobCount: summary.jobCount + 1,
      printRunCount: summary.printRunCount + repeats,
      physicalObjectCount: summary.physicalObjectCount + physicalObjectsPerRun * repeats,
      quoteQuantity: summary.quoteQuantity + outputQuantityPerRun * repeats,
      partyPrintTimeSeconds:
        summary.partyPrintTimeSeconds + nonNegativeNumber(source.printTimeSeconds) * repeats,
      partyWeightG: summary.partyWeightG + nonNegativeNumber(source.weightG) * repeats,
    };
  },
  {
    jobCount: 0,
    printRunCount: 0,
    physicalObjectCount: 0,
    quoteQuantity: 0,
    partyPrintTimeSeconds: 0,
    partyWeightG: 0,
  },
);

export interface CalculatorJobConfig {
  jobKey: string;
  repeats: number;
  quoteMode: CalculatorQuoteMode;
  printTimeSeconds: number;
  /** Empty means the plate is charged at the order-wide machine rates. */
  physicalPrinterId: number | '';
}

export const createDefaultJobConfig = (job: ParsedJobState): CalculatorJobConfig => ({
  jobKey: job.key,
  repeats: 1,
  quoteMode: (job.parsed.object_groups?.length ?? 0) === 1 ? 'groups' : 'set',
  printTimeSeconds: Math.max(0, job.parsed.print_time_seconds ?? 0),
  physicalPrinterId: '',
});

/** One match is a fact from the file; two or more machines on one preset is the person's call. */
export const singleSuggestedPrinterId = (job: ParsedJobState): number | '' => {
  const ids = job.parsed.suggested_physical_printer_ids ?? [];
  return ids.length === 1 ? ids[0] : '';
};

export const appendJobConfigs = (
  current: CalculatorJobConfig[],
  added: ParsedJobState[],
): CalculatorJobConfig[] => [...current, ...createJobConfigs(added, true)];

export const jobPrinterNote = (
  job: ParsedJobState,
  config: CalculatorJobConfig,
): 'several' | 'fromFile' | 'default' => {
  if (config.physicalPrinterId === '') {
    return (job.parsed.suggested_physical_printer_ids?.length ?? 0) > 1 ? 'several' : 'default';
  }
  return config.physicalPrinterId === singleSuggestedPrinterId(job) ? 'fromFile' : 'default';
};

// A lone plate has no machine of its own on screen: its printer is the order-wide one.
export const createJobConfigs = (
  jobs: ParsedJobState[],
  assignSuggestedPrinters: boolean,
): CalculatorJobConfig[] => jobs.map((job) => ({
  ...createDefaultJobConfig(job),
  physicalPrinterId: assignSuggestedPrinters ? singleSuggestedPrinterId(job) : '',
}));

export const toHours = (hours: number, minutes: number, seconds: number): number =>
  hours + minutes / 60 + seconds / 3600;

export const formatHoursShort = (value: number | null | undefined, hourLabel: string, minLabel: string): string => {
  if (value == null || !Number.isFinite(value) || value <= 0) {
    return '—';
  }

  const wholeHours = Math.floor(value);
  const wholeMinutes = Math.round((value % 1) * 60);

  if (wholeHours === 0) {
    return `${wholeMinutes} ${minLabel}`;
  }

  if (wholeMinutes === 0) {
    return `${wholeHours} ${hourLabel}`;
  }

  return `${wholeHours} ${hourLabel} ${wholeMinutes} ${minLabel}`;
};
