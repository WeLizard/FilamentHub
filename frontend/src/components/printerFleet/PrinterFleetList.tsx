import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  History,
  Loader2,
  Pencil,
  SlidersHorizontal,
  Users,
} from 'lucide-react';

import type { PhysicalPrinter } from '../../api/client';
import { normalizeColorHex } from '../../utils/colorHex';
import { formatLastSeen } from '../../utils/deviceLink';
import { materialSlotLabel, materialSlotShortLabel } from '../../utils/materialSlotComparison';
import { usageIssueText } from '../../utils/usageIssues';
import { formatNetWeight } from '../../utils/packaging';
import {
  FLEET_DETAILS,
  type FleetAttention,
  type FleetDetail,
  type FleetFocus,
  type FleetGroup,
  type FleetRow,
  type FleetSlot,
  type FleetSummary,
} from '../../utils/printerFleet';
import { Printer3DIcon } from '../icons/Printer3DIcon';
import type { PrinterSettingsTab } from '../printerSetup/PrinterSettingsWorkspace';
import { spoolGroupName } from '../../utils/spoolCatalogNames';

// One grid for the heading and every row, so the columns line up.
const COLUMNS = 'lg:grid-cols-[minmax(0,1.2fr)_minmax(0,0.9fr)_minmax(0,1.3fr)_minmax(0,15rem)]';

const FOCUS_ORDER: Array<Exclude<FleetFocus, 'all'>> = ['printing', 'idle', 'silent', 'unset', 'attention'];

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
  printing: 'bg-purple-400',
  idle: 'bg-emerald-400',
  silent: 'bg-white/30',
  manual: 'bg-white/30',
  unset: 'bg-transparent',
};

/**
 * The slot tag: slot number, the filament's own colour, grams left. It is the
 * one coloured thing in a row and looks the same wherever a slot is shown.
 */
function SlotTag({ item, locale }: { item: FleetSlot; locale: string }) {
  const { t } = useTranslation();
  const fullName = materialSlotLabel(item.slot, item.system.provider, t);
  const name = materialSlotShortLabel(item.slot, item.system.slots, item.system.provider, t);
  const base = 'inline-flex h-6 max-w-full items-center gap-1.5 rounded-md border px-2 font-mono text-xs tabular-nums';
  if (item.spoolId == null) {
    return (
      <span
        className={`${base} border-dashed ${item.feeding ? 'border-amber-400/50 text-amber-200' : 'border-white/15 text-white/45'}`}
        title={fullName}
      >
        {name}
        <span className="font-sans">{t('myPrinters.fleet.slot.empty')}</span>
      </span>
    );
  }
  const spool = item.spool;
  const color = normalizeColorHex(spool?.filament?.color_hex);
  return (
    <span
      className={`${base} ${item.low ? 'border-amber-400/50 text-amber-200' : 'border-white/15 text-white/90'}`}
      title={[
        fullName,
        spool ? spoolGroupName(spool, t('workshop.spoolUnnamed', { id: spool.id })) : null,
        spool?.filament?.material_type,
      ]
        .filter(Boolean)
        .join(' · ')}
    >
      {name}
      <span
        aria-hidden
        className="h-2.5 w-2.5 shrink-0 rounded-full border border-white/25"
        style={{ backgroundColor: color ?? 'transparent' }}
      />
      {spool == null ? (
        <span className="font-sans">{t('myPrinters.fleet.slot.unknown')}</span>
      ) : (
        <>
          {spool.filament?.material_type && (
            <span className="truncate font-sans">{spool.filament.material_type}</span>
          )}
        <span className="shrink-0">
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
            hint: usageIssueText(
              row.lastJob?.usage_issues?.[0] ?? { reason: item.reason, slot_index: null },
              row.printer,
              t,
              locale,
            ),
          }
        : row.lastJob?.outcome_unknown
        ? {
            text: t('myPrinters.fleet.attention.outcomeUnknown'),
            hint: t('printJobs.outcomeUnknownHint'),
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
    case 'spoolman_disconnected':
      return {
        text: t('myPrinters.fleet.attention.spoolmanDisconnected'),
        hint: t('myPrinters.fleet.attention.spoolmanDisconnectedHint'),
      };
  }
}

const ATTENTION_TARGET: Record<FleetAttention['kind'], PrinterSettingsTab | 'history'> = {
  print_failed: 'history',
  link_action: 'connection',
  lost_while_printing: 'connection',
  usage_not_counted: 'history',
  spoolman_disconnected: 'accounting',
  printing_without_spool: 'feed',
  low_filament: 'feed',
};

interface PrinterFleetListProps {
  /** Rows to show: the search of the page has already been applied. */
  rows: FleetRow[];
  /** Counts over every printer, whatever the search says. */
  summary: FleetSummary;
  focus: FleetFocus;
  onFocus: (focus: FleetFocus) => void;
  /** More printers are still arriving, so the counts are not final. */
  loadingRest?: boolean;
  shown: ReadonlySet<FleetDetail>;
  onToggleDetail: (detail: FleetDetail) => void;
  now: number;
  onOpenPrinter: (printer: PhysicalPrinter, tab: PrinterSettingsTab) => void;
  /** Connect a printer that has never been connected. */
  onConnectPrinter: (printer: PhysicalPrinter) => void;
  onOpenHistory: (printer: PhysicalPrinter) => void;
  /** The quiet second line under the name: the model and how the printer is fed. */
  subtitle?: (printer: PhysicalPrinter) => string;
  /** How many Orca configurations the printer has; they open under its row. */
  configurationCount?: (printer: PhysicalPrinter) => number;
  renderConfigurations?: (printer: PhysicalPrinter) => ReactNode;
  /** Extra icon buttons at the end of a row. */
  renderActions?: (printer: PhysicalPrinter) => ReactNode;
}

/**
 * The person's printers as one list: who prints, who is free, who is silent,
 * what sits in the slots and where filament accounting needs a hand.
 * It shows and opens; it never controls a printer.
 */
export function PrinterFleetList({
  rows,
  summary,
  focus,
  onFocus,
  loadingRest = false,
  shown,
  onToggleDetail,
  now,
  onOpenPrinter,
  onConnectPrinter,
  onOpenHistory,
  subtitle,
  configurationCount,
  renderConfigurations,
  renderActions,
}: PrinterFleetListProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const [choosing, setChoosing] = useState(false);
  const [openConfigurations, setOpenConfigurations] = useState<ReadonlySet<number>>(() => new Set());

  const visible = rows.filter((row) =>
    focus === 'all' ? true : focus === 'attention' ? row.attention.length > 0 : row.group === focus,
  );
  const counts: Record<Exclude<FleetFocus, 'all'>, number> = {
    printing: summary.printing,
    idle: summary.idle,
    silent: summary.silent,
    unset: summary.unset,
    attention: summary.attention,
  };
  const chip = 'rounded-lg border px-2.5 py-1 text-xs transition-colors';
  const quietButton =
    'flex h-7 items-center gap-1 rounded-lg px-1.5 text-xs text-white/65 transition-colors hover:bg-white/10 hover:text-white';

  return (
    <section className="space-y-3" aria-label={t('myPrinters.fleet.listLabel')}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t('myPrinters.fleet.filterLabel')}>
          <button
            type="button"
            aria-pressed={focus === 'all'}
            onClick={() => onFocus('all')}
            className={`${chip} ${focus === 'all' ? 'border-white/30 bg-white/10 text-white' : 'border-white/10 text-white/65 hover:text-white'}`}
          >
            {t('myPrinters.fleet.summary.all')} <span className="font-mono tabular-nums">{summary.total}</span>
          </button>
          {FOCUS_ORDER.filter((key) => counts[key] > 0 || focus === key).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={focus === key}
              onClick={() => onFocus(focus === key ? 'all' : key)}
              className={`${chip} ${
                focus === key
                  ? 'border-white/30 bg-white/10 text-white'
                  : key === 'attention'
                    ? 'border-amber-400/30 text-amber-200 hover:border-amber-400/50'
                    : 'border-white/10 text-white/65 hover:text-white'
              }`}
            >
              {t(`myPrinters.fleet.summary.${key}`)}{' '}
              <span className="font-mono tabular-nums">{counts[key]}</span>
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-expanded={choosing}
          onClick={() => setChoosing((current) => !current)}
          className={`${quietButton} ${choosing ? 'bg-white/10 text-white' : ''}`}
        >
          <SlidersHorizontal className="h-4 w-4" />
          {t('myPrinters.fleet.details.button')}
        </button>
      </div>
      {choosing && (
        <div className="flex flex-wrap gap-1.5" role="group" aria-label={t('myPrinters.fleet.details.button')}>
          {FLEET_DETAILS.map((detail) => (
            <button
              key={detail}
              type="button"
              aria-pressed={shown.has(detail)}
              onClick={() => onToggleDetail(detail)}
              className={`inline-flex items-center gap-1.5 ${chip} ${
                shown.has(detail)
                  ? 'border-white/30 bg-white/10 text-white'
                  : 'border-white/10 text-white/65 hover:text-white'
              }`}
            >
              {shown.has(detail) && <Check className="h-3 w-3" />}
              {t(`myPrinters.fleet.details.${detail}`)}
            </button>
          ))}
        </div>
      )}

      {visible.length === 0 ? (
        <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-6 text-center">
          <p className="text-sm text-white/65">{t('myPrinters.fleet.emptyFocus')}</p>
          {focus !== 'all' && (
            <button
              type="button"
              onClick={() => onFocus('all')}
              className="mt-3 rounded-lg border border-white/15 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-white/10"
            >
              {t('myPrinters.fleet.showAll')}
            </button>
          )}
        </div>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-white/10 bg-white/[0.03]">
          <div
            className={`hidden border-b border-white/10 px-4 py-2 text-xs text-white/45 lg:grid lg:gap-4 ${COLUMNS}`}
            aria-hidden
          >
            <span>{t('myPrinters.fleet.columns.printer')}</span>
            <span>{t('myPrinters.fleet.columns.state')}</span>
            <span>{t('myPrinters.fleet.columns.slots')}</span>
            <span />
          </div>
        <ul className="divide-y divide-white/10">
          {visible.map((row) => {
            const { printer, live, lastJob } = row;
            const busy = row.group === 'printing';
            const stateLabel =
              row.group === 'unset'
                ? t('myPrinters.fleet.unset')
                : live
                  ? live.state === 'unknown'
                    ? t('deviceLink.active')
                    : t(`presetSlots.bambu.state.${live.state}`, { defaultValue: live.state })
                  : row.group === 'manual'
                    ? t('myPrinters.fleet.manual')
                    : t(`deviceLink.${row.group === 'idle' ? 'active' : row.link}`);
            const facts = live
              ? [
                  shown.has('time') && busy && live.remaining_seconds != null
                    ? durationLabel(live.remaining_seconds, t)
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
            // Empty slots are a number, not a row of tags: only a slot the
            // printer is feeding from without a spool gets a tag of its own.
            const shownSlots = row.slots.filter(
              (item) => item.spoolId != null || (busy && item.feeding),
            );
            const emptySlots = row.slots.filter(
              (item) => item.spoolId == null && item.slot.kind === 'slot' && !(busy && item.feeding),
            ).length;
            const jobWeight = lastJob
              ? lastJob.confirmed_consumption_g + lastJob.estimated_consumption_g
              : 0;
            const configurations = configurationCount?.(printer) ?? 0;
            const configurationsOpen = openConfigurations.has(printer.id);
            const second = subtitle?.(printer);

            return (
              <li key={printer.id} className="px-4 py-3">
                <div className={`flex flex-col gap-2 lg:grid lg:items-center lg:gap-4 ${COLUMNS}`}>
                  <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 lg:contents">
                    <div className="flex min-w-0 flex-1 basis-56 items-center gap-2 lg:basis-auto">
                    <button
                      type="button"
                      onClick={() => onOpenPrinter(printer, 'connection')}
                      className="group flex min-w-0 items-center gap-3 text-left"
                    >
                      <span className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-white/65">
                        <Printer3DIcon size={18} />
                        <span
                          aria-hidden
                          className={`absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full ${GROUP_DOT[row.group]}`}
                        />
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium text-white group-hover:underline">
                          {printer.name}
                        </span>
                        {(second || printer.is_mine === false) && (
                          <span className="flex min-w-0 items-center gap-1.5 text-xs text-white/45">
                            {printer.is_mine === false && (
                              <span className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-full border border-purple-300/30 bg-purple-500/15 px-1.5 py-px text-[10px] font-medium text-purple-100">
                                <Users className="h-3 w-3 shrink-0" aria-hidden />
                                <span className="truncate">
                                  {t('myPrinters.fleet.sharedBy', { owner: printer.owner_name ?? '' })}
                                </span>
                              </span>
                            )}
                            {second && <span className="truncate">{second}</span>}
                          </span>
                        )}
                      </span>
                    </button>
                    {/* The way into the printer's settings sits right by its name. */}
                    <button
                      type="button"
                      onClick={() => onOpenPrinter(printer, 'connection')}
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-white/15 text-white/65 transition-colors hover:bg-white/10 hover:text-white"
                      title={t('myPrinters.fleet.configure')}
                      aria-label={t('myPrinters.fleet.configureNamed', { name: printer.name })}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    </div>
                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-1 lg:order-last">
                      {row.group === 'unset' && printer.is_mine !== false && (
                        <button
                          type="button"
                          onClick={() => onConnectPrinter(printer)}
                          className="inline-flex h-7 items-center rounded-lg border border-white/15 px-2.5 text-xs font-medium text-white transition-colors hover:bg-white/10"
                        >
                          {t('myPrinters.fleet.connect')}
                        </button>
                      )}
                      {configurations > 0 && renderConfigurations && (
                        <button
                          type="button"
                          aria-expanded={configurationsOpen}
                          onClick={() =>
                            setOpenConfigurations((current) => {
                              const next = new Set(current);
                              if (next.has(printer.id)) next.delete(printer.id);
                              else next.add(printer.id);
                              return next;
                            })
                          }
                          className={quietButton}
                        >
                          {t('profilePage.profilesCount', { count: configurations })}
                          <ChevronDown
                            className={`h-4 w-4 transition-transform ${configurationsOpen ? 'rotate-180' : ''}`}
                          />
                        </button>
                      )}
                      {renderActions?.(printer)}
                      <button
                        type="button"
                        onClick={() => onOpenHistory(printer)}
                        className="flex h-7 w-7 items-center justify-center rounded-lg text-white/65 transition-colors hover:bg-white/10 hover:text-white"
                        title={t('printJobs.open')}
                        aria-label={t('printJobs.open')}
                      >
                        <History className="h-4 w-4" />
                      </button>
                    </div>
                  </div>

                  <div className="min-w-0 text-xs text-white/65">
                    <p>
                      <span className={live?.state === 'failed' ? 'text-red-300' : busy ? 'text-white' : ''}>
                        {stateLabel}
                      </span>
                      {busy && live?.progress_percent != null && (
                        <span className="font-mono tabular-nums text-white"> {Math.round(live.progress_percent)}%</span>
                      )}
                      {facts.length > 0 && <span className="tabular-nums"> · {facts.join(' · ')}</span>}
                      {row.group === 'silent' && row.lastContactAt && (
                        <span className="text-white/45"> · {formatLastSeen(row.lastContactAt, t, locale, now)}</span>
                      )}
                    </p>
                    {busy && live?.progress_percent != null && (
                      <div
                        className="mt-1.5 h-1 w-40 max-w-full overflow-hidden rounded-full bg-white/10"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={Math.round(live.progress_percent)}
                        aria-label={printer.name}
                      >
                        <div
                          className="h-full rounded-full bg-purple-400"
                          style={{ width: `${Math.min(100, Math.max(0, live.progress_percent))}%` }}
                        />
                      </div>
                    )}
                    {busy && live?.job_name && (
                      <p className="mt-1 truncate text-white/45" title={live.job_name}>
                        {live.job_name}
                      </p>
                    )}
                  </div>

                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                    {row.group === 'unset' ? (
                      <span className="text-xs text-white/45">{t('myPrinters.fleet.unsetHint')}</span>
                    ) : (
                      <>
                        {shownSlots.map((item) => (
                          <SlotTag key={item.slot.id} item={item} locale={locale} />
                        ))}
                        {emptySlots > 0 && (
                          <span className="text-xs text-white/45">
                            {shownSlots.length === 0
                              ? t('myPrinters.fleet.slot.noneAssigned')
                              : t('myPrinters.fleet.slot.emptyCount', { count: emptySlots })}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                </div>

                {(row.attention.length > 0 || (shown.has('lastPrint') && lastJob)) && (
                  <div className="mt-2 space-y-1 text-xs lg:pl-11">
                    {row.attention.map((item) => {
                      const { text, hint } = attentionText(item, row, t, locale);
                      const target = ATTENTION_TARGET[item.kind];
                      return (
                        <button
                          key={`${item.kind}:${item.slotId ?? ''}`}
                          type="button"
                          onClick={() =>
                            target === 'history' ? onOpenHistory(printer) : onOpenPrinter(printer, target)
                          }
                          title={hint}
                          className="flex items-start gap-1.5 text-left text-amber-200 transition-colors hover:text-amber-50"
                        >
                          <AlertTriangle className="mt-px h-4 w-4 shrink-0" />
                          <span>{text}</span>
                        </button>
                      );
                    })}
                    {shown.has('lastPrint') && lastJob && (
                      <button
                        type="button"
                        onClick={() => onOpenHistory(printer)}
                        className="block max-w-full truncate text-left text-white/45 transition-colors hover:text-white"
                      >
                        {t('myPrinters.fleet.columns.lastPrint')}: <span className="text-white/65">{lastJob.title}</span>
                        {' · '}
                        {[
                          lastJob.outcome_unknown
                            ? t('printJobs.outcomeUnknown')
                            : t(`printJobs.status.${lastJob.status}`, { defaultValue: lastJob.status }),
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
                      </button>
                    )}
                  </div>
                )}

                {configurationsOpen && renderConfigurations && (
                  <div className="mt-3 space-y-1.5 lg:pl-11">{renderConfigurations(printer)}</div>
                )}
              </li>
            );
          })}
        </ul>
        </div>
      )}
      {loadingRest && (
        <p className="flex items-center gap-2 text-xs text-white/45">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('myPrinters.fleet.loadingRest')}
        </p>
      )}
    </section>
  );
}
