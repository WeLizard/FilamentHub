import { useMemo, useState } from 'react';
import { useIsFetching, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Cpu, Clock, Eraser, KeyRound, Layers, Trash2, Loader2, Wifi, WifiOff, AlertTriangle, Check, ChevronDown, Plus, Settings2 } from 'lucide-react';
import { askConfirmation } from '../../utils/confirmation';
import {
  devicesAPI,
  physicalPrintersAPI,
  presetsAPI,
  printerProfilesAPI,
} from '../../api/client';
import type {
  GateState,
  MaterialSlot,
  MaterialSystem,
  PhysicalPrinter,
  PhysicalPrinterConnector,
  UserSpool,
} from '../../api/client';
import type { Preset } from '../../types/api';
import { ConfirmDeleteModal } from '../ConfirmDeleteModal';
import { feedAdapterFor } from './adapters';
import { AddPhysicalPrinterModal } from '../AddPhysicalPrinterModal';
import { PrinterFeedEditor } from '../printerSetup/PrinterFeedEditor';
import { PrinterSetupWizard } from '../PrinterSetupWizard';
import { GateMapGrid } from './GateMapGrid';
import { ConnectionsList } from './ConnectionsList';
import { LinkInstructions } from './LinkInstructions';
import { PresetAssignModal } from './PresetAssignModal';
import { SlotTagLinkModal } from './SlotTagLinkModal';
import type { SlotTagTarget } from './slotTagBinding';
import { usePrinterSlotSpools } from '../../hooks/usePrinterSlotSpools';
import { toast } from '../Toast';
import { translateApiError } from '../../utils/translateApiError';
import {
  activeMaterialSystemConnectors,
  connectorChannel,
  connectorChannels,
  formatLastSeen,
  getDeviceLinkState,
  linkFromChannels,
  systemContactChannels,
  latestMaterialSystemContact,
  useNow,
} from '../../utils/deviceLink';
import { configuredNozzleHrc } from '../../utils/nozzleHardness';
import { useAuth } from '../../contexts/AuthContext';
import { safeStorage } from '../../utils/storage';
import { PackedCards } from '../PackedCards';
import { SearchField } from '../SearchField';
import type { ViewMode } from '../ViewModeToggle';
import { Printer3DIcon } from '../icons/Printer3DIcon';
import { usePrinterContactEvents } from '../../hooks/usePrinterContactEvents';
import { apiErrorDetail, apiErrorStatus } from '../../utils/apiErrorDetail';

interface MaterialSystemSectionProps {
  /** A card of its own, or one row of the list; both open to the same content. */
  view: ViewMode;
  spoolDisplay: 'ring' | '3d';
  open: boolean;
  onOpenChange: (open: boolean) => void;
  printer: PhysicalPrinter;
  system: MaterialSystem;
  presetsSeedMap: Record<number, Pick<Preset, 'id' | 'name' | 'extruder_temp' | 'bed_temp'>>;
  spools: UserSpool[];
  spoolCompatBaseUrl: string;
  printerProfileName?: string | null;
  nozzleHrc?: number | null;
  onGateClick: (
    gate: GateState | null,
    slot: MaterialSlot,
    printer: PhysicalPrinter,
    system: MaterialSystem,
  ) => void;
  onLinkSpool: (slot: MaterialSlot, uid: string, label: string) => void;
}

// Names we generate ourselves are placeholders, not something a person typed.
const GENERATED_SYSTEM_NAMES = new Set([
  'Material system',
  'Happy Hare',
  'Legacy material system',
  'Direct feed',
]);

function gateSource(value: string | undefined): GateState['source'] {
  if (
    value === 'hh_snapshot'
    || value === 'manual_orca'
    || value === 'web_manual'
    || value === 'provider_report'
  ) {
    return value;
  }
  return 'web_manual';
}

function materialSlotGateState(slot: MaterialSlot): GateState | null {
  const assignment = slot.assignment;
  const projection = slot.legacy_projection;
  if (!assignment && !projection) return null;
  return {
    id: projection?.gate_state_id ?? assignment!.id,
    gate_index: slot.provider_index,
    preset_id: assignment?.preset_id ?? projection?.preset_id ?? null,
    spool_id: assignment?.spool_id ?? projection?.spool_id ?? null,
    hh_material: projection?.hh_material ?? null,
    hh_color_hex: projection?.hh_color_hex ?? null,
    hh_status: projection?.hh_status ?? null,
    source: gateSource(assignment?.source ?? projection?.source),
    source_ts: assignment?.source_ts ?? projection!.source_ts,
    is_active: assignment?.active ?? projection?.is_active ?? true,
    updated_at: projection?.updated_at ?? assignment!.source_ts,
  };
}




function MaterialSystemSection({ view, spoolDisplay, open, onOpenChange, printer, system, presetsSeedMap, spools, spoolCompatBaseUrl, printerProfileName = null, nozzleHrc = null, onGateClick, onLinkSpool }: MaterialSystemSectionProps) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const adapter = feedAdapterFor(system.provider);
  const [clearing, setClearing] = useState(false);
  const [slotCountDraft, setSlotCountDraft] = useState('');
  const [editingSlots, setEditingSlots] = useState(false);
  const [savingSlotCount, setSavingSlotCount] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [issuedKey, setIssuedKey] = useState<string | null>(null);
  const [issuingKey, setIssuingKey] = useState(false);
  const [confirmReissue, setConfirmReissue] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const editFeedOnly = printer.is_mine === false && adapter.ownerOnlyConnection;
  const [recovery, setRecovery] = useState<{
    connector: PhysicalPrinterConnector; code: string; expiresAt: string;
  } | undefined>(undefined);
  const collapsed = !open;
  const isRow = view === 'list';
  const now = useNow();
  const systemConnectors = useMemo(
    () => activeMaterialSystemConnectors(printer.connectors, system.id),
    [printer.connectors, system.id],
  );
  const connectionChannels = useMemo(
    () => connectorChannels(systemConnectors),
    [systemConnectors],
  );
  const topologyAuthority = systemConnectors.find((item) => item.topology_authority) ?? null;
  // Legacy connections did not identify their material system. Keep the printer
  // fallback only when no system-specific connector exists.
  const channels = systemContactChannels(printer.contact_channels, system.id);
  const channelLink = channels.length > 0 ? linkFromChannels(channels) : null;
  const lastSeenAt = channelLink
    ? channelLink.lastContactAt
    : latestMaterialSystemContact(printer.connectors, system.id, printer.last_seen_at);
  const linkState = channelLink
    ? channelLink.state
    : getDeviceLinkState(lastSeenAt, now, adapter.contactMode, adapter.contactFreshness);
  // The open card names its sources once, in the connections line; a collapsed
  // card, or one without that line, keeps them next to the link state.
  const connectionsShown = !collapsed && channels.length > 0;
  const connectionSources = connectionChannels.map((channel) => t(`presetSlots.connectionChannel.${channel}`));
  const topologySource = topologyAuthority && connectionChannels.length > 1
    ? t(`presetSlots.connectionChannel.${connectorChannel(topologyAuthority)}`)
    : null;
  const topology = topologySource ? {
    label: t('presetSlots.topologyAuthority', { source: topologySource }),
    title: topologyAuthority?.last_topology_at
      ? t('presetSlots.topologyAuthorityWithAge', {
        source: topologySource,
        age: formatLastSeen(topologyAuthority.last_topology_at, t, i18n.language, now),
      })
      : undefined,
  } : null;
  const linkConfirmed = printer.reports_feed;
  const providerLabel = t(`presetSlots.provider.${system.provider}`, {
    defaultValue: system.provider,
  });
  const systemLabel = GENERATED_SYSTEM_NAMES.has(system.name) ? providerLabel : system.name;
  const visibleSlots = useMemo(
    () => system.slots.filter((slot) => slot.active && slot.displayed !== false),
    [system.slots],
  );
  const gates = useMemo(
    () => visibleSlots.map(materialSlotGateState).filter((gate): gate is GateState => gate !== null),
    [visibleSlots],
  );

  const handleIssueKey = async () => {
    setIssuingKey(true);
    try {
      const { api_key } = await devicesAPI.regenerateKey(printer.id);
      setIssuedKey(api_key);
      onOpenChange(true);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setIssuingKey(false);
    }
  };

  const missingPresetIds = useMemo(() => {
    const ids = new Set<number>();
    for (const gate of gates) {
      if (gate.preset_id != null && !presetsSeedMap[gate.preset_id]) {
        ids.add(gate.preset_id);
      }
    }
    return Array.from(ids).sort((a, b) => a - b);
  }, [gates, presetsSeedMap]);

  const { data: missingPresets = [] } = useQuery({
    queryKey: ['material-slot-missing-presets', system.id, missingPresetIds],
    queryFn: async () => {
      const results = await Promise.all(
        missingPresetIds.map(async (presetId) => {
          try {
            return await presetsAPI.get(presetId);
          } catch {
            return null;
          }
        }),
      );
      return results.filter((preset): preset is Preset => preset !== null);
    },
    enabled: missingPresetIds.length > 0,
    staleTime: 60_000,
  });

  const effectivePresetsMap = useMemo(() => {
    const map = { ...presetsSeedMap };
    for (const preset of missingPresets) {
      map[preset.id] = {
        id: preset.id,
        name: preset.name,
        extruder_temp: preset.extruder_temp,
        bed_temp: preset.bed_temp,
      };
    }
    return map;
  }, [missingPresets, presetsSeedMap]);

  const handleConfirmSlotCount = async (slotCount: number) => {
    setSavingSlotCount(true);
    try {
      await physicalPrintersAPI.updateSystem(printer.id, system.id, { slot_count: slotCount });
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      setSlotCountDraft('');
      setEditingSlots(false);
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setSavingSlotCount(false);
    }
  };

  const handleDeleteSystem = async () => {
    setDeleting(true);
    try {
      await physicalPrintersAPI.deleteSystem(printer.id, system.id);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
        queryClient.invalidateQueries({ queryKey: ['spools'] }),
        queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
        queryClient.invalidateQueries({ queryKey: ['devices'] }),
      ]);
      toast.success(t('presetSlots.systemDeleted'));
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setDeleting(false);
      setConfirmDelete(false);
    }
  };

  const handleClearAll = async () => {
    if (!await askConfirmation({
      message: t('presetSlots.clearAllConfirm', { name: systemLabel }),
      confirmText: t('presetSlots.clearAll'),
      variant: 'danger',
    })) return;
    setClearing(true);
    try {
      await physicalPrintersAPI.clearSystem(
        printer.id,
        system.id,
        system.slots.map((slot) => ({
          material_slot_id: slot.id,
          expected_revision: slot.assignment_revision,
          expected_spool_id: slot.assignment?.spool_id ?? null,
        })),
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
        queryClient.invalidateQueries({ queryKey: ['spools'] }),
        queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
      ]);
      toast.success(t('presetSlots.cleared'));
    } catch (err) {
      if (apiErrorStatus(err) === 409) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
          queryClient.invalidateQueries({ queryKey: ['spools'] }),
          queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
        ]);
      }
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setClearing(false);
    }
  };

  const stateBadge = (
    <span
      title={t(linkState === 'ready' ? 'deviceLink.onDemandTooltip' : 'deviceLink.tooltip')}
      className={[
        'flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium',
        adapter.topologyFromProvider && visibleSlots.length === 0
          ? 'bg-amber-500/15 text-amber-300'
          : linkState === 'active' || linkState === 'ready'
          ? 'bg-emerald-500/15 text-emerald-300'
          : linkState === 'delayed' || linkState === 'executor' || linkState === 'action'
            ? 'bg-amber-500/15 text-amber-300'
            : linkState === 'inactive'
              ? 'bg-white/10 text-purple-100/80'
              : 'bg-white/10 text-purple-100/80',
      ].join(' ')}
    >
      {linkState === 'active' ? (
        <Wifi className="h-3 w-3" />
      ) : linkState === 'ready' ? (
        <Check className="h-3 w-3" />
      ) : linkState === 'delayed' || linkState === 'executor' || linkState === 'action' ? (
        <AlertTriangle className="h-3 w-3" />
      ) : linkState === 'inactive' ? (
        <WifiOff className="h-3 w-3" />
      ) : (
        <Clock className="h-3 w-3" />
      )}
      {t(adapter.topologyFromProvider && visibleSlots.length === 0
        ? 'printerConnections.awaitingTopology'
        : !lastSeenAt && visibleSlots.length > 0 ? 'printerSetup.manualTracking' : `deviceLink.${linkState}`)}
      {(connectionsShown || isRow) && lastSeenAt && ` · ${formatLastSeen(lastSeenAt, t, i18n.language, now)}`}
    </span>
  );
  const detailPills = (
    <>
      {adapter.onboarding && visibleSlots.length > 0 ? (
        <button type="button" onClick={() => setSetupOpen(true)} title={t('printerSetup.feed.edit')}
          className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/85 hover:bg-white/15 hover:text-white">
          {t(adapter.slotCountSummaryKey ?? 'presetSlots.gates', { count: visibleSlots.length })}
        </button>
      ) : !adapter.topologyFromProvider && editingSlots ? (
        <span className="flex items-center gap-1">
          <input
            type="number"
            min={1}
            max={256}
            value={slotCountDraft}
            aria-label={t('presetSlots.slotCount.placeholder')}
            onChange={(e) => setSlotCountDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void handleConfirmSlotCount(Number(slotCountDraft)); }}
            autoFocus
            className="w-16 rounded border border-white/20 bg-black/30 px-1.5 py-0.5 text-[11px] text-white focus:border-purple-500 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => handleConfirmSlotCount(Number(slotCountDraft))}
            disabled={savingSlotCount || !Number.isInteger(Number(slotCountDraft))
              || Number(slotCountDraft) < 1 || Number(slotCountDraft) > 256}
            className="text-[11px] text-purple-300 hover:text-purple-200 disabled:opacity-40"
          >
            {savingSlotCount ? '…' : t('common.save')}
          </button>
        </span>
      ) : adapter.topologyFromProvider && visibleSlots.length > 0 ? (
        <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/85">
          {t(adapter.slotCountSummaryKey ?? 'presetSlots.gates', {
            count: visibleSlots.length,
          })}
        </span>
      ) : !adapter.topologyFromProvider ? (
        <button
          type="button"
          onClick={() => {
            setSlotCountDraft(String(visibleSlots.length));
            setEditingSlots(true);
          }}
          title={t('presetSlots.slotCount.change')}
          className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/85 transition hover:bg-white/15 hover:text-white"
        >
          {t(adapter.slotCountSummaryKey ?? 'presetSlots.gates', {
            count: visibleSlots.length,
          })}
        </button>
      ) : null}
      {!connectionsShown && !isRow && lastSeenAt && (
        <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/80">
          {formatLastSeen(lastSeenAt, t, i18n.language, now)}
        </span>
      )}
      {!connectionsShown && connectionSources.length > 0 && (
        <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/85">
          {t('presetSlots.connectionSources', { sources: connectionSources.join(' · ') })}
        </span>
      )}
      {!connectionsShown && topology && (
        <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-purple-100/80" title={topology.title}>
          {topology.label}
        </span>
      )}
    </>
  );
  const linkControls = (
    <>
      {!adapter.link ? null : (
        <div className={`flex flex-wrap items-center gap-1.5 text-[11px] text-purple-100/80 ${isRow ? '' : '@min-[38rem]:justify-center'}`}>
          <span className="flex items-center gap-1">
            {!printer.has_api_key ? (
              <>
                <AlertTriangle className="h-3 w-3 text-amber-300" />
                {t('presetSlots.link.notSet')}
              </>
            ) : !linkConfirmed ? (
              <>
                <Clock className="h-3 w-3 text-purple-200/80" />
                {t('presetSlots.link.waiting')}
              </>
            ) : (
              <>
                <Check className="h-3 w-3 text-emerald-300" />
                {t('presetSlots.link.label')}
              </>
            )}
          </span>
          {adapter.renderSettings?.({ printer, system, gates, spools, linkConfirmed })}
          <button
            type="button"
            onClick={() => (printer.has_api_key ? setConfirmReissue(true) : void handleIssueKey())}
            disabled={issuingKey}
            className="flex items-center gap-1 rounded px-1.5 py-0.5 text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
          >
            {issuingKey ? <Loader2 className="h-3 w-3 animate-spin" /> : <KeyRound className="h-3 w-3" />}
            {t(printer.has_api_key ? 'presetSlots.link.reissue' : 'presetSlots.link.issue')}
          </button>
        </div>
      )}
      {!adapter.link && adapter.renderSettings?.({ printer, system, gates, spools, linkConfirmed })}
    </>
  );
  const actions = (
    <>
      <button
        type="button"
        onClick={() => onOpenChange(collapsed)}
        aria-expanded={!collapsed}
        title={t(collapsed ? 'presetSlots.expandSystem' : 'presetSlots.collapseSystem')}
        className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-purple-100/80 transition hover:bg-white/10 hover:text-white"
      >
        <ChevronDown className={`h-3.5 w-3.5 transition-transform ${collapsed ? '' : 'rotate-180'}`} />
      </button>
      {adapter.renderActions?.({ printer, system, gates, spools, linkConfirmed })}
      <button type="button" onClick={() => setSetupOpen(true)}
        aria-label={t(editFeedOnly ? 'printerWorkspace.feed.edit' : 'printerSetup.connectionSettings')}
        className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-purple-100/80 hover:bg-white/10 hover:text-white">
        <Settings2 className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        onClick={handleClearAll}
        disabled={clearing || gates.every((g) => !g.preset_id && !g.spool_id)}
        title={t('presetSlots.clearAll')}
        className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-purple-100/80 transition hover:bg-white/10 hover:text-red-300 disabled:opacity-40"
      >
        {clearing ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Eraser className="h-3.5 w-3.5" />
        )}
      </button>
      <button
        type="button"
        onClick={() => setConfirmDelete(true)}
        disabled={deleting}
        title={t('presetSlots.deleteSystem')}
        className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-purple-100/80 transition hover:bg-white/10 hover:text-red-300 disabled:opacity-40"
      >
        {deleting ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Trash2 className="h-3.5 w-3.5" />
        )}
      </button>
    </>
  );

  const slotMap = (layout: 'grid' | 'strip') => (
    <GateMapGrid
      layout={layout}
      spoolDisplay={spoolDisplay}
      provider={system.provider}
      slots={visibleSlots}
      gates={gates}
      presets={effectivePresetsMap}
      spools={spools}
      nozzleHrc={nozzleHrc}
      onGateClick={(gate, slot) => onGateClick(gate, slot, printer, system)}
      onLinkSpool={onLinkSpool}
    />
  );

  const mappedPrinter = printerProfileName
    && !printer.name.includes(printerProfileName)
    && !printerProfileName.includes(printer.name) && (
    <p className="text-[11px] text-purple-300 mt-0.5">
      {t('presetSlots.mappedPrinter', { name: printerProfileName })}
    </p>
  );

  const toggleRow = () => onOpenChange(collapsed);
  // One line where there is room; otherwise the state and the slots go under the name.
  const rowHeader = (
    <div className={[
      collapsed ? '' : 'mb-3',
      'grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2',
      '@min-[44rem]:grid-cols-[auto_minmax(13.5rem,1fr)_minmax(0,2fr)_auto] @min-[44rem]:gap-y-0.5',
      '@min-[68rem]:grid-cols-[auto_minmax(0,19rem)_minmax(0,1fr)_auto]',
    ].join(' ')}>
      <span
        onClick={toggleRow}
        className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg bg-white/[0.06] text-white/65 @min-[44rem]:row-span-2"
      >
        <Printer3DIcon size={18} />
      </span>
      <h2
        onClick={toggleRow}
        title={printer.name}
        className="line-clamp-2 min-w-0 cursor-pointer break-words text-sm font-semibold text-white @min-[44rem]:line-clamp-1 @min-[44rem]:self-end"
      >
        {printer.name}
      </h2>
      <div className="col-span-3 row-start-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 @min-[44rem]:col-span-1 @min-[44rem]:col-start-2 @min-[44rem]:self-start">
        <span className="text-[11px] text-purple-100/80">{systemLabel}</span>
        {stateBadge}
        {collapsed && adapter.link && !printer.has_api_key && (
          <span className="flex items-center gap-1 text-[11px] text-purple-100/80">
            <AlertTriangle className="h-3 w-3 text-amber-300" />
            {t('presetSlots.link.notSet')}
          </span>
        )}
        {!collapsed && mappedPrinter}
      </div>
      <div className="col-span-3 row-start-3 flex min-w-0 flex-wrap items-center gap-1.5 empty:hidden @min-[44rem]:col-span-1 @min-[44rem]:col-start-3 @min-[44rem]:row-span-2 @min-[44rem]:row-start-1">
        {!collapsed ? <>{detailPills}{linkControls}</> : visibleSlots.length > 0 && slotMap('strip')}
      </div>
      <div className="col-start-3 row-start-1 flex items-center justify-end gap-2 @min-[44rem]:col-start-4 @min-[44rem]:row-span-2">
        {actions}
      </div>
    </div>
  );

  return (
    <div className={isRow
      ? 'min-w-0 px-4 py-2.5 @container'
      : `@container min-w-0 rounded-2xl border border-white/10 bg-white/3 px-5 pt-5 ${collapsed ? 'pb-5' : 'pb-3'}`}>
      {isRow ? rowHeader : <div className={`${collapsed ? '' : 'mb-2'} grid min-w-0 grid-cols-1 items-start gap-x-3 gap-y-2 @min-[38rem]:grid-cols-[minmax(12rem,1fr)_minmax(0,auto)_minmax(max-content,1fr)]`}>
        <div className="min-w-0 flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-purple-500/20">
            <Cpu className="h-5 w-5 text-purple-300" />
          </div>
          <div className="min-w-0">
            <h2 className="break-words text-sm font-semibold text-white @min-[38rem]:truncate" title={printer.name}>
              {printer.name}
            </h2>
            <p className="mt-0.5 text-[11px] text-purple-100/80">{systemLabel}</p>
            {mappedPrinter}
          </div>
        </div>

        <div className="row-start-2 flex min-w-0 flex-col items-start gap-1.5 @min-[38rem]:col-start-2 @min-[38rem]:row-start-1 @min-[38rem]:items-center @min-[38rem]:justify-self-center">
          <div className="flex flex-wrap items-center gap-1.5 @min-[38rem]:justify-center">
            {stateBadge}
            {detailPills}
          </div>

          {linkControls}
        </div>

        <div className="row-start-3 flex flex-wrap items-center gap-2 @min-[38rem]:col-start-3 @min-[38rem]:row-start-1 @min-[38rem]:justify-end @min-[38rem]:justify-self-end">
          {actions}
        </div>
      </div>}

      <ConfirmDeleteModal
        isOpen={confirmReissue}
        onClose={() => setConfirmReissue(false)}
        onConfirm={async () => { await handleIssueKey(); setConfirmReissue(false); }}
        isLoading={issuingKey}
        title={t('presetSlots.link.reissueTitle')}
        confirmText={t('presetSlots.link.reissue')}
        message={t('presetSlots.link.reissueConfirm')}
      />
      <ConfirmDeleteModal
        isOpen={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        onConfirm={handleDeleteSystem}
        isLoading={deleting}
        title={t('presetSlots.deleteSystem')}
        confirmText={t('presetSlots.deleteSystem')}
        message={t('presetSlots.deleteSystemConfirm', { name: systemLabel })}
      />
      {connectionsShown && <ConnectionsList printer={printer} systemId={system.id}
        sources={connectionSources} topology={topology}
        onRecovery={(recovery) => setRecovery(recovery)} />}
      {setupOpen && (editFeedOnly
        ? <PrinterFeedEditor printer={printer} system={system} onClose={() => setSetupOpen(false)} />
        : <PrinterSetupWizard physicalPrinter={printer} onClose={() => setSetupOpen(false)} />
      )}

      {!collapsed && adapter.renderSetup?.({ printer, system, gates, spools, linkConfirmed, recovery,
        onRecoveryConsumed: (connectorId, code) => setRecovery((current) => (
          current?.connector.id === connectorId && current.code === code ? undefined : current
        )) })}

      {!collapsed && issuedKey && adapter.link && !linkConfirmed && (
        <div className="mb-4 rounded-xl border border-white/10 bg-white/5 p-4">
          <LinkInstructions
            link={adapter.link}
            baseUrl={spoolCompatBaseUrl}
            apiKey={issuedKey}
            onClose={() => setIssuedKey(null)}
          />
        </div>
      )}

      {!collapsed && !adapter.topologyFromProvider && !adapter.onboarding
        && system.declared_slot_count == null
        && visibleSlots.length > 0 && (
        <div className="mb-4 rounded-xl border border-white/10 bg-white/5 p-4">
          <p className="text-sm text-white">
            {t('presetSlots.slotCount.question', { count: visibleSlots.length })}
          </p>
          <p className="mt-1 text-xs text-gray-400">{t('presetSlots.slotCount.hint')}</p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleConfirmSlotCount(visibleSlots.length)}
              disabled={savingSlotCount}
              className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-purple-500 disabled:opacity-50"
            >
              {savingSlotCount && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t('presetSlots.slotCount.confirm')}
            </button>
            <input
              type="number"
              min={1}
              max={256}
              value={slotCountDraft}
              onChange={(e) => setSlotCountDraft(e.target.value)}
              placeholder={t('presetSlots.slotCount.placeholder')}
              className="w-28 rounded-lg border border-white/15 bg-black/30 px-2 py-1.5 text-xs text-white placeholder-gray-600 focus:border-purple-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => handleConfirmSlotCount(Number(slotCountDraft))}
              disabled={
                savingSlotCount
                || !Number.isInteger(Number(slotCountDraft))
                || Number(slotCountDraft) < 1
                || Number(slotCountDraft) > 256
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs text-gray-200 transition hover:bg-white/10 disabled:opacity-40"
            >
              {t('presetSlots.slotCount.save')}
            </button>
          </div>
        </div>
      )}

      {!collapsed && slotMap('grid')}
    </div>
  );
}

/** A new spool wanted for one slot, described by what the printer sees in it. */
export interface SlotSpoolRequest {
  search: string;
  targetKey: string;
  slotId: number;
  tag?: SlotTagTarget;
}

// A list longer than this is searched by name rather than looked through.
const SEARCH_FROM = 5;
// Rows shown at once: the spools below the list stay within reach.
const ROWS_AT_ONCE = 8;

interface PresetSlotsPanelProps {
  compact?: boolean;
  view?: ViewMode;
  cardLayout?: 'packed' | 'flow';
  spools?: UserSpool[];
  printerProfiles?: Array<{ id: number; name: string }>;
  onCreateSpoolForSlot?: (request: SlotSpoolRequest) => void;
}

export function PresetSlotsPanel({
  compact = false,
  view = 'grid',
  cardLayout = 'packed',
  spools: externalSpools,
  printerProfiles,
  onCreateSpoolForSlot,
}: PresetSlotsPanelProps) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  usePrinterContactEvents(user?.id);

  const [modalState, setModalState] = useState<{
    open: boolean;
    gate: GateState | null;
    slot: MaterialSlot | null;
    printer: PhysicalPrinter | null;
    system: MaterialSystem | null;
  }>({ open: false, gate: null, slot: null, printer: null, system: null });
  const [tagLink, setTagLink] = useState<{
    target: SlotTagTarget;
    search: string;
    slotLabel: string;
  } | null>(null);
  const [addingSystem, setAddingSystem] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [allRowsShown, setAllRowsShown] = useState(false);
  const [openRows, setOpenRows] = useState<ReadonlySet<number>>(() => new Set());
  const [foldedCards, setFoldedCards] = useState<Record<number, boolean>>({});
  const foldedStorageKey = (systemId: number) =>
    `filamenthub:material-system:collapsed:${user?.id ?? 'anonymous'}:${systemId}`;
  const isFolded = (systemId: number) =>
    foldedCards[systemId] ?? safeStorage.get(foldedStorageKey(systemId)) === '1';

  const { data: physicalPrinters = [], isLoading: loadingPrinters } = useQuery({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    staleTime: 10_000,
    refetchOnWindowFocus: true,
  });


  const { data: presetsPage } = useQuery({
    queryKey: ['presets', { page: 1, size: 100, userId: user?.id }],
    queryFn: () => presetsAPI.list({ page: 1, size: 100, user_id: user?.id }),
    staleTime: 60_000,
    enabled: physicalPrinters.length > 0 && !!user,
  });

  // Everything the cards show for the first time: refreshes of known data do not count.
  const loadingCards = useIsFetching({ predicate: (query) => query.state.status === 'pending' }) > 0;

  // Shown in the slots; the choice lists below stay the person's own shelf.
  const { spools, slotSpools } = usePrinterSlotSpools(physicalPrinters, {
    ownSpools: externalSpools,
  });

  const { data: ownedProfiles } = useQuery({
    queryKey: ['printer-profiles', 'all-owned', user?.id],
    queryFn: ({ signal }) => printerProfilesAPI.listAllOwned(user!.id, signal),
    enabled: !!user && physicalPrinters.length > 0,
  });

  const nozzleHrcByPrinterId = useMemo(() => {
    const settingsByProfileId = new Map<number, Record<string, unknown>>();
    for (const profile of ownedProfiles ?? []) {
      settingsByProfileId.set(profile.id, profile.orcaslicer_settings ?? {});
    }

    const map = new Map<number, number | null>();
    for (const printer of physicalPrinters) {
      const known = printer.printer_profile_ids
        .map((profileId) => configuredNozzleHrc(settingsByProfileId.get(profileId)))
        .filter((hrc): hrc is number => hrc != null);
      map.set(printer.id, known.length > 0 ? Math.max(...known) : null);
    }
    return map;
  }, [ownedProfiles, physicalPrinters]);

  const printerProfileNameById = useMemo(() => {
    const map = new Map<number, string>();
    for (const profile of ownedProfiles ?? []) {
      map.set(profile.id, profile.name);
    }
    for (const profile of printerProfiles ?? []) {
      map.set(profile.id, profile.name);
    }
    return map;
  }, [ownedProfiles, printerProfiles]);

  const materialSections = useMemo(
    () => physicalPrinters.flatMap((printer) =>
      printer.material_systems
        .filter((system) => system.active)
        .map((system) => ({ printer, system })),
    ),
    [physicalPrinters],
  );

  const presetsMap: Record<number, Pick<Preset, 'id' | 'name' | 'extruder_temp' | 'bed_temp'>> = {};
  (presetsPage?.items ?? []).forEach((preset) => {
    presetsMap[preset.id] = preset;
  });

  const spoolCompatBaseUrl = useMemo(() => {
    if (typeof window === 'undefined' || !window.location?.origin) {
      return 'https://filamenthub.ru/api/v1/spool_compat';
    }
    return `${window.location.origin}/api/v1/spool_compat`;
  }, []);

  const handleSystemAdded = () => {
    setAddingSystem(false);
    void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    void queryClient.invalidateQueries({ queryKey: ['devices'] });
  };

  const handleGateClick = (
    gate: GateState | null,
    slot: MaterialSlot,
    printer: PhysicalPrinter,
    system: MaterialSystem,
  ) => {
    setModalState({ open: true, gate, slot, printer, system });
  };

  if (loadingPrinters) {
    return (
      <div className="flex items-center justify-center py-10">
        <Loader2 className="h-8 w-8 animate-spin text-purple-400" />
      </div>
    );
  }

  const addButton = (
    <button
      type="button"
      onClick={() => setAddingSystem(true)}
      disabled={addingSystem}
      className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-1.5 text-sm font-medium text-white transition hover:bg-purple-500 disabled:opacity-50"
    >
      <Plus className="h-4 w-4" />
      {t('printerSetup.title')}
    </button>
  );

  if (materialSections.length === 0 && !addingSystem) {
    return (
      <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 py-12 text-center">
        <Layers className="mb-4 h-12 w-12 text-gray-600" />
        <h2 className="mb-2 text-lg font-semibold text-white">{t('presetSlots.noSystems')}</h2>
        <p className="mb-4 max-w-sm text-sm text-gray-500">{t('presetSlots.noSystemsDesc')}</p>
        {addButton}
      </div>
    );
  }

  const query = searchQuery.trim().toLowerCase();
  const found = query
    ? materialSections.filter(({ printer, system }) =>
        [printer.name, system.name].some((name) => name.toLowerCase().includes(query)))
    : materialSections;
  const rows = allRowsShown || query ? found : found.slice(0, ROWS_AT_ONCE);

  const renderSystem = (
    { printer, system }: (typeof materialSections)[number],
    open: boolean,
    onOpenChange: (open: boolean) => void,
  ) => (
    <MaterialSystemSection
      key={system.id}
      view={view}
      spoolDisplay={cardLayout === 'flow' ? 'ring' : '3d'}
      open={open}
      onOpenChange={onOpenChange}
      printer={printer}
      system={system}
      presetsSeedMap={presetsMap}
      spools={slotSpools}
      spoolCompatBaseUrl={spoolCompatBaseUrl}
      printerProfileName={printer.printer_profile_ids
        .map((profileId) => printerProfileNameById.get(profileId))
        .filter((name): name is string => name != null)
        .join(', ') || null}
      nozzleHrc={nozzleHrcByPrinterId.get(printer.id) ?? null}
      onGateClick={handleGateClick}
      onLinkSpool={(slot, uid, label) => setTagLink({
        target: { printerId: printer.id, materialSystemId: system.id, slotId: slot.id, uid },
        slotLabel: `${printer.name} · ${label}`,
        search: slot.observation?.material ?? '',
      })}
    />
  );

  const cards = view === 'grid' ? found.map((section) => {
    const { system } = section;
    const slotCount = system.slots.filter((slot) => slot.active && slot.displayed !== false).length;
    const slotColumns = Math.min(Math.max(slotCount, 1), 9);
    const folded = isFolded(system.id);
    return {
      id: system.id,
      // Every slot keeps the width at which its texts are shown.
      minWidthRem: Math.max(20, slotColumns * 6 + (slotColumns - 1) * 0.375 + 2.625),
      folded,
      slotColumns,
      content: renderSystem(section, !folded, (open) => {
        safeStorage.set(foldedStorageKey(system.id), open ? '0' : '1');
        setFoldedCards((current) => ({ ...current, [system.id]: !open }));
      }),
    };
  }) : [];

  return (
    <>
      <div className={compact ? 'space-y-4' : 'space-y-6'}>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {materialSections.length >= SEARCH_FROM && (
            <SearchField
              value={searchQuery}
              onChange={setSearchQuery}
              placeholder={t('myPrinters.fleet.search')}
              label={t('myPrinters.cards.search')}
            />
          )}
          {addButton}
        </div>
        {addingSystem && (
          <AddPhysicalPrinterModal isOpen onClose={handleSystemAdded}
            printerProfiles={Array.from(printerProfileNameById, ([id, name]) => ({ id, name }))} />
        )}
        {found.length === 0 && query ? (
          <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-6 text-center">
            <p className="text-sm font-medium text-white">{t('myPrinters.cards.notFoundTitle')}</p>
            <button
              type="button"
              onClick={() => setSearchQuery('')}
              className="mt-3 rounded-lg border border-white/15 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-white/10"
            >
              {t('myPrinters.fleet.showAll')}
            </button>
          </div>
        ) : view === 'list' ? (
          <div className="divide-y divide-white/10 overflow-hidden rounded-2xl border border-white/10 bg-white/3">
            {rows.map((section) => renderSystem(section, openRows.has(section.system.id), (open) => {
              setOpenRows((current) => {
                const next = new Set(current);
                if (open) next.add(section.system.id);
                else next.delete(section.system.id);
                return next;
              });
            }))}
            {rows.length < found.length && (
              <button
                type="button"
                onClick={() => setAllRowsShown(true)}
                className="block w-full px-4 py-2.5 text-center text-sm text-purple-100/80 transition hover:bg-white/5 hover:text-white"
              >
                {t('myPrinters.fleet.showAll')} · {found.length}
              </button>
            )}
          </div>
        ) : cardLayout === 'flow' ? (
          <div className="flex flex-wrap items-start justify-center gap-4">
            {cards.map(({ id, content, minWidthRem, slotColumns }) => (
              <div
                key={id}
                className="min-w-[min(100%,20rem)]"
                style={{ flexBasis: `${minWidthRem}rem`, flexGrow: Math.max(slotColumns, 2) }}
              >
                {content}
              </div>
            ))}
          </div>
        ) : (
          <PackedCards loading={loadingCards} cards={cards} />
        )}
      </div>

      {tagLink && (
        <SlotTagLinkModal
          target={tagLink.target}
          spools={spools}
          slotLabel={tagLink.slotLabel}
          onClose={() => setTagLink(null)}
          onCreate={onCreateSpoolForSlot && (() => {
            const { target, search } = tagLink;
            setTagLink(null);
            onCreateSpoolForSlot({
              search,
              targetKey: `${target.printerId}:${target.materialSystemId}`,
              slotId: target.slotId,
              tag: target,
            });
          })}
        />
      )}

      {modalState.printer && modalState.system && modalState.slot && (
        <PresetAssignModal
          isOpen={modalState.open}
          gateIndex={modalState.slot.provider_index}
          gate={modalState.gate}
          slotKind={modalState.slot.kind}
          slotLabel={modalState.slot.label}
          slotObservation={modalState.slot.observation}
          sourceConflict={modalState.slot.source_conflict}
          physicalPrinterId={modalState.printer.id}
          materialSystemId={modalState.system.id}
          materialSlotId={modalState.slot.id}
          assignmentRevision={modalState.slot.assignment_revision}
          expectedSpoolId={modalState.slot.assignment?.spool_id
            ?? modalState.slot.legacy_projection?.spool_id
            ?? null}
          deviceName={modalState.printer.name}
          systemName={modalState.system.name}
          provider={modalState.system.provider}
          spools={spools}
          onClose={() => setModalState((s) => ({ ...s, open: false }))}
          onAssigned={() => setModalState((s) => ({ ...s, open: false }))}
          onCreateSpool={onCreateSpoolForSlot && ((search) => {
            const { printer, system, slot } = modalState;
            setModalState((s) => ({ ...s, open: false }));
            if (printer && system && slot) {
              onCreateSpoolForSlot({
                search,
                targetKey: `${printer.id}:${system.id}`,
                slotId: slot.id,
              });
            }
          })}
        />
      )}
    </>
  );
}
