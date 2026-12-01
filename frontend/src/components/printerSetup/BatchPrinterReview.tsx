import { useTranslation } from 'react-i18next';
import {
  AlertCircle, Box, CheckCircle2, Clock, Loader2, RefreshCw, ShieldAlert, Trash2,
} from 'lucide-react';
import { LayeredPrinterIcon } from '../icons/LayeredPrinterIcon';
import { feedAdapterFor, setupTopologiesFor } from '../presetSlots/adapters';
import { TopologyEditor } from '../presetSlots/TopologyEditor';
import type { TopologySelection } from '../presetSlots/adapters/topology';
import type { BatchPrinterItem } from './batchSetup';
import { PermissionStateCard } from './PermissionStateCard';

interface BatchPrinterReviewProps {
  items: BatchPrinterItem[];
  busy: boolean;
  probingRef: string | null;
  onProbeItem: (connectionRef: string) => void;
  onRetrySaveItem: (connectionRef: string) => void;
  onToggleEdit: (connectionRef: string) => void;
  onRemoveItem: (connectionRef: string) => void;
  onUpdateName: (connectionRef: string, name: string) => void;
  onSwitchToManual: (connectionRef: string) => void;
  onUpdateTopology: (connectionRef: string, topology: TopologySelection) => void;
}

const inputClass = 'w-full rounded-lg border border-white/20 bg-white/5 px-3 py-1.5 text-sm text-white';

export function BatchPrinterReview({
  items,
  busy,
  probingRef,
  onProbeItem,
  onRetrySaveItem,
  onToggleEdit,
  onRemoveItem,
  onUpdateName,
  onSwitchToManual,
  onUpdateTopology,
}: BatchPrinterReviewProps) {
  const { t } = useTranslation();
  const savedCount = items.filter((item) => item.saveStatus === 'saved').length;
  const failedCount = items.filter((item) => item.saveStatus === 'error').length;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium uppercase tracking-wide text-purple-300">
            {t('printerSetup.batch.eyebrow')}
          </p>
          <h3 className="mt-0.5 text-lg font-semibold text-white">
            {t('printerSetup.batch.reviewTitle')}
          </h3>
          <p className="mt-0.5 text-sm text-gray-400">
            {t('printerSetup.batch.reviewSubtitle')}
          </p>
        </div>
        <div className="shrink-0 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs text-gray-200">
          {savedCount > 0
            ? t('printerSetup.batch.summarySaved', { saved: savedCount, total: items.length })
            : t('printerSetup.batch.summaryCount', { count: items.length })}
        </div>
      </div>

      {failedCount > 0 && (
        <p role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {t('printerSetup.batch.partialFailureHint', { failed: failedCount, saved: savedCount })}
        </p>
      )}

      <div
        className="card-flow"
        style={{
          ['--card-flow-min' as string]: '14.5rem',
          ['--card-flow-max' as string]: '16.5rem',
          ['--card-flow-gap' as string]: '0.875rem',
        }}
      >
        {items.map((item) => {
          const adapter = feedAdapterFor(item.provider);
          const needsProbe = Boolean(adapter.onboarding?.orcaProbe) && item.route === 'orca' && !item.probe?.ok;
          const isProbingThis = probingRef === item.candidate.connectionRef;
          const isAnyProbing = probingRef !== null;
          const topologies = setupTopologiesFor(item.provider, !item.probe);
          const activeChoice = topologies.find((choice) => choice.id === item.topology.choice);
          const feedLabel = item.probe?.provider === 'happy_hare'
            ? t('printerSetup.detectedHappyHare', { count: item.probe.gateCount ?? 0 })
            : adapter.topologyFromProvider && item.route !== 'manual' && !item.probe
              ? t('printerSetup.batch.feedAutoAfterConnect')
              : activeChoice
                ? t(activeChoice.labelKey)
                : t(adapter.labelKey);

          const connectionStatus = item.probe?.ok
            ? { tone: 'ok' as const, text: t('printerSetup.batch.connectionVerified') }
            : item.permission.status === 'pending' || isProbingThis
              ? { tone: 'warn' as const, text: t('printerSetup.permission.pendingTitle') }
              : item.permission.status === 'denied'
                ? { tone: 'warn' as const, text: t('printerSetup.permission.deniedShort') }
                : item.permission.status === 'expired'
                  ? { tone: 'warn' as const, text: t('printerSetup.permission.expiredShort') }
                  : item.permission.status === 'cancelled'
                    ? { tone: 'muted' as const, text: t('printerSetup.permission.cancelledShort') }
                    : item.route === 'manual'
                      ? { tone: 'muted' as const, text: t('printerSetup.batch.connectLater') }
                      : adapter.onboarding?.orcaProbe
                        ? { tone: 'warn' as const, text: t('printerSetup.batch.needsConnectionCheck') }
                        : item.route === 'native'
                          ? { tone: 'ok' as const, text: t('printerSetup.routes.native') }
                          : { tone: 'ok' as const, text: t('printerSetup.routes.orca') };

          const sourceLabel = item.candidate.source
            ? t(`printerSetup.sources.${item.candidate.source}`)
            : t('printerSetup.sources.orca');

          return (
            <article
              key={item.candidate.connectionRef}
              className="flex min-w-0 flex-col justify-between gap-3 rounded-xl border border-purple-200/15 bg-white/[0.045] p-4"
            >
              <div className="space-y-3">
                <div className="flex items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-purple-400/25 bg-purple-500/15 text-purple-200">
                    <LayeredPrinterIcon className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h4 className="truncate text-sm font-semibold text-white" title={item.name}>
                      {item.name}
                    </h4>
                    <p className="truncate text-xs text-gray-400" title={item.candidate.printerModel ?? sourceLabel}>
                      {[sourceLabel, item.candidate.printerModel].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  {item.saveStatus !== 'saved' && items.length > 1 && (
                    <button
                      type="button"
                      disabled={busy || isAnyProbing}
                      onClick={() => onRemoveItem(item.candidate.connectionRef)}
                      aria-label={t('printerSetup.batch.removeItem', { name: item.name })}
                      className="rounded p-1 text-gray-400 hover:bg-white/10 hover:text-white disabled:opacity-40"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>

                <ul className="space-y-1.5 text-xs">
                  <li className="flex items-start gap-2">
                    {connectionStatus.tone === 'ok' ? (
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    ) : connectionStatus.tone === 'warn' ? (
                      <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
                    ) : (
                      <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" />
                    )}
                    <span className={connectionStatus.tone === 'warn' ? 'text-amber-200' : 'text-gray-200'}>
                      {connectionStatus.text}
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <Box className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" />
                    <span className="text-gray-200">{feedLabel}</span>
                  </li>
                  <li className="flex items-start gap-2">
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-purple-300" />
                    <span className="min-w-0 break-words text-gray-300">
                      {t('printerSetup.batch.mappingNewCard', { name: item.name })}
                    </span>
                  </li>
                  {item.saveStatus === 'saving' && (
                    <li className="flex items-center gap-2 text-purple-200" role="status">
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                      <span>{t('printerSetup.working')}</span>
                    </li>
                  )}
                  {item.saveStatus === 'saved' && (
                    <li className="flex items-start gap-2 text-emerald-300" role="status">
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>
                        {t(item.observed
                          ? 'printerSetup.observed'
                          : item.activated
                            ? 'printerSetup.connectionReady'
                            : 'printerSetup.saved')}
                      </span>
                    </li>
                  )}
                  {item.saveStatus === 'error' && item.saveError && (
                    <li className="flex items-start gap-2 text-rose-300" role="alert">
                      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{item.saveError}</span>
                    </li>
                  )}
                </ul>

                {item.permission.status !== 'idle' && item.permission.status !== 'granted' && (
                  <PermissionStateCard
                    compact
                    state={item.permission}
                    busy={busy || isAnyProbing}
                    onContinue={() => onProbeItem(item.candidate.connectionRef)}
                    onManualFallback={() => onSwitchToManual(item.candidate.connectionRef)}
                  />
                )}

                {item.probeError && item.permission.status === 'idle' && (
                  <div role="alert" className="flex items-start gap-2 rounded-lg bg-rose-500/10 p-2 text-xs text-rose-200">
                    <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>{item.probeError}</span>
                  </div>
                )}

                {item.editing && item.saveStatus !== 'saved' && (
                  <div className="space-y-2.5 rounded-lg border border-white/10 bg-black/20 p-2.5">
                    <label className="block text-xs text-gray-300">
                      {t('printerSetup.name')}
                      <input
                        className={inputClass + ' mt-1'}
                        value={item.name}
                        maxLength={200}
                        disabled={busy}
                        onChange={(event) => onUpdateName(item.candidate.connectionRef, event.target.value)}
                      />
                    </label>
                    {topologies.length > 0 && (!item.probe || item.probe.provider === 'manual') && (
                      <TopologyEditor
                        choices={topologies}
                        value={item.topology}
                        onChange={(value) => onUpdateTopology(item.candidate.connectionRef, value)}
                      />
                    )}
                    {item.route !== 'manual' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onSwitchToManual(item.candidate.connectionRef)}
                        className="text-xs text-gray-300 underline hover:text-white"
                      >
                        {t('printerSetup.batch.connectLaterAction')}
                      </button>
                    )}
                  </div>
                )}
              </div>

              <div className="pt-1">
                {item.saveStatus === 'error' ? (
                  <button
                    type="button"
                    disabled={busy || isAnyProbing}
                    onClick={() => onRetrySaveItem(item.candidate.connectionRef)}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-purple-600 px-3 py-2 text-xs font-medium text-white hover:bg-purple-500 disabled:opacity-40"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    {t('printerSetup.batch.retryItem')}
                  </button>
                ) : item.saveStatus === 'saved' ? null : needsProbe && item.permission.status === 'idle' ? (
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy || isAnyProbing}
                      onClick={() => onProbeItem(item.candidate.connectionRef)}
                      className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-purple-600 px-3 py-2 text-xs font-medium text-white hover:bg-purple-500 disabled:opacity-40"
                    >
                      {isProbingThis ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                      {t('printerSetup.batch.checkConnection')}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onToggleEdit(item.candidate.connectionRef)}
                      className="rounded-lg border border-white/20 px-3 py-2 text-xs text-white hover:bg-white/10 disabled:opacity-40"
                    >
                      {t(item.editing ? 'printerSetup.batch.doneEdit' : 'printerSetup.batch.editItem')}
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onToggleEdit(item.candidate.connectionRef)}
                    className="w-full rounded-lg border border-white/20 px-3 py-2 text-xs font-medium text-white hover:bg-white/10 disabled:opacity-40"
                  >
                    {t(item.editing ? 'printerSetup.batch.doneEdit' : 'printerSetup.batch.editItem')}
                  </button>
                )}
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
