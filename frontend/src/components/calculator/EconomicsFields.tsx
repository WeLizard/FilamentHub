import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, HelpCircle } from 'lucide-react';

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

interface EconomicsFieldsProps {
  values: EconomicsValues;
  symbol: string;
  onChange: (field: EconomicsField, value: number) => void;
  onCommit?: (field: EconomicsField, value: number | null) => void;
  estimated?: Partial<Record<EconomicsField, boolean>>;
  breakdown: { depreciation: number; electricity: number; maintenance: number; cost: number };
  detailsOpen: boolean;
  onToggleDetails: () => void;
  usage?: ReactNode;
  upkeepExtra?: ReactNode;
  powerExtra?: ReactNode;
  rateChoices?: ReactNode;
  header?: ReactNode;
}

const inputClass =
  'w-full max-w-[8rem] rounded-2xl border border-white/10 bg-slate-950/60 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-cyan-400/60';

export const EconomicsFields: React.FC<EconomicsFieldsProps> = ({
  values,
  symbol,
  onChange,
  onCommit,
  estimated = {},
  breakdown,
  detailsOpen,
  onToggleDetails,
  usage,
  upkeepExtra,
  powerExtra,
  rateChoices,
  header,
}) => {
  const { t } = useTranslation();
  const [drafts, setDrafts] = useState<Partial<Record<EconomicsField, string>>>({});
  const margin = Math.round((values.rate - breakdown.cost) * 100) / 100;

  const inputValue = (name: EconomicsField): string => (
    drafts[name] ?? String(values[name])
  );

  const changeInput = (name: EconomicsField, rawValue: string) => {
    setDrafts((current) => ({ ...current, [name]: rawValue }));
    if (rawValue !== '') {
      onChange(name, Math.max(0, Number(rawValue) || 0));
    } else if (!onCommit) {
      onChange(name, 0);
    }
  };

  const commitInput = (name: EconomicsField, rawValue: string) => {
    // Focus passing through a field is not an edit; only typed values are saved.
    if (drafts[name] === undefined) return;
    setDrafts((current) => {
      const next = { ...current };
      delete next[name];
      return next;
    });
    onCommit?.(name, rawValue === '' ? null : Math.max(0, Number(rawValue) || 0));
  };

  const tip = (text: string) => (
    <span className="group/tip relative inline-flex shrink-0 align-middle">
      <span className="text-slate-500 transition-colors group-hover/tip:text-cyan-200" aria-label={text}>
        <HelpCircle className="h-3 w-3" />
      </span>
      <span
        role="tooltip"
        className="pointer-events-none absolute left-0 top-full z-[70] mt-1.5 hidden w-56 rounded-lg border border-white/10 bg-slate-950/95 px-3 py-2 text-left text-xs leading-relaxed text-slate-200 shadow-2xl shadow-black/30 group-hover/tip:block"
      >
        {text}
      </span>
    </span>
  );

  const estimateBadge = (name: EconomicsField) => (
    estimated[name] ? (
      <span
        className="rounded-full border border-white/10 px-1.5 text-[10px] font-normal leading-4 text-slate-400"
        title={t('printerCost.estimateHint')}
      >
        {t('printerCost.estimateBadge')}
      </span>
    ) : null
  );

  const field = (
    name: EconomicsField,
    label: string,
    suffix: string,
    tipText?: string,
    extra?: ReactNode,
  ) => (
    <label className="block">
      <span className="mb-1 flex flex-wrap items-center gap-1.5 text-xs font-medium leading-4 text-slate-300">
        {label}
        {tipText ? tip(tipText) : null}
        {estimateBadge(name)}
      </span>
      <div className="flex items-center gap-2">
        <input
          type="number"
          min="0"
          inputMode="decimal"
          className={inputClass}
          value={inputValue(name)}
          placeholder="0"
          onChange={(event) => changeInput(name, event.target.value)}
          onBlur={(event) => commitInput(name, event.target.value)}
        />
        <span className="shrink-0 text-xs text-slate-400">{suffix}</span>
      </div>
      {extra}
    </label>
  );

  return (
    <div className="space-y-3">
      {header}

      <div className="grid grid-cols-1 gap-x-4 gap-y-3 sm:grid-cols-2">
        {field('purchaseCost', t('printerCost.purchaseCostShort'), symbol, t('printerCost.purchaseCostTip'))}
        {field('lifeHours', t('printerCost.lifeHoursShort'), t('printerCost.hoursAbbr'), t('printerCost.lifeHoursTip'))}
        {field(
          'powerWatts',
          t('printerCost.powerShort'),
          t('printerCost.wattAbbr'),
          t('printerCost.powerTip'),
          powerExtra,
        )}
        {field(
          'maintenance',
          t('printerCost.maintenanceShort'),
          `${symbol}/${t('printerCost.hourAbbr')}`,
          t('printerCost.maintenanceTip'),
        )}
      </div>

      {upkeepExtra}
      {usage}

      <div className="rounded-2xl border border-white/10 bg-white/[0.04] p-3">
        <p className="text-sm font-semibold text-white">
          {t('printerCost.costLine', { value: breakdown.cost.toFixed(2), symbol })}
        </p>
        <button
          type="button"
          onClick={onToggleDetails}
          className="mt-1.5 flex items-center gap-1 text-xs font-semibold text-cyan-300"
        >
          {t('printerCost.howCalculated')}
          <ChevronDown className={`h-3.5 w-3.5 transition-transform ${detailsOpen ? 'rotate-180' : ''}`} />
        </button>
        {detailsOpen ? (
          <div className="mt-2.5 space-y-1.5 border-t border-white/10 pt-2.5 text-xs text-slate-300">
            {/* Each line names the fields above that produce it, so it is clear which
                input to change when a number looks wrong. */}
            <div className="flex justify-between gap-4">
              <span>
                {t('printerCost.wearLine')}
                <span className="ml-1.5 text-slate-500">{t('printerCost.wearFrom')}</span>
              </span>
              <span className="tabular-nums">{breakdown.depreciation.toFixed(2)} {symbol}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span>
                {t('printerCost.electricityLine')}
                <span className="ml-1.5 text-slate-500">{t('printerCost.electricityFrom')}</span>
              </span>
              <span className="tabular-nums">{breakdown.electricity.toFixed(2)} {symbol}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span>
                {t('printerCost.maintenanceLine')}
                <span className="ml-1.5 text-slate-500">{t('printerCost.maintenanceFrom')}</span>
              </span>
              <span className="tabular-nums">{breakdown.maintenance.toFixed(2)} {symbol}</span>
            </div>
          </div>
        ) : null}
      </div>

      <div>
        <span className="mb-1 flex flex-wrap items-center gap-1.5 text-xs font-medium leading-4 text-slate-300">
          {t('printerCost.rateLabel')}
          {tip(t('printerCost.rateTip'))}
          {estimateBadge('rate')}
        </span>
        <div className="flex items-center gap-2">
          <input
            type="number"
            min="0"
            inputMode="decimal"
            aria-label={t('printerCost.rateLabel')}
            className={inputClass}
            value={inputValue('rate')}
            placeholder="0"
            onChange={(event) => changeInput('rate', event.target.value)}
            onBlur={(event) => commitInput('rate', event.target.value)}
          />
          <span className="shrink-0 text-xs text-slate-400">
            {t('printerCost.perHour', { symbol })}
          </span>
        </div>
        {rateChoices}
        {breakdown.depreciation <= 0 ? (
          <p className="mt-1.5 text-[11px] leading-4 text-slate-500">
            {t('printerCost.rateNeedsCost')}
          </p>
        ) : null}
        <p className={`mt-1.5 text-[11px] leading-4 ${margin < 0 ? 'text-amber-300' : 'text-slate-500'}`}>
          {margin < 0
            ? t('printerCost.marginNegative', { value: Math.abs(margin).toFixed(2), symbol })
            : t('printerCost.margin', { value: margin.toFixed(2), symbol })}
        </p>
      </div>
    </div>
  );
};
