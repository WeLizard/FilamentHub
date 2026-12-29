import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { physicalPrintersAPI, printerBridgeAPI } from '../../api/client';
import type { PhysicalPrinter } from '../../api/client';
import { ConfirmDeleteModal } from '../ConfirmDeleteModal';
import { toast } from '../Toast';
import { translateApiError } from '../../utils/translateApiError';
import { connectorChannel, formatLastSeen, systemContactChannels } from '../../utils/deviceLink';
import type { ContactChannel } from '../../utils/deviceLink';
import {
  isPluginEmbed,
  recoverMoonrakerUsageLink,
  requestPluginCapabilities,
  subscribeToPluginCapabilities,
} from '../../utils/pluginBridge';
import type { PhysicalPrinterConnector } from '../../api/client';

const TONE: Record<ContactChannel['state'], string> = {
  live: 'bg-emerald-500/15 text-emerald-300',
  executor_only: 'bg-amber-500/15 text-amber-300',
  needs_action: 'bg-amber-500/15 text-amber-300',
  unknown: 'bg-amber-500/15 text-amber-300',
  silent: 'bg-white/10 text-gray-400',
  not_configured: 'bg-white/5 text-gray-500',
};

function apiErrorDetail(error: unknown): unknown {
  if (!error || typeof error !== 'object' || !('response' in error)) return undefined;
  const response = (error as { response?: { data?: { detail?: unknown } } }).response;
  return response?.data?.detail;
}

async function restoreMoonrakerConnection(
  expiresAt: string,
  payload: Parameters<typeof recoverMoonrakerUsageLink>[0],
) {
  if (Date.parse(expiresAt) <= Date.now()) return { expired: true, result: null };
  return { expired: false, result: await recoverMoonrakerUsageLink(payload).catch(() => null) };
}

/** Every way FilamentHub hears from this system, each with its own state and time. */
export function ConnectionsList({ printer, systemId, sources = [], topology = null, onRecovery }: {
  printer: PhysicalPrinter;
  systemId: number;
  /** Names of the helpers, shown without opening the list. */
  sources?: string[];
  topology?: { label: string; title?: string } | null;
  onRecovery?: (recovery: { connector: PhysicalPrinterConnector; code: string; expiresAt: string }) => void;
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [revoking, setRevoking] = useState<ContactChannel | null>(null);
  const [busy, setBusy] = useState(false);
  const [recoveringId, setRecoveringId] = useState<number | null>(null);
  const [recovery, setRecovery] = useState<{ connectorId: number; code: string; expiresAt: string } | null>(null);
  const [recoveryCapability, setRecoveryCapability] = useState(false);
  const canManage = printer.is_mine !== false;
  const embedded = isPluginEmbed();
  const channels = systemContactChannels(printer.contact_channels, systemId);

  useEffect(() => {
    if (!canManage || !embedded) return undefined;
    const unsubscribe = subscribeToPluginCapabilities((capabilities) => {
      setRecoveryCapability(capabilities.has('printer-bridge-recovery'));
    });
    requestPluginCapabilities();
    return unsubscribe;
  }, [canManage, embedded]);

  if (channels.length === 0) return null;

  const label = (channel: ContactChannel) => {
    if (channel.kind === 'native_spoolman') return t('connections.native');
    const [provider = '', transport = ''] = channel.source.split(':');
    return t(`connections.channel.${connectorChannel({ provider, transport })}`);
  };
  const channelLabels = channels.map(label);
  const repeatedLabels = new Set(channelLabels.filter((name, index) => channelLabels.indexOf(name) < index));
  // The number stays when the names alone would hide a connection.
  const title = sources.length === 0
    ? t('connections.title', { count: channels.length })
    : t(sources.length === channels.length ? 'connections.titleSources' : 'connections.titleSourcesCount', {
      count: channels.length,
      sources: sources.join(' · '),
    });
  const revoke = async () => {
    if (!canManage || !revoking?.connector_id) return;
    setBusy(true);
    try {
      await physicalPrintersAPI.revokeConnector(printer.id, revoking.connector_id);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      setRevoking(null);
    } catch (err: unknown) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setBusy(false);
    }
  };

  const recover = async (connector: PhysicalPrinterConnector) => {
    setRecoveringId(connector.id);
    setRecovery(null);
    try {
      const result = await printerBridgeAPI.recoverConnector(connector.id);
      const value = { connector, code: result.recovery_code, expiresAt: result.expires_at };
      setRecovery({ connectorId: connector.id, code: value.code, expiresAt: value.expiresAt });
      if (connector.transport !== 'orca_plugin_lan'
        || (connector.provider !== 'legacy' && connector.provider !== 'happy_hare')) {
        onRecovery?.(value);
        return;
      }
      const { expired, result: restored } = await restoreMoonrakerConnection(value.expiresAt, {
        recoveryCode: value.code,
        physicalPrinterId: printer.id,
        materialSystemId: systemId,
        provider: connector.provider,
      });
      if (expired) {
        toast.error(t('connections.recoveryExpired'));
        return;
      }
      if (!restored) toast.error(t('connections.recoveryFailed'));
      else if (restored.ok) toast.success(t('connections.recoverySucceeded'));
      else toast.error(t(`connections.recoveryResult.${restored.code ?? 'failed'}`, {
        defaultValue: t('connections.recoveryFailed'),
      }));
    } catch (err: unknown) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setRecoveringId(null);
    }
  };

  return (
    <details className="mb-2 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-xs">
      <summary className="cursor-pointer text-gray-300">
        <span className="inline-flex w-[calc(100%-1rem)] flex-wrap justify-between gap-x-3 align-top">
          <span>{title}</span>
          {topology && <span title={topology.title} className="text-purple-100/70">{topology.label}</span>}
        </span>
      </summary>
      <ul className="mt-2 space-y-1.5">
        {channels.map((channel, index) => (
          <li key={`${channel.kind}:${channel.connector_id ?? 'native'}`} className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 flex-auto [overflow-wrap:anywhere] text-gray-200">
              {channelLabels[index]}
              {channel.connector_id != null && repeatedLabels.has(channelLabels[index])
                && ` · #${channel.connector_id}`}
            </span>
            <span className={`rounded-full px-2 py-0.5 text-[11px] ${TONE[channel.state]}`}>{t(`connections.state.${channel.state}`)}</span>
            <span className="text-gray-400">{channel.last_contact_at ? formatLastSeen(channel.last_contact_at, t, i18n.language) : t('deviceLink.never')}</span>
            {canManage && channel.kind === 'connector' && channel.connector_id !== null && (() => {
              const connector = (printer.connectors ?? []).find((item) => item.id === channel.connector_id
                && item.active && item.material_system_id === systemId);
              if (!connector) return null;
              const isOrca = connector.transport === 'orca_plugin_lan';
              const allowed = connector.transport === 'edge_agent'
                || (connector.transport === 'bridge_https' && connector.provider === 'octoprint')
                || (isOrca && embedded && recoveryCapability && Boolean(connector.source_instance_id));
              if (!allowed) return null;
              return <>
                <button type="button" onClick={() => void recover(connector)} disabled={recoveringId !== null}
                  className="rounded px-1 py-0.5 text-sky-200 hover:bg-white/10 disabled:opacity-50">
                  {t('connections.recover')}
                </button>
                {recovery?.connectorId === connector.id && (
                  <span className="basis-full pl-1 text-gray-300">
                    <code className="select-all font-mono">{recovery.code}</code>
                    <span className="ml-2">{t('connections.recoveryExpires', { time: new Date(recovery.expiresAt).toLocaleString(i18n.language, { dateStyle: 'short', timeStyle: 'short' }) })}</span>
                    <button type="button" className="ml-2 text-sky-200 hover:underline" onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(recovery.code);
                        toast.success(t('connections.copied'));
                      } catch {
                        toast.error(t('common.error'));
                      }
                    }}>{t('connections.copy')}</button>
                  </span>
                )}
              </>;
            })()}
            {canManage && channel.kind === 'connector' && channel.connector_id !== null && channel.state !== 'needs_action' && (
              <button type="button" onClick={() => setRevoking(channel)}
                className="rounded px-1 py-0.5 text-gray-400 hover:bg-white/10 hover:text-white">
                {t('connections.revoke')}
              </button>
            )}
          </li>
        ))}
      </ul>
      <ConfirmDeleteModal
        isOpen={canManage && revoking !== null}
        onClose={() => setRevoking(null)}
        onConfirm={revoke}
        isLoading={busy}
        title={t('connections.revoke')}
        confirmText={t('connections.revoke')}
        message={t('connections.revokeConfirm')}
      />
    </details>
  );
}
