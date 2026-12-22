import { useEffect, useState } from 'react';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Boxes,
  CheckCircle2,
  PackageOpen,
  ExternalLink,
  Library,
  Loader2,
  LogIn,
  MapPin,
  PackagePlus,
  Printer,
  X,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';

import {
  physicalPrintersAPI,
  savedPresetsAPI,
  spoolsAPI,
  type QrScanResponse,
  type UserSpool,
} from '../api/client';
import { useConfigurationPresetRecommendation } from '../hooks/useConfigurationPresetRecommendation';
import { materialSlotName } from '../utils/materialSlotComparison';
import { getSpoolCurrentLocation } from '../utils/spoolLocation';
import { translateApiError } from '../utils/translateApiError';
import { mergeSpoolFeedPages, spoolQueryKeys } from '../utils/spoolQueries';
import { ModalOverlay } from './ModalOverlay';
import {
  PresetRecommendationEvidence,
  PrinterConfigurationSelect,
} from './ConfigurationPresetRecommendation';
import { apiErrorDetail } from '../utils/apiErrorDetail';
import { ShownName } from './ShownName';

interface QrScanResultModalProps {
  result: QrScanResponse;
  userId: number | null;
  onClose: () => void;
  onOpenMaterial?: () => void;
  onAddSpool?: (placement: 'shelf' | 'printer') => void;
  onOpenSpools?: () => void;
  /** Open the user's own spool when the scanned QR is bound to one of theirs. */
  onOpenOwnSpool?: (spoolId: number) => void;
  onContinue?: () => void;
  continueLabel?: string;
  onRequestLogin?: () => void;
}

export function QrScanResultModal({
  result,
  userId,
  onClose,
  onOpenMaterial,
  onAddSpool,
  onOpenSpools,
  onOpenOwnSpool,
  onContinue,
  continueLabel,
  onRequestLogin,
}: QrScanResultModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const filament = result.filament;
  const isAuthenticated = userId !== null;
  const configurationRecommendation = useConfigurationPresetRecommendation(
    userId,
    filament.id,
  );
  const hasConfiguration = configurationRecommendation.selectedKey !== '';
  const recommendationResolved = hasConfiguration
    && !configurationRecommendation.isLoadingRecommendation
    && !configurationRecommendation.isRecommendationError;
  const recommendedItem = hasConfiguration
    ? configurationRecommendation.recommendation
    : null;
  const selectedPreset = recommendationResolved
    ? recommendedItem?.preset ?? null
    : result.preset;
  const [presetSaved, setPresetSaved] = useState(result.preset_saved === true);
  const [presetSyncEnabled, setPresetSyncEnabled] = useState(
    result.preset_sync_enabled,
  );
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setPresetSaved(
      recommendedItem?.saved
        ?? (selectedPreset?.id === result.preset?.id && result.preset_saved === true),
    );
    setPresetSyncEnabled(
      recommendedItem?.sync_enabled
        ?? (selectedPreset?.id === result.preset?.id ? result.preset_sync_enabled : null),
    );
    setSaveError(null);
  }, [recommendedItem, result, selectedPreset?.id]);

  const saveMutation = useMutation({
    mutationFn: () => savedPresetsAPI.save(selectedPreset!.id, false),
    onSuccess: (savedPreset) => {
      setPresetSaved(true);
      setPresetSyncEnabled(savedPreset.sync);
      setSaveError(null);
      queryClient.invalidateQueries({ queryKey: ['saved-presets'] });
      queryClient.invalidateQueries({ queryKey: ['presets-stats'] });
      queryClient.invalidateQueries({ queryKey: ['my-presets'] });
    },
    onError: (error: unknown) => {
      setSaveError(
        translateApiError(
          t,
          apiErrorDetail(error),
          t('qrScanResult.saveError'),
        ),
      );
    },
  });

  const inventoryQuery = useInfiniteQuery({
    queryKey: spoolQueryKeys.feed(userId, {
      limit: 3,
      state_group: 'available',
      filament_id: filament.id,
    }),
    queryFn: ({ pageParam, signal }) => spoolsAPI.feed({
      limit: 3,
      state_group: 'available',
      filament_id: filament.id,
      cursor: pageParam,
    }, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: isAuthenticated,
    staleTime: 30_000,
  });
  const printerLocationsQuery = useQuery({
    queryKey: ['qr-inventory-locations', userId],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: isAuthenticated,
    staleTime: 30_000,
  });
  const ownSpoolId = isAuthenticated ? result.qr_identity?.spool_id ?? null : null;
  const ownSpoolQuery = useQuery({
    queryKey: spoolQueryKeys.detail(userId, ownSpoolId ?? 0),
    queryFn: ({ signal }) => spoolsAPI.get(ownSpoolId!, signal),
    enabled: ownSpoolId !== null,
    staleTime: 30_000,
  });
  const matchingSpools = mergeSpoolFeedPages(inventoryQuery.data?.pages);
  const summary = inventoryQuery.data?.pages[0]?.summary;
  const availableCount = (summary?.state_counts.active ?? 0) + (summary?.state_counts.shelf ?? 0);
  const archivedCount = summary?.state_counts.archived ?? 0;
  const emptyCount = summary?.state_counts.empty ?? 0;
  const totalRemaining = summary?.available_remaining_weight_g ?? 0;

  const assignedLocation = (spoolId: number) => {
    for (const printer of printerLocationsQuery.data ?? []) {
      for (const system of printer.material_systems) {
        const slot = system.slots.find(
          (candidate) =>
            candidate.assignment?.active === true
            && candidate.assignment.spool_id === spoolId,
        );
        if (slot) {
          return {
            printer: printer.name,
            slot: materialSlotName(slot, system.provider, t),
          };
        }
      }
    }
    return null;
  };

  const spoolLocation = (spool: UserSpool) => {
    const canonicalLocation = assignedLocation(spool.id);
    if (canonicalLocation) {
      return t('profilePage.spoolInRoute', canonicalLocation);
    }
    const currentLocation = getSpoolCurrentLocation(spool.extra);
    if (currentLocation) {
      // Only Happy Hare keeps the location on the spool, by its own gate number.
      return t('profilePage.spoolInSlot', {
        printer: currentLocation.printer,
        slot: currentLocation.gate,
      });
    }
    return t(`profilePage.spoolState.${spool.state}`);
  };

  const filamentTitle = [filament.brand_name, filament.name]
    .filter(Boolean)
    .join(' · ');
  const selectedPresetType = recommendedItem
    ? (selectedPreset?.is_official ? 'official' : 'community')
    : result.preset_type ?? (selectedPreset?.is_official ? 'official' : 'community');

  return (
    <ModalOverlay
      onClose={onClose}
      closeOnOverlayClick={!saveMutation.isPending}
      closeOnEscape={!saveMutation.isPending}
      className="!bg-black/65"
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="qr-scan-result-title"
        className="max-h-[calc(100vh-2rem)] w-full max-w-xl overflow-y-auto rounded-2xl border border-white/15 bg-slate-950 p-4 shadow-2xl shadow-black/60 sm:p-5"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 id="qr-scan-result-title" className="truncate text-xl font-semibold text-white">
              {filamentTitle}
            </h2>
            <div className="mt-2 flex flex-wrap gap-1.5 text-xs text-slate-300">
              {filament.color_name && (
                <span className="rounded-full border border-white/10 bg-white/[0.04] px-2 py-0.5">
                  <ShownName text={filament.color_name} />
                </span>
              )}
              <span className="rounded-full border border-white/10 bg-white/[0.04] px-2 py-0.5">
                {filament.material_type}
              </span>
            </div>
            {/* A spool's own code names one physical spool, shown just below. */}
            {ownSpoolId === null && (
              <p className="mt-2 text-xs text-slate-500">
                {t('qrScanResult.productVariantHint')}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={saveMutation.isPending}
            aria-label={t('qrScanResult.close')}
            className="rounded-lg border border-white/10 p-2 text-slate-400 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {ownSpoolId !== null && (
          <div
            data-testid="qr-own-spool"
            className="mt-3 rounded-xl border border-emerald-400/25 bg-emerald-400/[0.07] p-3.5"
          >
            <div className="flex items-start gap-3">
              <PackageOpen className="mt-0.5 h-5 w-5 shrink-0 text-emerald-300" />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-white">
                  {t('qrScanResult.ownSpoolTitle')}
                </p>
                <p className="mt-1 text-xs text-slate-300">
                  {t('qrScanResult.inventorySpoolLabel', { id: ownSpoolId })}
                  {ownSpoolQuery.data && (
                    <>
                      {' · '}
                      {t('qrScanResult.inventoryRemaining', {
                        weight: Math.round(ownSpoolQuery.data.remaining_weight_g),
                      })}
                    </>
                  )}
                </p>
                {onOpenOwnSpool && (
                  <button
                    type="button"
                    onClick={() => onOpenOwnSpool(ownSpoolId)}
                    className="mt-2.5 inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-3 py-2 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400"
                  >
                    <ExternalLink className="h-4 w-4" />
                    {t('qrScanResult.openOwnSpool')}
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        <div className="mt-3 rounded-xl border border-blue-400/15 bg-blue-400/[0.06] p-3.5">
          <div className="flex items-start gap-3">
            <Boxes className="mt-0.5 h-5 w-5 shrink-0 text-blue-300" />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-white">
                {t('qrScanResult.inventoryTitle')}
              </p>
              {!isAuthenticated ? (
                <p className="mt-1 text-sm text-slate-400">
                  {t('qrScanResult.inventoryLoginHint')}
                </p>
              ) : inventoryQuery.isPending ? (
                <p className="mt-2 flex items-center gap-2 text-sm text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {t('qrScanResult.inventoryLoading')}
                </p>
              ) : inventoryQuery.isError && !inventoryQuery.isFetchNextPageError ? (
                <div className="mt-2 rounded-lg border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-xs text-amber-100">
                  <p>{t('qrScanResult.inventoryLoadError')}</p>
                  <button
                    type="button"
                    onClick={() => inventoryQuery.refetch()}
                    className="mt-2 inline-flex items-center rounded-lg border border-amber-200/30 px-3 py-2 text-sm font-medium text-amber-50 transition hover:bg-amber-200/10 disabled:opacity-60"
                  >
                    {t('qrScanResult.inventoryRetry')}
                  </button>
                </div>
              ) : (
                <>
                  <p className="mt-1 text-sm text-slate-300">
                    {(summary?.total ?? 0) === 0
                      ? t('qrScanResult.inventoryNone')
                      : availableCount === 0
                        ? t('qrScanResult.inventoryNoAvailable')
                        : availableCount === 1
                          ? t('qrScanResult.inventoryOne')
                          : t('qrScanResult.inventoryMany', {
                              count: availableCount,
                            })}
                  </p>
                  {availableCount > 0 && (
                    <p className="mt-1 text-xs text-blue-200">
                      {t('qrScanResult.inventoryRemainingTotal', {
                        weight: Math.round(totalRemaining),
                      })}
                    </p>
                  )}
                  {matchingSpools.length > 0 && (
                    <div className="mt-2.5 space-y-1.5">
                      {matchingSpools.map((spool) => (
                        <div
                          key={spool.id}
                          data-testid={`qr-inventory-spool-${spool.id}`}
                          className="rounded-lg border border-white/10 bg-black/15 px-3 py-2"
                        >
                          <div className="flex items-center justify-between gap-3 text-xs">
                            <span className="font-medium text-slate-200">
                              {t('qrScanResult.inventorySpoolLabel', { id: spool.id })}
                            </span>
                            <span className="shrink-0 text-blue-200">
                              {t('qrScanResult.inventoryRemaining', {
                                weight: Math.round(spool.remaining_weight_g),
                              })}
                            </span>
                          </div>
                          <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-400">
                            <MapPin className="h-3.5 w-3.5 shrink-0" />
                            <span className="truncate">{spoolLocation(spool)}</span>
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                  {(archivedCount > 0 || emptyCount > 0) && (
                    <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-400">
                      {archivedCount > 0 && (
                        <span>{t('qrScanResult.inventoryArchived', { count: archivedCount })}</span>
                      )}
                      {emptyCount > 0 && (
                        <span>{t('qrScanResult.inventoryEmpty', { count: emptyCount })}</span>
                      )}
                    </div>
                  )}
                  {inventoryQuery.hasNextPage && (
                    <button
                      type="button"
                      onClick={() => inventoryQuery.fetchNextPage()}
                      disabled={inventoryQuery.isFetchingNextPage}
                      className="mt-3 inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-blue-200 transition hover:bg-white/10 disabled:opacity-60"
                    >
                      {inventoryQuery.isFetchingNextPage && <Loader2 className="h-4 w-4 animate-spin" />}
                      {inventoryQuery.isFetchingNextPage
                        ? t('qrScanResult.inventoryLoadingMore')
                        : t('qrScanResult.inventoryLoadMore')}
                    </button>
                  )}
                  {inventoryQuery.isFetchNextPageError && (
                    <p className="mt-2 text-xs text-amber-200">{t('qrScanResult.inventoryLoadMoreError')}</p>
                  )}
                  {(summary?.total ?? 0) > 0 && onOpenSpools && (
                    <button
                      type="button"
                      onClick={onOpenSpools}
                      className="mt-3 inline-flex items-center gap-2 text-sm text-blue-300 transition hover:text-blue-200"
                    >
                      <ExternalLink className="h-4 w-4" />
                      {t('qrScanResult.openSpools')}
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        </div>

        <div className="mt-3 rounded-xl border border-white/10 bg-white/[0.04] p-3.5">
          <div className="flex items-start gap-3">
            <Library className="mt-0.5 h-5 w-5 shrink-0 text-purple-300" />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-white">
                {t('qrScanResult.presetTitle')}
              </p>
              {isAuthenticated && (
                <div className="mt-2">
                  <PrinterConfigurationSelect
                    options={configurationRecommendation.options}
                    selectedKey={configurationRecommendation.selectedKey}
                    onChange={configurationRecommendation.select}
                    isLoading={configurationRecommendation.isLoadingOptions}
                    isError={configurationRecommendation.isOptionsError}
                    compact
                  />
                </div>
              )}
              {hasConfiguration && configurationRecommendation.isLoadingRecommendation ? (
                <p className="mt-2 flex items-center gap-2 text-sm text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {t('filamentDetailPage.loadingPresets')}
                </p>
              ) : !selectedPreset ? (
                <p className="mt-1 text-sm text-slate-400">
                  {t('qrScanResult.noPreset')}
                </p>
              ) : (
                <>
                  <div className="mt-1 flex min-w-0 flex-wrap items-center gap-2">
                    <p className="min-w-0 truncate text-sm text-slate-200">
                      <ShownName text={selectedPreset.name} />
                    </p>
                    <span className="shrink-0 rounded-full border border-purple-400/20 bg-purple-400/10 px-2 py-0.5 text-[11px] text-purple-200">
                      {selectedPresetType === 'official'
                        ? t('qrScanResult.presetSourceOfficial')
                        : t('qrScanResult.presetSourceCommunity')}
                    </span>
                  </div>
                  {recommendedItem && configurationRecommendation.printerName && (
                    <PresetRecommendationEvidence
                      recommendation={recommendedItem}
                      printerName={configurationRecommendation.printerName}
                    />
                  )}
                  {presetSaved ? (
                    <div className="mt-2 flex items-start gap-2 text-sm text-emerald-300">
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                      <div>
                        <p>{t('qrScanResult.presetSaved')}</p>
                        <p className="mt-0.5 text-xs text-slate-400">
                          {presetSyncEnabled
                            ? t('qrScanResult.syncOn')
                            : t('qrScanResult.syncOff')}
                        </p>
                      </div>
                    </div>
                  ) : isAuthenticated ? (
                    <button
                      type="button"
                      onClick={() => saveMutation.mutate()}
                      disabled={saveMutation.isPending}
                      className="mt-2 inline-flex items-center gap-2 rounded-lg bg-purple-500 px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-purple-400 disabled:opacity-50"
                    >
                      {saveMutation.isPending ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Library className="h-4 w-4" />
                      )}
                      {saveMutation.isPending
                        ? t('qrScanResult.savingPreset')
                        : t('qrScanResult.savePreset')}
                    </button>
                  ) : (
                    <p className="mt-2 text-sm text-slate-400">
                      {t('qrScanResult.loginHint')}
                    </p>
                  )}
                </>
              )}
              {saveError && (
                <p className="mt-2 rounded-lg border border-red-400/25 bg-red-400/10 px-3 py-2 text-xs text-red-200">
                  {saveError}
                </p>
              )}
            </div>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap justify-end gap-2">
          {!isAuthenticated && onRequestLogin && (
            <button
              type="button"
              onClick={onRequestLogin}
              className="mr-auto inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-slate-200 transition hover:bg-white/10"
            >
              <LogIn className="h-4 w-4" />
              {t('qrScanResult.login')}
            </button>
          )}
          {onOpenMaterial && (
            <button
              type="button"
              onClick={onOpenMaterial}
              className="inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-slate-200 transition hover:bg-white/10"
            >
              <ExternalLink className="h-4 w-4" />
              {t('qrScanResult.openMaterial')}
            </button>
          )}
          {isAuthenticated && onAddSpool && (
            <>
              <button
                type="button"
                onClick={() => onAddSpool('shelf')}
                className="inline-flex items-center gap-2 rounded-lg border border-blue-400/30 px-3 py-2 text-sm font-semibold text-blue-200 transition hover:bg-blue-400/10"
              >
                <PackagePlus className="h-4 w-4" />
                {t('qrScanResult.addToShelf')}
              </button>
              <button
                type="button"
                onClick={() => onAddSpool('printer')}
                className="inline-flex items-center gap-2 rounded-lg bg-blue-500 px-3 py-2 text-sm font-semibold text-white transition hover:bg-blue-400"
              >
                <Printer className="h-4 w-4" />
                {t('qrScanResult.installInPrinter')}
              </button>
            </>
          )}
          {onContinue && (
            <button
              type="button"
              onClick={onContinue}
              className="inline-flex items-center gap-2 rounded-lg bg-cyan-500 px-3 py-2 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300"
            >
              <PackagePlus className="h-4 w-4" />
              {continueLabel ?? t('qrScanResult.continue')}
            </button>
          )}
        </div>
      </section>
    </ModalOverlay>
  );
}
