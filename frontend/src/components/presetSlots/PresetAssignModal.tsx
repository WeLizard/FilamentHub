import { useId, useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Search, X, Loader2, CheckCircle2, Trash2, Package, Copy, Check, AlertTriangle, Plus } from 'lucide-react';
import { presetsAPI, savedPresetsAPI } from '../../api/client';
import type {
  GateState,
  MaterialSlotObservation,
  MaterialSlotSourceConflict,
  UserSpool,
} from '../../api/client';
import { useAuth } from '../../contexts/AuthContext';
import { toast } from '../Toast';
import { translateApiError } from '../../utils/translateApiError';
import { getSpoolCurrentLocation, getSpoolLastLocation } from '../../utils/spoolLocation';
import { ModalOverlay } from '../ModalOverlay';
import { isUnidentifiedHHFilament, markHHGateEmptyCommand } from '../../utils/hhGateState';
import { useDebounce } from '../../hooks/useDebounce';
import { MATERIAL_SLOT_OBSERVATION_FRESH_MS, materialSlotLabel } from '../../utils/materialSlotComparison';
import {
  ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
  assignmentDeliveryNotice,
  assignMaterialSlot,
} from './assignmentDelivery';
import {
  formatLastSeen,
  formatLocalizedList,
  observationSource,
  useNow,
} from '../../utils/deviceLink';
import { apiErrorDetail, apiErrorStatus } from '../../utils/apiErrorDetail';
import { ShownName } from '../ShownName';

interface PresetAssignModalProps {
  isOpen: boolean;
  gateIndex: number;
  gate: GateState | null;
  slotKind?: string;
  slotLabel?: string | null;
  slotObservation?: MaterialSlotObservation | null;
  sourceConflict?: MaterialSlotSourceConflict | null;
  physicalPrinterId: number;
  materialSystemId: number;
  materialSlotId: number;
  assignmentRevision: number;
  expectedSpoolId: number | null;
  deviceName: string;
  systemName: string;
  provider: string;
  /** User's spools from "Мои филаменты" */
  spools: UserSpool[];
  onClose: () => void;
  onAssigned: () => void;
  /** Start a new spool from the material the printer reports in this slot. */
  onCreateSpool?: (search: string) => void;
}

export function PresetAssignModal({
  isOpen,
  gateIndex,
  gate,
  slotKind = 'slot',
  slotLabel = null,
  slotObservation = null,
  sourceConflict = null,
  physicalPrinterId,
  materialSystemId,
  materialSlotId,
  assignmentRevision,
  expectedSpoolId,
  deviceName,
  systemName,
  provider,
  spools,
  onClose,
  onAssigned,
  onCreateSpool,
}: PresetAssignModalProps) {
  const dialogTitleId = useId();
  const { t, i18n } = useTranslation();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const slotDisplayLabel = materialSlotLabel(
    { kind: slotKind, label: slotLabel, provider_index: gateIndex }, provider, t,
  );

  const [search, setSearch] = useState('');
  const debouncedSearch = useDebounce(search, 300);
  const [selectedPresetId, setSelectedPresetId] = useState<number | null>(gate?.preset_id ?? null);
  const [selectedSpoolId, setSelectedSpoolId] = useState<number | null>(gate?.spool_id ?? null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [spoolSearch, setSpoolSearch] = useState('');
  const [emptyCommandCopied, setEmptyCommandCopied] = useState(false);
  // When a spool is chosen, the preset list is scoped to its filament to cut
  // the noise of the whole catalog; this opts back into the global search.
  const [showAllPresets, setShowAllPresets] = useState(false);
  const now = useNow();

  const searchRef = useRef<HTMLInputElement>(null);

  const [draftContext, setDraftContext] = useState({ isOpen, gate });
  if (draftContext.isOpen !== isOpen || draftContext.gate !== gate) {
    setDraftContext({ isOpen, gate });
    if (isOpen) {
      setSelectedPresetId(gate?.preset_id ?? null);
      setSelectedSpoolId(gate?.spool_id ?? null);
      setSearch('');
      setSpoolSearch('');
      setEmptyCommandCopied(false);
      setShowAllPresets(false);
    }
  }

  // Focus search on open
  useEffect(() => {
    if (isOpen) setTimeout(() => searchRef.current?.focus(), 80);
  }, [isOpen]);

  // Filament of the selected spool scopes the preset list. Within that scope
  // the default is the user's own library for the filament (saved + created);
  // "show all" opens the whole catalog for the same filament.
  const selectedSpool =
    selectedSpoolId != null ? spools.find((s) => s.id === selectedSpoolId) ?? null : null;
  const selectedSpoolFilamentName = selectedSpool?.filament
    ? [selectedSpool.filament.brand_name, selectedSpool.filament.name].filter(Boolean).join(' ')
    : null;
  const spoolFilamentId = selectedSpool?.filament?.id ?? null;

  // The user's saved library — reuses the app-wide cache key so no extra fetch.
  const { data: savedPresets } = useQuery({
    queryKey: ['saved-presets', user?.id],
    queryFn: ({ signal }) => savedPresetsAPI.list(signal),
    enabled: isOpen && !!user?.id,
    staleTime: 30_000,
  });

  const { data: presetsPage, isLoading: loadingPresets } = useQuery({
    queryKey: ['presets-for-assign', debouncedSearch, spoolFilamentId],
    queryFn: () =>
      presetsAPI.list({
        page: 1,
        size: 50,
        active_only: true,
        search: debouncedSearch || undefined,
        filament_id: spoolFilamentId ?? undefined,
      }),
    enabled: isOpen,
    staleTime: 30_000,
  });

  const catalogPresets = presetsPage?.items ?? [];
  // Library scope active when a filament is chosen and the user hasn't opted
  // into the full catalog. Own presets and saved-from-catalog both count.
  const libraryScoped = spoolFilamentId != null && !showAllPresets;
  const savedPresetIds = new Set((savedPresets?.items ?? []).map((s) => s.preset_id));
  const filtered = libraryScoped
    ? catalogPresets.filter((p) => savedPresetIds.has(p.id) || p.user_id === user?.id)
    : catalogPresets;

  // Shelf spools are the primary candidates to load; active ones can be
  // re-seated from another slot. Archived/empty spools cannot be assigned.
  const activeSpools = spools.filter(
    (s) => (s.state === 'active' || s.state === 'shelf') && s.remaining_weight_g > 0,
  );

  const handleAssign = async () => {
    if (selectedPresetId === null && selectedSpoolId === null) return;
    setIsSubmitting(true);
    try {
      const outcome = await assignMaterialSlot(physicalPrinterId, materialSystemId, materialSlotId, {
        expected_revision: assignmentRevision,
        expected_spool_id: expectedSpoolId,
        preset_id: selectedPresetId,
        spool_id: selectedSpoolId,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
        queryClient.invalidateQueries({ queryKey: ['spools'] }),
        queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
      ]);
      const notice = assignmentDeliveryNotice(outcome);
      if (notice) {
        toast[notice.tone](t(notice.key), undefined, ASSIGNMENT_DELIVERY_FEEDBACK_KEY);
      } else {
        toast.success(
          t('presetSlots.modal.assigned', { gate: slotDisplayLabel }),
          undefined,
          ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
        );
      }
      onAssigned();
    } catch (err) {
      if (apiErrorStatus(err) === 409) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
          queryClient.invalidateQueries({ queryKey: ['spools'] }),
          queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
        ]);
        onClose();
      }
      toast.error(
        translateApiError(t, apiErrorDetail(err), t('common.error')),
        undefined,
        ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleClear = async () => {
    setIsSubmitting(true);
    try {
      const outcome = await assignMaterialSlot(physicalPrinterId, materialSystemId, materialSlotId, {
        expected_revision: assignmentRevision,
        expected_spool_id: expectedSpoolId,
        preset_id: null,
        spool_id: null,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
        queryClient.invalidateQueries({ queryKey: ['spools'] }),
        queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
      ]);
      const notice = assignmentDeliveryNotice(outcome);
      if (notice) {
        toast[notice.tone](t(notice.key), undefined, ASSIGNMENT_DELIVERY_FEEDBACK_KEY);
      } else {
        toast.success(
          t('presetSlots.modal.assigned', { gate: slotDisplayLabel }),
          undefined,
          ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
        );
      }
      onAssigned();
    } catch (err) {
      if (apiErrorStatus(err) === 409) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
          queryClient.invalidateQueries({ queryKey: ['spools'] }),
          queryClient.invalidateQueries({ queryKey: ['user-spools'] }),
        ]);
        onClose();
      }
      toast.error(
        translateApiError(t, apiErrorDetail(err), t('common.error')),
        undefined,
        ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const unidentifiedFilament = provider === 'happy_hare' && isUnidentifiedHHFilament(gate);
  const emptyGateCommand = markHHGateEmptyCommand(gateIndex);

  const handleCopyEmptyCommand = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(emptyGateCommand);
      } else {
        const textarea = document.createElement('textarea');
        textarea.value = emptyGateCommand;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.focus();
        textarea.select();
        document.execCommand('copy');
        textarea.remove();
      }
      setEmptyCommandCopied(true);
      window.setTimeout(() => setEmptyCommandCopied(false), 1800);
    } catch {
      toast.error(t('common.error'));
    }
  };

  if (!isOpen) return null;

  const observedColor = slotObservation?.color_hex ?? gate?.hh_color_hex;
  const colorHex = observedColor ? `#${observedColor.replace(/^#/, '')}` : null;
  const providerLabel = slotObservation
    ? t(`presetSlots.observationSource.${observationSource(slotObservation.source)}`)
    : t(`presetSlots.provider.${provider}`, { defaultValue: provider });
  const observationAge = slotObservation
    ? formatLastSeen(slotObservation.received_at, t, i18n.language, now)
    : null;
  const bypassStatus = slotKind !== 'bypass' || slotObservation == null
    ? null
    : slotObservation.active_feed
      ? slotObservation.present === true
        ? t('presetSlots.route.bypassSelectedLoaded')
        : slotObservation.present === false
          ? t('presetSlots.route.bypassSelectedEmpty')
          : t('presetSlots.route.bypassSelected')
      : t('presetSlots.route.bypassIdle');
  const observedStatus = slotObservation?.present === false || gate?.hh_status === 0
    ? t('presetSlots.hhStatus.empty')
    : slotObservation?.present === true || gate?.hh_status === 1 || gate?.hh_status === 2
      ? t('presetSlots.hhStatus.loaded')
        : t('presetSlots.hhStatus.unknown');
  const observedMaterial = slotObservation?.material ?? gate?.hh_material;
  const observedLoaded = slotObservation?.present === true
    || gate?.hh_status === 1
    || gate?.hh_status === 2;
  const observedDescription = bypassStatus ?? (observedLoaded
    ? observedMaterial ?? observedStatus
    : [observedMaterial, observedStatus].filter(Boolean).join(' · '));
  const hasProviderObservation = slotObservation != null
    || gate?.hh_status != null
    || gate?.hh_material != null
    || colorHex != null;
  const hasExistingAssignment = !!(gate?.preset_id || gate?.spool_id);
  const currentSpool = expectedSpoolId == null
    ? null
    : spools.find((spool) => spool.id === expectedSpoolId) ?? null;
  const currentSpoolLabel = currentSpool?.filament
    ? [currentSpool.filament.brand_name, currentSpool.filament.name]
        .filter(Boolean)
        .join(' ')
    : expectedSpoolId == null
      ? null
      : `#${expectedSpoolId}`;
  const replacesCurrentSpool = expectedSpoolId != null
    && selectedSpoolId !== expectedSpoolId;
  const canSave = selectedPresetId !== null || selectedSpoolId !== null;

  return (
    <ModalOverlay onClose={onClose} className="!bg-black/60" dialogLabelledBy={dialogTitleId}>
      <div className="flex w-full max-w-md flex-col rounded-2xl border border-white/10 bg-[#0e0e1b] shadow-2xl" onClick={(e) => e.stopPropagation()}>
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
          <div className="flex items-center gap-3">
            <span className="flex h-7 min-w-7 items-center justify-center rounded-full bg-purple-500/20 px-2 text-sm font-bold text-purple-300">
              {slotDisplayLabel}
            </span>
            <div>
              <h2 id={dialogTitleId} className="text-sm font-semibold text-white">
                {t('presetSlots.modal.title', { gate: slotDisplayLabel })}
              </h2>
              <p className="text-xs text-gray-500">{deviceName} · {systemName}</p>
            </div>
          </div>
          <button
            aria-label={t('common.close')}
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-gray-400 transition hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Provider observation — separate from the user's assignment below. */}
        {hasProviderObservation && (
          <div className="flex items-center gap-2 border-b border-white/5 px-5 py-2.5">
            {colorHex && (
              <span
                className="h-3.5 w-3.5 flex-shrink-0 rounded-full border border-white/20"
                style={{ backgroundColor: colorHex }}
              />
            )}
            <span className="text-xs text-gray-400">
              {t(observationAge
                ? 'presetSlots.modal.providerInfoWithAge'
                : 'presetSlots.modal.providerInfo', {
                provider: providerLabel,
                age: observationAge,
                observation: observedDescription,
              })}
            </span>
          </div>
        )}

        {sourceConflict?.code === 'sources_disagree' && (
          <div className="border-b border-white/5 bg-white/[0.03] px-5 py-2.5 text-xs text-gray-400" role="status">
            <p>{t('presetSlots.sourceConflict.description', {
              fields: formatLocalizedList(sourceConflict.fields
                .map((field) => t(`presetSlots.sourceConflict.fields.${field}`, {
                  defaultValue: t('presetSlots.sourceConflict.fields.data'),
                })), i18n.language),
            })}</p>
            <p className="mt-1 text-gray-500">
              {t('presetSlots.sourceConflict.selected', { source: providerLabel })}
            </p>
          </div>
        )}

        {unidentifiedFilament && (
          <div className="border-b border-amber-400/15 bg-amber-500/10 px-5 py-3">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold text-amber-100">
                  {t('presetSlots.unidentified.title')}
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-amber-100/70">
                  {t('presetSlots.unidentified.description')}
                </p>
                <p className="mt-2 text-[11px] text-amber-100/70">
                  {t('presetSlots.unidentified.emptyHint')}
                </p>
                <div className="mt-1.5 flex items-center gap-2">
                  <code className="min-w-0 flex-1 overflow-x-auto rounded-lg border border-white/10 bg-black/25 px-2.5 py-1.5 text-[10px] text-white">
                    {emptyGateCommand}
                  </code>
                  <button
                    type="button"
                    onClick={handleCopyEmptyCommand}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-amber-300/25 bg-white/5 px-2.5 py-1.5 text-[10px] text-amber-100 transition hover:bg-white/10"
                  >
                    {emptyCommandCopied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                    {t(emptyCommandCopied ? 'presetSlots.pairing.copied' : 'presetSlots.pairing.copy')}
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Unified single-screen body: Physical spool on top, Print preset right below */}
        <div className="max-h-[68vh] min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {/* 1. Physical spool section */}
          <section className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-purple-200">
                  {t('profilePage.tabs.spools')}
                </h3>
                {selectedSpoolId != null && (
                  <span className="inline-flex h-4 w-4 items-center justify-center rounded-full bg-purple-600 text-[10px] text-white">
                    ✓
                  </span>
                )}
              </div>
              {selectedSpoolId != null && (
                <button
                  type="button"
                  onClick={() => setSelectedSpoolId(null)}
                  className="text-xs text-purple-300 transition hover:text-white"
                >
                  {t('presetSlots.modal.clearSpool')}
                </button>
              )}
            </div>

            {slotObservation?.spool_identity_known && slotObservation.spool_id != null
              && now - Date.parse(slotObservation.observed_at) < MATERIAL_SLOT_OBSERVATION_FRESH_MS
              && now - Date.parse(slotObservation.observed_at) >= -60_000
              && activeSpools.some((item) => item.id === slotObservation.spool_id) && (
                <button
                  type="button"
                  className="w-full rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-left text-xs text-emerald-200 transition hover:bg-emerald-500/15"
                  onClick={() => setSelectedSpoolId(slotObservation.spool_id ?? null)}
                >
                  {t('presetSlots.happyHare.acceptObserved')}
                </button>
              )}

            {onCreateSpool && observedLoaded && observedMaterial && expectedSpoolId == null && (
              <button
                type="button"
                onClick={() => onCreateSpool(observedMaterial)}
                className="flex w-full items-center gap-2 rounded-xl border border-purple-400/30 bg-purple-500/10 px-3 py-2 text-left text-xs text-purple-100 transition hover:bg-purple-500/15"
              >
                {colorHex && (
                  <span
                    className="h-4 w-4 flex-shrink-0 rounded-full border border-white/20"
                    style={{ backgroundColor: colorHex }}
                  />
                )}
                <span>
                  {t('presetSlots.modal.createObservedSpool', {
                    material: observedMaterial,
                    slot: slotDisplayLabel,
                  })}
                </span>
              </button>
            )}

            {activeSpools.length > 5 && (
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-500" />
                <input
                  type="text"
                  value={spoolSearch}
                  onChange={(e) => setSpoolSearch(e.target.value)}
                  placeholder={t('profilePage.spoolAddModal.catalogPlaceholder')}
                  className="w-full rounded-xl border border-white/10 bg-white/5 py-2 pl-8 pr-8 text-xs text-white placeholder-gray-500 outline-none focus:border-purple-500/50 focus:ring-1 focus:ring-purple-500/30"
                />
                {spoolSearch && (
                  <button
                    aria-label={t('common.clear')}
                    type="button"
                    onClick={() => setSpoolSearch('')}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-gray-500 hover:text-white"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            )}

            {activeSpools.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-white/10 bg-white/[0.02] py-5 text-center">
                <Package className="mb-2 h-6 w-6 text-gray-500" />
                <p className="text-xs text-gray-400">{t('profilePage.spoolsEmpty')}</p>
              </div>
            ) : (
              <div className="max-h-44 space-y-1 overflow-y-auto rounded-xl border border-white/10 bg-white/[0.02] p-1.5">
                <button
                  type="button"
                  onClick={() => setSelectedSpoolId(null)}
                  className={[
                    'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition',
                    selectedSpoolId === null
                      ? 'bg-purple-600/25 ring-1 ring-purple-500/50'
                      : 'hover:bg-white/5',
                  ].join(' ')}
                >
                  {selectedSpoolId === null ? (
                    <CheckCircle2 className="h-4 w-4 flex-shrink-0 text-purple-400" />
                  ) : (
                    <span className="h-4 w-4 flex-shrink-0 rounded-full border border-white/20" />
                  )}
                  <span className="text-xs text-gray-400">—</span>
                </button>

                {activeSpools
                  .filter((s) => {
                    const q = spoolSearch.trim().toLowerCase();
                    if (!q) return true;
                    const hay = [
                      s.filament?.brand_name,
                      s.filament?.name,
                      s.filament?.material_type,
                      s.filament?.color_name,
                      s.lot_nr,
                    ]
                      .filter(Boolean)
                      .join(' ')
                      .toLowerCase();
                    return hay.includes(q);
                  })
                  .map((s) => {
                    const colorStyle = s.filament?.color_hex
                      ? { backgroundColor: `#${s.filament.color_hex.replace(/^#/, '')}` }
                      : undefined;
                    return (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() =>
                          setSelectedSpoolId(selectedSpoolId === s.id ? null : s.id)
                        }
                        className={[
                          'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition',
                          selectedSpoolId === s.id
                            ? 'bg-purple-600/25 ring-1 ring-purple-500/50'
                            : 'hover:bg-white/5',
                        ].join(' ')}
                      >
                        {selectedSpoolId === s.id ? (
                          <CheckCircle2 className="h-4 w-4 flex-shrink-0 text-purple-400" />
                        ) : (
                          <span className="h-4 w-4 flex-shrink-0 rounded-full border border-white/20" />
                        )}
                        {colorStyle && (
                          <span
                            className="h-3.5 w-3.5 flex-shrink-0 rounded-full border border-white/20"
                            style={colorStyle}
                          />
                        )}
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-medium text-white">
                            {s.filament
                              ? [s.filament.brand_name, s.filament.name]
                                  .filter(Boolean)
                                  .join(' ')
                              : t('profilePage.spoolNoFilament')}
                          </p>
                          <p className="text-[11px] text-gray-400">
                            {s.filament?.material_type && `${s.filament.material_type} · `}
                            {Math.round(s.remaining_weight_g)}{t('common.unitGram')} /{' '}
                            {Math.round(s.remaining_pct)}%
                            {s.lot_nr && ` · № ${s.lot_nr}`}
                          </p>
                          {(() => {
                            const current = getSpoolCurrentLocation(s.extra);
                            if (current) {
                              return (
                                <p className="truncate text-[11px] text-purple-300/85">
                                  {t('profilePage.spoolCurrentLocation', {
                                    printer: current.printer,
                                    gate: current.gate,
                                  })}
                                </p>
                              );
                            }
                            const last = getSpoolLastLocation(s.extra);
                            if (!last) return null;
                            return (
                              <p className="truncate text-[11px] text-gray-500">
                                {t('profilePage.spoolLastLocation', {
                                  printer: last.printer,
                                  gate: last.gate,
                                })}
                                {last.unloadedAt &&
                                  ` · ${new Date(last.unloadedAt).toLocaleDateString()}`}
                              </p>
                            );
                          })()}
                        </div>
                      </button>
                    );
                  })}
              </div>
            )}

            {onCreateSpool && (
              <button
                type="button"
                onClick={() => onCreateSpool(observedMaterial ?? '')}
                className="inline-flex items-center gap-1.5 text-xs font-medium text-purple-300 transition hover:text-white"
              >
                <Plus className="h-3.5 w-3.5" />
                {t('profilePage.spoolsAdd')}
              </button>
            )}
          </section>

          {/* 2. Print preset section — right below spool on the same screen */}
          <section className="space-y-2.5 border-t border-white/10 pt-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-purple-200">
                  {t('profilePage.tabs.presets')}
                </h3>
                {selectedPresetId != null && (
                  <span className="inline-flex h-4 w-4 items-center justify-center rounded-full bg-purple-600 text-[10px] text-white">
                    ✓
                  </span>
                )}
              </div>
              {selectedPresetId != null && (
                <button
                  type="button"
                  onClick={() => setSelectedPresetId(null)}
                  className="text-xs text-purple-300 transition hover:text-white"
                >
                  {t('presetSlots.modal.clearPreset')}
                </button>
              )}
            </div>

            {selectedSpoolFilamentName && (
              <div className="flex items-center justify-between gap-2">
                {libraryScoped ? (
                  <>
                    <span className="min-w-0 truncate text-xs text-purple-300/80">
                      {t('presetSlots.modal.presetsForFilament', { filament: selectedSpoolFilamentName })}
                    </span>
                    <button
                      type="button"
                      onClick={() => setShowAllPresets(true)}
                      className="shrink-0 text-xs text-gray-400 underline transition hover:text-white"
                    >
                      {t('presetSlots.modal.showAllPresets')}
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={() => setShowAllPresets(false)}
                    className="text-xs text-purple-300 underline transition hover:text-white"
                  >
                    {t('presetSlots.modal.backToFilamentPresets', { filament: selectedSpoolFilamentName })}
                  </button>
                )}
              </div>
            )}

            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-500" />
              <input
                ref={searchRef}
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={t('presetSlots.modal.searchPreset')}
                className="w-full rounded-xl border border-white/10 bg-white/5 py-2 pl-8 pr-8 text-xs text-white placeholder-gray-500 outline-none focus:border-purple-500/50 focus:ring-1 focus:ring-purple-500/30"
              />
              {search && (
                <button
                  aria-label={t('common.clear')}
                  type="button"
                  onClick={() => setSearch('')}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-gray-500 hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            <div className="max-h-40 overflow-y-auto rounded-xl border border-white/10 bg-white/[0.02] p-1.5">
              {loadingPresets ? (
                <div className="flex items-center justify-center py-5">
                  <Loader2 className="h-4 w-4 animate-spin text-purple-400" />
                </div>
              ) : filtered.length === 0 ? (
                <p className="py-4 text-center text-xs text-gray-400">
                  {libraryScoped
                    ? t('presetSlots.modal.noPresetsForFilament')
                    : t('presetSlots.modal.noPresets')}
                </p>
              ) : (
                <div className="space-y-1">
                  {filtered.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() =>
                        setSelectedPresetId(selectedPresetId === p.id ? null : p.id)
                      }
                      className={[
                        'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition',
                        selectedPresetId === p.id
                          ? 'bg-purple-600/25 ring-1 ring-purple-500/50'
                          : 'hover:bg-white/5',
                      ].join(' ')}
                    >
                      {selectedPresetId === p.id ? (
                        <CheckCircle2 className="h-4 w-4 flex-shrink-0 text-purple-400" />
                      ) : (
                        <span className="h-4 w-4 flex-shrink-0 rounded-full border border-white/20" />
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-xs font-medium text-white"><ShownName text={p.name} compact /></p>
                        <p className="text-[11px] text-gray-400">
                          {p.extruder_temp}°C / {p.bed_temp}°C
                        </p>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </section>
        </div>

        {replacesCurrentSpool && currentSpoolLabel && (
          <div className="border-t border-amber-400/15 bg-amber-500/10 px-5 py-2.5 text-xs text-amber-100">
            {t('presetSlots.modal.replaceWarning', { spool: currentSpoolLabel })}
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-between gap-2 border-t border-white/10 px-5 py-4">
          <div>
            {hasExistingAssignment && (
              <button
                type="button"
                onClick={handleClear}
                disabled={isSubmitting}
                className="flex items-center gap-1.5 rounded-xl px-3 py-2 text-sm text-red-400 transition hover:bg-red-500/10 disabled:opacity-50"
              >
                <Trash2 className="h-4 w-4" />
                {t('presetSlots.modal.clear')}
              </button>
            )}
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-sm text-gray-300 transition hover:bg-white/10"
            >
              {t('presetSlots.modal.cancel')}
            </button>
            <button
              type="button"
              onClick={handleAssign}
              disabled={!canSave || isSubmitting}
              className="flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-purple-500 disabled:opacity-50"
            >
              {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
              {t('presetSlots.modal.assign')}
            </button>
          </div>
        </div>
      </div>
    </ModalOverlay>
  );
}
