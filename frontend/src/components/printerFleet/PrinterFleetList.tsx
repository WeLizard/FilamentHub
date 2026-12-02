import { useState, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { AlertTriangle, Check, CheckCircle2, Loader2, SlidersHorizontal } from 'lucide-react';

import type { PhysicalPrinter } from '../../api/client';
import { normalizeColorHex } from '../../utils/colorHex';
import { formatLastSeen } from '../../utils/deviceLink';
import { materialSlotLabel, materialSlotShortLabel } from '../../utils/materialSlotComparison';
import { formatNetWeight } from '../../utils/packaging';
import {
  FLEET_DETAILS,
  type FleetAttention,
  type FleetDetail,
  type FleetGroup,
  type FleetRow,
  type FleetSlot,
  type FleetSummary,
} from '../../utils/printerFleet';
import { Printer3DIcon } from '../icons/Printer3DIcon';
import type { PrinterSettingsTab } from '../printerSetup/PrinterSettingsWorkspace';
import { spoolGroupName } from '../SpoolGroupList';

type FleetFocus = 'all' | 'attention' | Exclude<FleetGroup, 'manual'>;

function durationLabel(seconds: number, t: TFunction): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return t('myPrinters.fleet.duration.ltMinute');
  if (minutes < 60) return t('myPrinters.fleet.duration.m', { minutes });
  return t('myPrinters.fleet.duration.hm', {
    hours: Math.floor(minutes / 60),
    minutes: minutes % 60,
  });
}

const degrees = (value: number) => Math.round(value);

const GROUP_DOT: Record<FleetGroup, string> = {
  printing: 'bg-cyan-400',
  idle: 'bg-emerald-400',
  silent: 'bg-slate-500',
  manual: 'bg-purple-300/60',
};

function SlotChip({ item, locale }: { item: FleetSlot; locale: string }) {
  const { t } = useTranslation();
  const fullName = materialSlotLabel(item.slot, t);
  const name = materialSlotShortLabel(item.slot, item.system.slots, item.system.provider, t);
  if (item.spoolId == null) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-amber-400/50 px-2 py-1 text-[11px] text-amber-100"
        title={fullName}
      >
        <span className="font-medium">{name}</span>
        {t('myPrinters.fleet.slot.empty')}
      </span>
    );
  }
  const spool = item.spool;
  const color = normalizeColorHex(spool?.filament?.color_hex);
  const material = spool?.filament?.material_type ?? null;
  return (
    <span
      className={`inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] ${
        item.low
          ? 'border-amber-400/40 bg-amber-400/10 text-amber-100'
          : 'border-white/12 bg-white/[0.05] text-purple-100/85'
      }`}
      title={[fullName, spool ? spoolGroupName(spool, t('workshop.spoolUnnamed', { id: spool.id })) : null]
        .filter(Boolean)
        .join(' · ')}
    >
      <span className="font-medium text-white/90">{name}</span>
      <span
        aria-hidden
        className="h-2.5 w-2.5 shrink-0 rounded-full border border-white/30"
        style={{ backgroundColor: color ?? 'transparent' }}
      />
      {spool == null ? (
        t('myPrinters.fleet.slot.unknown')
      ) : (
        <>
          {material && <span className="truncate">{material}</span>}
          <span className="shrink-0 tabular-nums">
            {formatNetWeight(Math.max(0, spool.remaining_weight_g), t, locale)}
          </span>
        </>
      )}
    </span>
  );
}

function attentionText(
  item: FleetAttention,
  row: FleetRow,
  t: TFunction,
  locale: string,
): { text: string; hint?: string } {
  const slot = row.slots.find((candidate) => candidate.slot.id === item.slotId);
  const slotName = slot
    ? materialSlotShortLabel(slot.slot, slot.system.slots, slot.system.provider, t)
    : null;
  switch (item.kind) {
    case 'print_failed':
      return {
        text: item.errorCode
          ? t('myPrinters.fleet.attention.printFailedCode', { code: item.errorCode })
          : t('myPrinters.fleet.attention.printFailed'),
      };
    case 'usage_not_counted':
      return item.reason
        ? {
            text: t('myPrinters.fleet.attention.usageNotCounted'),
            hint: t(`printJobs.usageIssues.reason.${item.reason}`, {
              slot: row.lastJob?.usage_issues?.[0]?.slot_index,
              defaultValue: t('printJobs.usageIssues.reason.unknown'),
            }),
          }
        : {
            text: t('myPrinters.fleet.attention.trackingInterrupted'),
            hint: t('printJobs.trackingInterruptedHint'),
          };
    case 'printing_without_spool':
      return {
        text: slotName
          ? t('myPrinters.fleet.attention.printingWithoutSpoolSlot', { slot: slotName })
          : t('myPrinters.fleet.attention.printingWithoutSpool'),
      };
    case 'low_filament':
      return {
        text: t('myPrinters.fleet.attention.lowFilament', {
          slot: slotName ?? '',
          weight: formatNetWeight(Math.max(0, item.remainingG ?? 0), t, locale),
        }),
      };
    case 'link_action':
      return { text: t('myPrinters.fleet.attention.linkAction') };
    case 'lost_while_printing':
      return { text: t('myPrinters.fleet.attention.lostWhilePrinting') };
    case 'needs_setup':
      return { text: t('myPrinters.fleet.attention.needsSetup') };
  }
}

const ATTENTION_TARGET: Record<FleetAttention['kind'], PrinterSettingsTab | 'history'> = {
  print_failed: 'history',
  link_action: 'connection',
  lost_while_printing: 'connection',
  usage_not_counted: 'history',
  printing_without_spool: 'feed',
  low_filament: 'feed',
  needs_setup: 'connection',
};

interface PrinterFleetListProps {
  /** Rows to show: the search of the page has already been applied. */
  rows: FleetRow[];
  /** Counts over every printer, whatever the search says. */
  summary: FleetSummary;
  /** More printers are still arriving, so the counts are not final. */
  loadingRest?: boolean;
  shown: ReadonlySet<FleetDetail>;
  onToggleDetail: (detail: FleetDetail) => void;
  now: number;
  onOpenPrinter: (printer: PhysicalPrinter, tab: PrinterSettingsTab) => void;
  onOpenHistory: (printer: PhysicalPrinter) => void;
}

/**
 * The fleet at a glance: who prints, who is free, who is silent, and where
 * filament accounting needs a person. Read-only by design.
 */
export function PrinterFleetList({
  rows,
  summary,
  loadingRest = false,
  shown,
  onToggleDetail,
  now,
  onOpenPrinter,
  onOpenHistory,
}: PrinterFleetListProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const [focus, setFocus] = useState<FleetFocus>('all');
  const [choosing, setChoosing] = useState(false);

  const visible = rows.filter((row) =>
    focus === 'all' ? true : focus === 'attention' ? row.attention.length > 0 : row.group === focus,
  );
  const columns = [
    'minmax(0,1.3fr)',
    'minmax(0,1.3fr)',
    ...(shown.has('slots') ? ['minmax(0,1.3fr)'] : []),
    ...(shown.has('lastPrint') ? ['minmax(0,1.1fr)'] : []),
    'minmax(0,1.4fr)',
  ].join(' ');
  const gridStyle = { '--fleet-cols': columns } as CSSProperties;
  const gridClass = 'lg:grid lg:grid-cols-[var(--fleet-cols)] lg:gap-4';

  const tiles: Array<{ focus: Exclude<FleetFocus, 'all'>; count: number; tone: string }> = [
    { focus: 'printing', count: summary.printing, tone: 'text-cyan-200' },
    { focus: 'idle', count: summary.idle, tone: 'text-emerald-200' },
    { focus: 'silent', count: summary.silent, tone: 'text-slate-200' },
    { focus: 'attention', count: summary.attention, tone: summary.attention > 0 ? 'text-amber-200' : 'text-purple-100/70' },
  ];

  const open = (row: FleetRow, target: PrinterSettingsTab | 'history') =>
    target === 'history' ? onOpenHistory(row.printer) : onOpenPrinter(row.printer, target);

  return (
    <section className="space-y-3" aria-label={t('myPrinters.fleet.listLabel')}>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {tiles.map((tile) => (
          <button
            key={tile.focus}
            type="button"
            aria-pressed={focus === tile.focus}
            onClick={() => setFocus(focus === tile.focus ? 'all' : tile.focus)}
            className={`min-w-0 rounded-2xl border px-3.5 py-2.5 text-left transition ${
              focus === tile.focus
                ? 'border-purple-400/60 bg-purple-500/15'
                : tile.focus === 'attention' && tile.count > 0
                  ? 'border-amber-400/30 bg-amber-400/[0.07] hover:border-amber-400/50'
                  : 'border-white/12 bg-white/[0.04] hover:border-purple-400/30'
            }`}
          >
            <span className={`block text-2xl font-bold tabular-nums leading-tight ${tile.tone}`}>
              {tile.count}
            </span>
            <span className="block truncate text-xs text-purple-100/75">
              {t(`myPrinters.fleet.summary.${tile.focus}`)}
            </span>
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p className="text-xs text-purple-200/60">
          {summary.manual > 0 && t('myPrinters.fleet.summary.manual', { count: summary.manual })}
        </p>
        <button
          type="button"
          aria-expanded={choosing}
          onClick={() => setChoosing((current) => !current)}
          className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
            choosing ? 'bg-white/10 text-white' : 'text-purple-200 hover:bg-white/5 hover:text-white'
          }`}
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          {t('myPrinters.fleet.details.button')}
        </button>
      </div>
      {choosing && (
        <div
          className="flex flex-wrap gap-1.5 rounded-xl border border-white/10 bg-white/[0.03] p-2"
          role="group"
          aria-label={t('myPrinters.fleet.details.button')}
        >
          {FLEET_DETAILS.map((detail) => (
            <button
              key={detail}
              type="button"
              aria-pressed={shown.has(detail)}
              onClick={() => onToggleDetail(detail)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition ${
                shown.has(detail)
                  ? 'border-purple-400/50 bg-purple-500/20 text-white'
                  : 'border-white/12 text-purple-200/75 hover:text-white'
              }`}
            >
              {shown.has(detail) && <Check className="h-3 w-3" />}
              {t(`myPrinters.fleet.details.${detail}`)}
            </button>
          ))}
        </div>
      )}

      {visible.length === 0 ? (
        <div className="rounded-2xl border border-white/12 bg-white/[0.03] p-6 text-center">
          <p className="text-sm text-purple-100/75">{t('myPrinters.fleet.emptyFocus')}</p>
          {focus !== 'all' && (
            <button
              type="button"
              onClick={() => setFocus('all')}
              className="mt-3 rounded-xl border border-white/15 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-white/10"
            >
              {t('myPrinters.fleet.showAll')}
            </button>
          )}
        </div>
      ) : (
        <div
          className="overflow-hidden rounded-2xl border border-white/12 bg-white/[0.03]"
          style={gridStyle}
        >
          <div
            className={`hidden border-b border-white/10 px-4 py-2 text-[11px] font-medium uppercase tracking-wide text-purple-200/55 ${gridClass}`}
            aria-hidden
          >
            <span>{t('myPrinters.fleet.columns.printer')}</span>
            <span>{t('myPrinters.fleet.columns.state')}</span>
            {shown.has('slots') && <span>{t('myPrinters.fleet.columns.slots')}</span>}
            {shown.has('lastPrint') && <span>{t('myPrinters.fleet.columns.lastPrint')}</span>}
            <span>{t('myPrinters.fleet.columns.attention')}</span>
          </div>
          <ul className="divide-y divide-white/10">
            {visible.map((row) => {
              const { printer, live, lastJob } = row;
              const busy = row.group === 'printing';
              const stateLabel = live
                ? live.state === 'unknown'
                  ? t('deviceLink.active')
                  : t(`presetSlots.bambu.state.${live.state}`, { defaultValue: live.state })
                : row.group === 'manual'
                  ? t('myPrinters.fleet.manual')
                  : t(`deviceLink.${row.group === 'idle' ? 'active' : row.link}`);
              const facts = live
                ? [
                    shown.has('time') && busy && live.remaining_seconds != null
                      ? t('myPrinters.fleet.timeLeft', {
                          time: durationLabel(live.remaining_seconds, t),
                        })
                      : null,
                    shown.has('layers') && live.current_layer != null
                      ? t('myPrinters.liveLayer', {
                          current: live.current_layer,
                          total: live.total_layers ?? '—',
                        })
                      : null,
                    shown.has('temperatures') && live.nozzle_temperature != null
                      ? t('myPrinters.fleet.temps.nozzle', { value: degrees(live.nozzle_temperature) })
                      : null,
                    shown.has('temperatures') && live.bed_temperature != null
                      ? t('myPrinters.fleet.temps.bed', { value: degrees(live.bed_temperature) })
                      : null,
                    shown.has('temperatures') && live.chamber_temperature != null
                      ? t('myPrinters.fleet.temps.chamber', { value: degrees(live.chamber_temperature) })
                      : null,
                  ].filter((fact): fact is string => fact != null)
                : [];
              // Empty slots are a number, not a row of chips: only a slot the
              // printer is feeding from without a spool is worth a chip.
              const shownSlots = row.slots.filter(
                (item) => item.spoolId != null || (busy && item.feeding),
              );
              const emptySlots = row.slots.filter(
                (item) => item.spoolId == null && item.slot.kind === 'slot',
              ).length - shownSlots.filter((item) => item.spoolId == null && item.slot.kind === 'slot').length;
              const jobWeight = lastJob
                ? lastJob.confirmed_consumption_g + lastJob.estimated_consumption_g
                : 0;

              return (
                <li
                  key={printer.id}
                  className={`flex flex-col gap-2 border-l-2 px-4 py-3 lg:items-start ${gridClass} ${
                    row.attention.length > 0 ? 'border-l-amber-400/70' : 'border-l-transparent'
                  }`}
                >
                  <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-4 gap-y-1.5 lg:contents">
                    <button
                      type="button"
                      onClick={() => onOpenPrinter(printer, 'connection')}
                      className="group flex min-w-0 max-w-full items-center gap-2.5 text-left"
                    >
                      <span className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/12 bg-purple-500/15 text-purple-200">
                        <Printer3DIcon size={18} />
                        <span
                          aria-hidden
                          className={`absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-slate-900 ${GROUP_DOT[row.group]}`}
                        />
                      </span>
                      <span className="line-clamp-2 break-words text-sm font-semibold leading-snug text-white group-hover:text-purple-100">
                        {printer.name}
                      </span>
                    </button>

                    <div className="min-w-0 max-w-full text-xs lg:max-w-none">
                      <div className="flex flex-wrap items-baseline gap-x-2">
                        <span
                          className={`font-medium ${
                            live?.state === 'failed'
                              ? 'text-red-300'
                              : busy
                                ? 'text-cyan-100'
                                : row.group === 'idle'
                                  ? 'text-emerald-200'
                                  : 'text-purple-100/75'
                          }`}
                        >
                          {stateLabel}
                        </span>
                        {busy && live?.progress_percent != null && (
                          <span className="tabular-nums text-cyan-100/90">
                            {Math.round(live.progress_percent)}%
                          </span>
                        )}
                        {row.group === 'silent' && row.lastContactAt && (
                          <span className="text-purple-200/55">
                            {formatLastSeen(row.lastContactAt, t, locale, now)}
                          </span>
                        )}
                      </div>
                      {busy && live?.progress_percent != null && (
                        <div
                          className="mt-1.5 h-1.5 w-40 max-w-full overflow-hidden rounded-full bg-white/10"
                          role="progressbar"
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(live.progress_percent)}
                          aria-label={printer.name}
                        >
                          <div
                            className="h-full rounded-full bg-cyan-400/80"
                            style={{ width: `${Math.min(100, Math.max(0, live.progress_percent))}%` }}
                          />
                        </div>
                      )}
                      {facts.length > 0 && (
                        <p className="mt-1 text-[11px] tabular-nums text-purple-200/70">
                          {facts.join(' · ')}
                        </p>
                      )}
                      {busy && live?.job_name && (
                        <p className="mt-0.5 truncate text-[11px] text-purple-200/55" title={live.job_name}>
                          {live.job_name}
                        </p>
                      )}
                    </div>
                  </div>

                  {shown.has('slots') && (
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      {shownSlots.map((item) => (
                        <SlotChip key={item.slot.id} item={item} locale={locale} />
                      ))}
                      {row.slots.length === 0 ? (
                        <span className="hidden text-xs text-purple-200/40 lg:inline">—</span>
                      ) : (
                        emptySlots > 0 && (
                          <span className="text-[11px] text-purple-200/50">
                            {shownSlots.length === 0
                              ? t('myPrinters.fleet.slot.noneAssigned')
                              : t('myPrinters.fleet.slot.emptyCount', { count: emptySlots })}
                          </span>
                        )
                      )}
                    </div>
                  )}

                  {shown.has('lastPrint') && (
                    <div className="min-w-0 text-xs">
                      {lastJob ? (
                        <button
                          type="button"
                          onClick={() => onOpenHistory(printer)}
                          className="block max-w-full text-left text-purple-100/85 transition hover:text-white"
                        >
                          <span className="block truncate" title={lastJob.title}>
                            <span className="text-purple-200/55 lg:hidden">
                              {t('myPrinters.fleet.columns.lastPrint')}:{' '}
                            </span>
                            {lastJob.title}
                          </span>
                          <span className="block truncate text-[11px] tabular-nums text-purple-200/55">
                            {[
                              t(`printJobs.status.${lastJob.status}`, { defaultValue: lastJob.status }),
                              formatLastSeen(
                                lastJob.finished_at ?? lastJob.started_at ?? lastJob.created_at,
                                t,
                                locale,
                                now,
                              ),
                              jobWeight > 0 ? formatNetWeight(jobWeight, t, locale) : null,
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                        </button>
                      ) : (
                        <span className="hidden text-purple-200/40 lg:inline">—</span>
                      )}
                    </div>
                  )}

                  <div className="min-w-0 space-y-1 text-xs">
                    {row.attention.length === 0 ? (
                      <span className="hidden items-center gap-1.5 text-purple-200/45 lg:inline-flex">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        {t('myPrinters.fleet.allGood')}
                      </span>
                    ) : (
                      row.attention.map((item) => {
                        const { text, hint } = attentionText(item, row, t, locale);
                        return (
                          <button
                            key={`${item.kind}:${item.slotId ?? ''}`}
                            type="button"
                            onClick={() => open(row, ATTENTION_TARGET[item.kind])}
                            title={hint}
                            className="flex items-start gap-1.5 text-left text-amber-200 transition hover:text-amber-50"
                          >
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span>{text}</span>
                          </button>
                        );
                      })
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {loadingRest && (
        <p className="flex items-center gap-2 text-xs text-purple-200/60">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('myPrinters.fleet.loadingRest')}
        </p>
      )}
    </section>
  );
}
