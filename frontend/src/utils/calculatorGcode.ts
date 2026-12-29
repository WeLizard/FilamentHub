import type { TFunction } from 'i18next';
import type { CalculatorGcodeParseResponse, CalculatorParsedMaterial, OrcaSliceReport } from '../types/api';
import { pickPrimaryParsedMaterial } from './calculatorMaterialMatcher';
import { GcodeExcerptError, type GcodeExcerpt } from './gcodeExcerpt';
import type { PluginSliceParseResult } from './pluginBridge';
import { translateApiError } from './translateApiError';

export interface ParsedJobState {
  key: string;
  parsed: CalculatorGcodeParseResponse;
  printerProfileId?: number | null;
}

export type GcodeProcessingPhase = 'reading' | 'counting' | 'analyzing';

export interface GcodeProcessingProgress {
  phase: GcodeProcessingPhase;
  processedFiles: number;
  totalFiles: number;
  currentFileName: string | null;
  /** Share (0..1) of the current file already counted; only while `phase` is `counting`. */
  countedFraction?: number;
}

// Each file passes through three steps: the summary is read, the parts are counted
// (the long one: every move of the file is walked), then the server analyzes it.
const COUNTING_STARTS_AT = 0.1;
const COUNTING_SHARE = 0.8;
const ANALYZING_STARTS_AT = COUNTING_STARTS_AT + COUNTING_SHARE;

export const getGcodeProcessingPercent = (
  progress: GcodeProcessingProgress | null,
): number | null => {
  if (!progress) return null;
  if (progress.totalFiles <= 0) return 0;
  const withinFile = progress.phase === 'analyzing'
    ? ANALYZING_STARTS_AT
    : progress.phase === 'counting'
      ? COUNTING_STARTS_AT + COUNTING_SHARE * Math.min(1, Math.max(0, progress.countedFraction ?? 0))
      : 0;
  const completed = progress.processedFiles + withinFile;
  return Math.min(100, Math.round((completed / progress.totalFiles) * 100));
};

export const resolveParsedMaterialWeight = (
  material: CalculatorParsedMaterial,
  fallbackWeightG?: number | null,
): number => {
  if ((material.weight_g ?? 0) > 0) return material.weight_g!;
  if ((material.volume_cm3 ?? 0) > 0 && (material.density_g_cm3 ?? 0) > 0) {
    return Number((material.volume_cm3! * material.density_g_cm3!).toFixed(3));
  }
  if (
    (material.length_mm ?? 0) > 0
    && (material.diameter_mm ?? 0) > 0
    && (material.density_g_cm3 ?? 0) > 0
  ) {
    const radiusMm = material.diameter_mm! / 2;
    const volumeCm3 = (Math.PI * radiusMm * radiusMm * material.length_mm!) / 1000;
    return Number((volumeCm3 * material.density_g_cm3!).toFixed(3));
  }
  return fallbackWeightG && fallbackWeightG > 0 ? fallbackWeightG : 0;
};

export const findParsedMaterialForTool = (
  parsed: CalculatorGcodeParseResponse | null | undefined,
  toolIndex: number | null | undefined,
): CalculatorParsedMaterial | null => {
  if (!parsed) return null;
  if (toolIndex != null) {
    const exact = parsed.materials.find((material) => material.tool_index === toolIndex);
    if (exact) return exact;
  }
  return pickPrimaryParsedMaterial(parsed);
};

export const parsedJobKey = (parsed: CalculatorGcodeParseResponse, uploadIndex: number): string =>
  `${uploadIndex}:${parsed.file_name}:${parsed.file_size_bytes}:${parsed.plate_index ?? 0}`;

// The plugin answers with one job per plate; a plugin that predates plates sends the first only.
export const pluginSliceJobs = (result: PluginSliceParseResult): CalculatorGcodeParseResponse[] => {
  const isJob = (value: unknown): value is CalculatorGcodeParseResponse =>
    typeof value === 'object' && value !== null;
  if (Array.isArray(result.jobs)) return result.jobs.filter(isJob);
  return isJob(result.parsed) ? [result.parsed] : [];
};

// The machine the slice was made for belongs to its own jobs, not to the whole order.
export const pluginSliceJobStates = (
  jobs: CalculatorGcodeParseResponse[],
  slice: Pick<OrcaSliceReport, 'physical_printer_id' | 'printer_profile_id'>,
): ParsedJobState[] => jobs.map((parsed) => ({
  key: parsedJobKey(parsed, 0),
  parsed: slice.physical_printer_id
    ? { ...parsed, suggested_physical_printer_ids: [slice.physical_printer_id] }
    : parsed,
  printerProfileId: slice.printer_profile_id ?? null,
}));

const ALL_GCODE_FILES_FAILED = 'all_gcode_files_failed';

const isAbortError = (error: unknown): boolean => {
  const candidate = error as { code?: string; message?: string; name?: string };
  return candidate.code === 'ERR_CANCELED'
    || candidate.message === 'canceled'
    || candidate.name === 'AbortError';
};

const apiErrorCode = (error: unknown): string | null => {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    .response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'code' in detail) {
    return String((detail as { code: unknown }).code);
  }
  return null;
};

export const isCurrentGcodeOperation = (
  operationToken: number,
  currentToken: number,
): boolean => operationToken === currentToken;

export const runForCurrentGcodeOperation = (
  operationToken: number,
  currentToken: number,
  action: () => void,
): boolean => {
  if (!isCurrentGcodeOperation(operationToken, currentToken)) return false;
  action();
  return true;
};

const gcodeFailureKey = (error: unknown): string | null =>
  error instanceof GcodeExcerptError ? error.code : apiErrorCode(error);

interface GcodeBatchResult {
  jobs: ParsedJobState[];
  failedFiles: string[];
  /** Files whose plates are quoted by totals only: the parts could not be counted. */
  toolpathMissingFiles: string[];
}

export interface GcodeBatchRun {
  files: File[];
  signal: AbortSignal;
  buildExcerpt: (file: File, signal: AbortSignal) => Promise<GcodeExcerpt>;
  /** Counts the parts of a file in the browser; resolves with the JSON the server expects. */
  buildToolpath?: (
    file: File,
    signal: AbortSignal,
    onProgress: (fraction: number) => void,
  ) => Promise<string>;
  parseExcerpt: (
    excerpt: GcodeExcerpt,
    signal: AbortSignal,
  ) => Promise<{ jobs: CalculatorGcodeParseResponse[] }>;
  onProgress: (progress: GcodeProcessingProgress) => void;
  /** Throws a cancellation error when this run was cancelled or replaced. */
  ensureCurrent: () => void;
}

// The server refuses a toolpath it cannot accept as a whole request; the quote is still
// possible without it.
const TOOLPATH_REFUSALS = new Set(['ERR_GCODE_EXCERPT_INVALID', 'ERR_GCODE_EXCERPT_TOO_LARGE']);

/**
 * Reads the slicer summary out of each file in the browser, counts its parts there, and
 * sends only those small results for parsing; the whole file never leaves the device.
 */
export const parseGcodeFilesFromExcerpts = async ({
  files,
  signal,
  buildExcerpt,
  buildToolpath,
  parseExcerpt,
  onProgress,
  ensureCurrent,
}: GcodeBatchRun): Promise<GcodeBatchResult> => {
  const jobs: ParsedJobState[] = [];
  const failures: Array<{ fileName: string; error: unknown }> = [];
  const toolpathMissing: string[] = [];

  for (const [index, file] of files.entries()) {
    ensureCurrent();
    const report = (phase: GcodeProcessingPhase, countedFraction?: number) => onProgress({
      phase,
      processedFiles: index,
      totalFiles: files.length,
      currentFileName: file.name,
      countedFraction,
    });
    try {
      report('reading');
      let excerpt = await buildExcerpt(file, signal);
      ensureCurrent();

      let toolpathMissed = buildToolpath === undefined;
      if (buildToolpath) {
        report('counting', 0);
        try {
          const toolpath = await buildToolpath(
            file,
            signal,
            (fraction) => report('counting', fraction),
          );
          ensureCurrent();
          excerpt = { ...excerpt, toolpath };
        } catch (error) {
          ensureCurrent();
          if (isAbortError(error)) throw error;
          toolpathMissed = true;
        }
      }

      report('analyzing');
      let parsed: { jobs: CalculatorGcodeParseResponse[] };
      try {
        parsed = await parseExcerpt(excerpt, signal);
      } catch (error) {
        ensureCurrent();
        if (excerpt.toolpath === undefined || !TOOLPATH_REFUSALS.has(apiErrorCode(error) ?? '')) {
          throw error;
        }
        toolpathMissed = true;
        parsed = await parseExcerpt({ ...excerpt, toolpath: undefined }, signal);
      }
      ensureCurrent();
      if (toolpathMissed) toolpathMissing.push(file.name);
      jobs.push(...parsed.jobs.map((job) => ({
        key: parsedJobKey(job, index),
        parsed: job,
      })));
    } catch (error) {
      ensureCurrent();
      if (isAbortError(error)) throw error;
      failures.push({ fileName: file.name, error });
    }
  }

  if (jobs.length === 0) {
    // One shared reason is shown as it is (for example "no slicer summary in the
    // file"); mixed reasons collapse into the generic batch message.
    const keys = new Set(failures.map((failure) => gcodeFailureKey(failure.error)));
    if (failures.length > 0 && keys.size === 1 && !keys.has(null)) throw failures[0].error;
    throw new Error(ALL_GCODE_FILES_FAILED);
  }
  return {
    jobs,
    failedFiles: Array.from(new Set(failures.map((failure) => failure.fileName))),
    toolpathMissingFiles: Array.from(new Set(toolpathMissing)),
  };
};

export const resolveGcodeParseError = (error: unknown, t: TFunction): string | null => {
  if (!error) {
    return null;
  }

  const errorWithResponse = error as {
    response?: { data?: { detail?: unknown } };
    message?: string;
    code?: string;
    name?: string;
  };

  if (isAbortError(errorWithResponse)) {
    return null;
  }

  if (error instanceof GcodeExcerptError) {
    return translateApiError(t, { code: error.code }, t('profilePage.calc.unknownError'));
  }

  if (errorWithResponse.message === ALL_GCODE_FILES_FAILED) {
    return t('profilePage.calculator.batchParseAllFailed');
  }

  return translateApiError(
    t,
    errorWithResponse.response?.data?.detail ?? errorWithResponse.message,
    t('profilePage.calc.unknownError'),
  );
};
