import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';

import {
  physicalPrintersAPI,
  type PrinterEconomics,
} from '../../api/client';
import { toast } from '../Toast';
import { currencySymbol } from '../../utils/currency';
import { translateApiError } from '../../utils/translateApiError';
import { EconomicsFields } from './EconomicsFields';
import {
  USAGE_HOURS,
  USAGE_OPTIONS,
  calculateDepreciationPerHour,
  printerEconomicsPatchForField,
  printerPowerPartsPatch,
  resolveEditableMachineRate,
  resolveEditableMoneyValue,
  sameCurrency,
  usageForLifeHours,
  type EconomicsField,
  type EconomicsValues,
} from './printerCostValues';
import { PowerPartsBreakdown, type PowerPart } from './PowerPartsBreakdown';
import { EconomicsReadinessPanel } from './EconomicsReadinessPanel';
import {
  ESTIMATED_ECONOMICS_SOURCES,
  enqueueEconomicsSave,
} from '../../utils/economicsReadiness';
import type { EconomicsSource } from '../../types/api';

interface PrinterCostFormProps {
  printerId: number;
  printerName: string;
  currency: string;
  fallback: EconomicsValues;
  onSaved?: (economics: PrinterEconomics) => void;
  onStatusChange?: (status: 'saving' | 'saved' | null) => void;
}

const UPKEEP_OPTIONS = [
  { key: 'upkeepLow', value: 2 },
  { key: 'upkeepMid', value: 5 },
  { key: 'upkeepHigh', value: 10 },
] as const;

const roundMoney = (value: number): number => Math.round(value * 100) / 100;

const isEstimated = (source: EconomicsSource | undefined): boolean =>
  source != null && ESTIMATED_ECONOMICS_SOURCES.has(source);

const EMPTY_VALUES: EconomicsValues = { purchaseCost: 0, lifeHours: 0, powerWatts: 0, maintenance: 0, rate: 0 };

function finishEdit<T extends object>(
  current: Partial<T>,
  field: keyof T,
  confirmed: T[keyof T] | undefined,
): Partial<T> {
  if (current[field] !== confirmed) return current;
  const next = { ...current };
  delete next[field];
  return next;
}

export function PrinterCostForm(props: PrinterCostFormProps) {
  return <PrinterCostEditor key={`${props.printerId}:${props.currency}`} {...props} />;
}

const PrinterCostEditor: React.FC<PrinterCostFormProps> = ({
  printerId,
  printerName,
  currency,
  fallback,
  onSaved,
  onStatusChange,
}) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  const [editedValues, setEditedValues] = useState<Partial<EconomicsValues>>({});
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [editedParts, setEditedParts] = useState<Partial<Record<PowerPart, number | null>>>({});
  const [saveError, setSaveError] = useState(false);
  const savedTimerRef = useRef<number | undefined>(undefined);
  const saveQueueRef = useRef<Promise<void>>(Promise.resolve());
  const saveSequenceRef = useRef(0);
  const mountedRef = useRef(true);

  const economicsQuery = useQuery({
    queryKey: ['printer-economics', printerId],
    queryFn: () => physicalPrintersAPI.economics(printerId),
    retry: false,
  });
  const saved = economicsQuery.data;
  const selectedUsage = usageForLifeHours(editedValues.lifeHours ?? saved?.useful_life_hours ?? fallback.lifeHours);
  const usage = selectedUsage ?? 'regular';
  const suggestionQuery = useQuery({
    queryKey: ['printer-economics-suggestion', printerId, usage],
    queryFn: () => physicalPrintersAPI.economicsSuggestion(printerId, usage),
    retry: false,
  });

  const suggestion = suggestionQuery.data;
  const economicsCurrency = currency;
  const symbol = currencySymbol(economicsCurrency);
  const calculatorMoneyMatchesEditor = sameCurrency(
    economicsCurrency,
    saved?.calculator_currency,
  );

  const values = useMemo(() => ({
    ...(saved ? {
      purchaseCost: resolveEditableMoneyValue(
        saved.purchase_cost,
        saved.economics_currency,
        fallback.purchaseCost,
        saved.calculator_currency,
        saved.readiness.money_currency,
        economicsCurrency,
      ),
      lifeHours: saved.useful_life_hours ?? fallback.lifeHours ?? suggestion?.useful_life_hours ?? 0,
      // The draw the calculator will charge, whichever of total, parts, account or
      // catalog it came from; a stored total can be outranked by a part breakdown.
      powerWatts: Math.round(saved.calculator_printer_power_w),
      maintenance: resolveEditableMoneyValue(
        saved.maintenance_cost_per_hour,
        saved.economics_currency,
        fallback.maintenance,
        saved.calculator_currency,
        saved.readiness.money_currency,
        economicsCurrency,
      ),
      rate: resolveEditableMachineRate(saved, economicsCurrency),
    } : EMPTY_VALUES),
    ...editedValues,
  }), [saved, fallback, suggestion?.useful_life_hours, economicsCurrency, editedValues]);
  const parts: Record<PowerPart, number | null> = {
    hotend: saved?.power_hotend_w ?? null,
    bed: saved?.power_bed_w ?? null,
    steppers: saved?.power_steppers_w ?? null,
    electronics: saved?.power_electronics_w ?? null,
    ...editedParts,
  };

  // Unsaved parts show what we worked out for this machine as placeholders: the bed
  // comes from its own size, and nothing counts until a part is actually entered.
  const partPlaceholders = useMemo<Partial<Record<PowerPart, number>>>(() => (
    suggestion
      ? {
          hotend: suggestion.power_hotend_w,
          bed: Math.round(suggestion.power_bed_w),
          steppers: suggestion.power_steppers_w,
          electronics: suggestion.power_electronics_w,
        }
      : {}
  ), [suggestion]);

  const estimated = useMemo<Partial<Record<EconomicsField, boolean>>>(() => {
    const fieldSources = saved?.field_sources ?? {};
    return {
      purchaseCost: isEstimated(fieldSources.purchase_cost),
      lifeHours: isEstimated(fieldSources.useful_life_hours),
      powerWatts: isEstimated(saved?.applied_sources.printer_power_w),
      maintenance: isEstimated(fieldSources.maintenance_cost_per_hour),
      rate: isEstimated(saved?.applied_sources.machine_hour_rate),
    };
  }, [saved]);

  // The platform note claims we filled something in; once every physical value
  // is the owner's own, that claim is false and only reads as a warning.
  const usesPlatformEstimate = estimated.lifeHours
    || estimated.powerWatts
    || Object.values(parts).some((value) => value == null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      window.clearTimeout(savedTimerRef.current);
    };
  }, []);

  const breakdown = useMemo(() => {
    const tariff = calculatorMoneyMatchesEditor
      ? saved?.calculator_electricity_cost_per_kwh ?? 0
      : 0;
    const depreciation = calculateDepreciationPerHour(
      values.purchaseCost,
      values.lifeHours,
      saved?.residual_value,
    );
    const electricity = (values.powerWatts / 1000) * tariff;
    return {
      depreciation: roundMoney(depreciation),
      electricity: roundMoney(electricity),
      maintenance: roundMoney(values.maintenance),
      cost: roundMoney(depreciation + electricity + values.maintenance),
    };
  }, [values, saved, calculatorMoneyMatchesEditor]);

  const rateChoices = useMemo(() => {
    if (breakdown.depreciation <= 0) {
      return [];
    }
    const base = breakdown.cost;
    const step = base < 20 ? 1 : 5;
    const round = (value: number) => Math.ceil(value / step) * step;
    const min = round(base * 1.25);
    const balanced = Math.max(round(base * 1.9), min + step);
    return [
      { key: 'min', value: min },
      { key: 'balanced', value: balanced },
      { key: 'safe', value: Math.max(round(base * 2.5), balanced + step) },
    ];
  }, [breakdown.cost, breakdown.depreciation]);

  const enqueueSave = (request: () => Promise<PrinterEconomics>, onConfirmed?: () => void) => {
    const sequence = ++saveSequenceRef.current;
    setSaveError(false);
    onStatusChange?.('saving');
    const queued = enqueueEconomicsSave(saveQueueRef.current, request);
    const task = queued.task;
    saveQueueRef.current = queued.tail;
    void task
      .then((economics) => {
        if (!mountedRef.current) return;
        queryClient.setQueryData(['printer-economics', printerId], economics);
        onConfirmed?.();
        if (sequence !== saveSequenceRef.current) return;
        setSaveError(false);
        onSaved?.(economics);
        onStatusChange?.('saved');
        window.clearTimeout(savedTimerRef.current);
        savedTimerRef.current = window.setTimeout(() => onStatusChange?.(null), 2000);
      })
      .catch((error) => {
        if (!mountedRef.current || sequence !== saveSequenceRef.current) return;
        setSaveError(true);
        onStatusChange?.(null);
        const detail = (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
        toast.error(translateApiError(t, detail, t('printerCost.saveError')));
      });
  };

  const change = (field: EconomicsField, value: number) =>
    setEditedValues((current) => ({ ...current, [field]: value }));

  const commit = (field: EconomicsField, value: number | null) => {
    const enteredValue = value ?? 0;
    change(field, enteredValue);
    const patch = printerEconomicsPatchForField(field, value, {
      stored: saved?.economics_currency,
      editor: economicsCurrency,
    });
    enqueueSave(() => physicalPrintersAPI.updateEconomics(printerId, patch), () => {
      setEditedValues((current) => finishEdit<EconomicsValues>(current, field, enteredValue));
    });
  };

  /** Persist the server's physical estimates without relabelling monetary fields. */
  const applySuggested = () => {
    if (!suggestion) return;
    enqueueSave(() => physicalPrintersAPI.applyEconomicsSuggestion(printerId, {
      usage,
      fields: [
        'average_power_watts',
        'power_hotend_w',
        'power_bed_w',
        'power_steppers_w',
        'power_electronics_w',
        'useful_life_hours',
      ],
    }), () => {
      setEditedValues((current) => {
        const afterLifeHours = finishEdit<EconomicsValues>(current, 'lifeHours', editedValues.lifeHours);
        return finishEdit<EconomicsValues>(afterLifeHours, 'powerWatts', editedValues.powerWatts);
      });
      setEditedParts((current) => {
        let next = current;
        for (const part of Object.keys(editedParts) as PowerPart[]) {
          next = finishEdit<Record<PowerPart, number | null>>(next, part, editedParts[part]);
        }
        return next;
      });
    });
  };

  if (economicsQuery.isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="h-5 w-5 animate-spin text-cyan-300" />
      </div>
    );
  }

  if (economicsQuery.isError || !saved) {
    return (
      <div className="rounded-2xl border border-amber-400/20 bg-amber-500/[0.06] p-4" role="alert">
        <p className="text-sm text-amber-100">{t('printerCost.readiness.loadError')}</p>
        <button
          type="button"
          onClick={() => void economicsQuery.refetch()}
          className="mt-3 inline-flex rounded-xl border border-white/10 bg-white/[0.07] px-3 py-2 text-xs font-semibold text-white transition hover:bg-white/10"
        >
          {t('printerCost.readiness.retry')}
        </button>
      </div>
    );
  }

  return (
    <EconomicsFields
      values={values}
      symbol={symbol}
      onChange={change}
      onCommit={commit}
      estimated={estimated}
      breakdown={breakdown}
      detailsOpen={detailsOpen}
      onToggleDetails={() => setDetailsOpen((open) => !open)}
      upkeepExtra={
        <div>
          <span className="mb-1 block text-xs font-medium leading-4 text-slate-300">
            {t('printerCost.upkeepQuestion')}
          </span>
          <div className="flex flex-wrap gap-2">
            {UPKEEP_OPTIONS.map((option) => (
              <button
                key={option.key}
                type="button"
                onClick={() => commit('maintenance', option.value)}
                className={`rounded-full border px-3 py-1.5 text-xs transition ${
                  values.maintenance === option.value
                    ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                    : 'border-white/10 bg-slate-950/40 text-slate-400 hover:border-white/20 hover:text-slate-200'
                }`}
              >
                {t(`printerCost.${option.key}`)}
              </button>
            ))}
          </div>
          <p className="mt-1.5 text-[11px] leading-4 text-slate-500">
            {t('printerCost.upkeepHint')}
          </p>
        </div>
      }
      powerExtra={
        <PowerPartsBreakdown
          hotend={parts.hotend}
          bed={parts.bed}
          steppers={parts.steppers}
          electronics={parts.electronics}
          placeholders={partPlaceholders}
          onChange={(part, value) => setEditedParts((current) => ({ ...current, [part]: value }))}
          onCommit={(part, value) => {
            const enteredValue = value ?? 0;
            const nextParts = { ...parts, [part]: enteredValue };
            setEditedParts((current) => ({ ...current, [part]: enteredValue }));
            enqueueSave(() => physicalPrintersAPI.updateEconomics(
              printerId,
              printerPowerPartsPatch(nextParts, partPlaceholders),
            ), () => {
              setEditedParts((current) => finishEdit<Record<PowerPart, number | null>>(current, part, enteredValue));
            });
          }}
        />
      }
      header={
        <div className="space-y-3">
          {saveError ? (
            <p className="rounded-xl border border-amber-400/20 bg-amber-500/[0.06] px-3 py-2 text-xs text-amber-100" role="alert">
              {t('printerCost.saveError')}
            </p>
          ) : null}
          <EconomicsReadinessPanel
            entries={[{
              id: `printer-${printerId}`,
              label: printerName,
              readiness: saved.readiness,
            }]}
          />
          {suggestion && usesPlatformEstimate ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 flex-1 text-[11px] leading-4 text-slate-400">
                {t(`printerCost.confidence.${suggestion.confidence}`, {
                  model: suggestion.model_name ?? printerName,
                })}
              </p>
              <button
                type="button"
                onClick={applySuggested}
                className="shrink-0 rounded-full border border-white/10 bg-slate-950/40 px-3 py-1.5 text-xs text-slate-300 transition hover:border-white/20 hover:text-white"
              >
                {t('printerCost.applySuggested')}
              </button>
            </div>
          ) : null}
        </div>
      }
      usage={
        <div>
          <span className="mb-1 block text-xs font-medium leading-4 text-slate-300">
            {t('printerCost.usageQuestion')}
          </span>
          <div className="flex flex-wrap gap-2">
            {USAGE_OPTIONS.map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => commit('lifeHours', USAGE_HOURS[option])}
                className={`rounded-full border px-3 py-1.5 text-xs transition ${
                  selectedUsage === option
                    ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                    : 'border-white/10 bg-slate-950/40 text-slate-300 hover:border-white/20'
                }`}
              >
                {t(`printerCost.usage.${option}`)}
              </button>
            ))}
          </div>
          <p className="mt-1.5 text-[11px] leading-4 text-slate-500">{t('printerCost.usageHint')}</p>
        </div>
      }
      rateChoices={
        <div className="mt-2 flex flex-wrap gap-2">
          {rateChoices.map((choice) => (
            <button
              key={choice.key}
              type="button"
              onClick={() => commit('rate', choice.value)}
              className={`rounded-full border px-3 py-1.5 text-xs transition ${
                values.rate === choice.value
                  ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                  : 'border-white/10 bg-slate-950/40 text-slate-300 hover:border-white/20'
              }`}
            >
              {t(`printerCost.rateChoice.${choice.key}`)} {choice.value}
            </button>
          ))}
        </div>
      }
    />
  );
};
