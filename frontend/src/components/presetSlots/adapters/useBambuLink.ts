import { useEffect, useEffectEvent, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  answerBambuPairingCodeRequest,
  configureBambuBridgeInPlugin,
  isPluginEmbed,
  requestPluginCapabilities,
  subscribeToPluginCapabilities,
  subscribeToBambuPairingCodeRequests,
  subscribeToLocalPrinterSetup,
} from '../../../utils/pluginBridge';
import { printerBridgeAPI } from '../../../api/client';
import { translateApiError } from '../../../utils/translateApiError';
import { getDeviceLinkState, latestConnector, latestDeviceContact, useNow } from '../../../utils/deviceLink';
import { toast } from '../../Toast';
import { isPairingAccessDenied, retryPairingStatusQuery } from '../pairingPolling';
import { apiErrorDetail } from '../../../utils/apiErrorDetail';
import { useConnectionObserved } from '../useConnectionObserved';
import { pluginRecoveryFor } from './printerLink';
import type { PrinterCard, PrinterLinkContext } from './printerLink';

const CAPABILITY = 'bambu-lan-bridge';
// The plugin reports why its window was closed a moment after closing it.
const SETUP_REPORT_DELAY_MS = 2_500;

export function bambuPairingRefetchInterval(
  error: unknown,
  status: { paired?: boolean; last_seen_at?: string | null } | undefined,
  pairingStarted: boolean,
  pollDeadline: number,
  now = Date.now(),
): 5_000 | false {
  if (isPairingAccessDenied(error)) return false;
  if (pairingStarted && now < pollDeadline) return 5_000;
  return status?.paired && !status.last_seen_at && now < pollDeadline ? 5_000 : false;
}

/**
 * A Bambu Lab printer's connection through OrcaSlicer, without its look: a small
 * card in the printer's settings and a guide with steps in the wizard both show
 * it. The access code is typed in the plugin's own window and never reaches
 * this page.
 */
export function useBambuLink({
  printer,
  system,
  prepareCard,
  autoConnect = false,
  connectionRef,
  address,
  onConnectionObserved,
  onLinked,
  recovery,
  onRecoveryConsumed,
}: PrinterLinkContext) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const pluginEmbed = isPluginEmbed();
  // Null until the plugin has said what it can do.
  const [supported, setSupported] = useState<boolean | null>(null);
  const [issuing, setIssuing] = useState(false);
  const [windowOpen, setWindowOpen] = useState(false);
  const [closedUnfinished, setClosedUnfinished] = useState(false);
  const [pairingStarted, setPairingStarted] = useState(false);
  const [dataPollDeadline, setDataPollDeadline] = useState(() => Date.now() + 60_000);
  const [pairingBaselineLastSeen, setPairingBaselineLastSeen] = useState<string | null>(null);
  const autoConnectAttempted = useRef(false);
  const recoveryAttempted = useRef<string | null>(null);
  // Set while the plugin's setup window opened from this view is open: only
  // then may the plugin ask this page for a replacement pairing code.
  const setupOpenHere = useRef(false);
  const reportTimer = useRef<number | undefined>(undefined);
  const now = useNow();
  // The printer has reported since the attempt began: the attempt is over.
  const reportedSince = (lastSeenAt: string | null | undefined) => Boolean(lastSeenAt)
    && lastSeenAt !== pairingBaselineLastSeen;
  const card = useMemo<PrinterCard | null>(() => printer && system ? { printer, system } : null, [printer, system]);
  const printerId = printer?.id;
  const systemId = system?.id;
  const connector = latestConnector(
    printer?.connectors ?? [],
    (item) => item.provider === 'bambu'
      && item.transport === 'orca_plugin_lan'
      && item.material_system_id === systemId,
  );
  const observation = connector?.status_observation ?? null;
  const edgeLinked = (printer?.connectors ?? []).some(
    (item) => item.provider === 'bambu'
      && item.transport === 'edge_agent'
      && item.material_system_id === systemId
      && item.active,
  );
  // This sets up the OrcaSlicer route. Outside OrcaSlicer a printer that is
  // linked through FH Edge has nothing to do here.
  const relevant = Boolean(onConnectionObserved || prepareCard) || pluginEmbed || connector != null || !edgeLinked;
  const statusRequest = (ids: { printerId: number; systemId: number }) => ({
    queryKey: ['printer-bridge-status', ids.printerId, ids.systemId],
    queryFn: () => printerBridgeAPI.status(ids.printerId, ids.systemId),
    retry: retryPairingStatusQuery,
  });

  const statusQuery = useQuery({
    ...statusRequest({ printerId: printerId!, systemId: systemId! }),
    // Until it is saved as a Bambu, the card has no such link to ask about.
    enabled: relevant && card?.system.provider === 'bambu',
    staleTime: 10_000,
    refetchOnWindowFocus: true,
    // Pairing is the only fast-polling state. Once it succeeds or the one-time
    // code expires, the normal focus/user-action refresh policy takes over.
    refetchInterval: (query) => bambuPairingRefetchInterval(
      query.state.error,
      query.state.data,
      pairingStarted && !reportedSince(query.state.data?.last_seen_at),
      dataPollDeadline,
    ),
  });
  const bridgeStatus = statusQuery.data;
  const checking = statusQuery.isLoading;
  const paired = Boolean(bridgeStatus?.paired);
  const pairingPending = Boolean(
    bridgeStatus?.pairing_expires_at
      && Date.parse(bridgeStatus.pairing_expires_at) > now,
  );
  const waiting = pairingStarted && pairingPending && !reportedSince(bridgeStatus?.last_seen_at);
  // A contact heartbeat is not a printer snapshot. An older pairing query
  // must not hide telemetry already delivered with the printer record.
  const lastObservationAt = latestDeviceContact(
    bridgeStatus?.last_observation_at, observation?.received_at,
  );
  const awaitingFirstData = !checking && paired && !lastObservationAt;
  const freshData = getDeviceLinkState(lastObservationAt, now) === 'active';
  // The plugin tells the site why its last check did not pair; show it until
  // a new attempt is under way.
  const setupReport = !lastObservationAt && !paired && !waiting
    ? bridgeStatus?.last_setup_report ?? null
    : null;
  const setupProblem = setupReport?.code
    ?? (closedUnfinished && !lastObservationAt && !paired ? 'cancelled' : null);

  useEffect(() => {
    if (!pluginEmbed) return undefined;
    const unsubscribe = subscribeToPluginCapabilities((capabilities) => {
      setSupported(capabilities.has(CAPABILITY));
    });
    requestPluginCapabilities();
    return unsubscribe;
  }, [pluginEmbed]);

  useEffect(() => () => window.clearTimeout(reportTimer.current), []);

  useEffect(() => {
    if (!pluginEmbed || !card) return undefined;
    return subscribeToLocalPrinterSetup((state) => {
      if (state.provider !== 'bambu' || state.open || state.physicalPrinterId !== card.printer.id
        || state.materialSystemId !== card.system.id) return;
      setupOpenHere.current = false;
      setWindowOpen(false);
      const selected = pluginRecoveryFor(recovery, 'bambu', card);
      if (selected) onRecoveryConsumed?.(selected.connector.id, selected.code);
      const refreshStatus = () => queryClient.invalidateQueries({
        queryKey: ['printer-bridge-status', card.printer.id, card.system.id],
      });
      if (state.outcome !== 'saved') {
        setPairingStarted(false);
        setClosedUnfinished(state.outcome === 'cancelled');
        window.clearTimeout(reportTimer.current);
        reportTimer.current = window.setTimeout(() => void refreshStatus(), SETUP_REPORT_DELAY_MS);
      } else {
        onLinked?.();
      }
      void refreshStatus();
      void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    });
  }, [card, onLinked, onRecoveryConsumed, pluginEmbed, queryClient, recovery]);

  useEffect(() => {
    if (!pluginEmbed || !card) return undefined;
    return subscribeToBambuPairingCodeRequests((request) => {
      if (request.physicalPrinterId !== card.printer.id || request.materialSystemId !== card.system.id) return;
      if (!setupOpenHere.current || pluginRecoveryFor(recovery, 'bambu', card)) return;
      void (async () => {
        try {
          // Issuing replaces the old code on the server, so only one is alive.
          const pairing = await printerBridgeAPI.issuePairingCode(card.printer.id, card.system.id);
          setPairingStarted(true);
          setDataPollDeadline(Date.parse(pairing.expires_at));
          answerBambuPairingCodeRequest(request, pairing.pairing_code);
        } catch {
          answerBambuPairingCodeRequest(request, null);
        }
      })();
    });
  }, [card, pluginEmbed, recovery]);

  useEffect(() => {
    const lastSeenAt = bridgeStatus?.last_seen_at;
    if (!lastSeenAt) return;
    if (lastSeenAt !== connector?.last_seen_at) {
      void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    }
  }, [bridgeStatus?.last_seen_at, connector?.last_seen_at, queryClient]);

  useConnectionObserved(lastObservationAt, onConnectionObserved);

  useEffect(() => {
    if (!pairingStarted) return undefined;
    const timer = window.setTimeout(
      () => setPairingStarted(false), Math.max(0, dataPollDeadline - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [dataPollDeadline, pairingStarted]);

  const configure = async (withRecovery = false) => {
    setIssuing(true);
    try {
      const target = prepareCard ? await prepareCard() : card;
      if (!target) return;
      const selectedRecovery = withRecovery ? pluginRecoveryFor(recovery, 'bambu', target) : null;
      if (withRecovery && !selectedRecovery) return;
      if (selectedRecovery && Date.parse(selectedRecovery.expiresAt) <= Date.now()) {
        toast.error(t('connections.recoveryExpired'));
        onRecoveryConsumed?.(selectedRecovery.connector.id, selectedRecovery.code);
        return;
      }
      const pairing = selectedRecovery ? {
        pairing_code: selectedRecovery.code,
        expires_at: selectedRecovery.expiresAt,
      } : await printerBridgeAPI.issuePairingCode(target.printer.id, target.system.id);
      // Observe the pending code before opening the local form. This makes the
      // later transition back to `null` an unambiguous successful pairing even
      // when an older bridge was already connected.
      const request = statusRequest({ printerId: target.printer.id, systemId: target.system.id });
      const refreshed = await queryClient.fetchQuery({ ...request, staleTime: 0 })
        .catch(() => queryClient.getQueryData<Awaited<ReturnType<typeof request.queryFn>>>(request.queryKey));
      setPairingBaselineLastSeen(refreshed?.last_seen_at ?? null);
      setPairingStarted(true);
      setDataPollDeadline(Date.parse(pairing.expires_at));
      setClosedUnfinished(false);
      setupOpenHere.current = true;
      setWindowOpen(true);
      configureBambuBridgeInPlugin(
        target.printer.id,
        target.system.id,
        target.printer.name,
        pairing.pairing_code,
        connectionRef,
        address,
      );
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    } finally {
      setIssuing(false);
    }
  };

  // Each automatic trigger owns its one-time attempt; configure uses the current card and handlers.
  const configureFromEffect = useEffectEvent((withRecovery: boolean) => configure(withRecovery));

  useEffect(() => {
    if (!recovery || !pluginEmbed || !supported) return;
    const key = `${recovery.connector.id}:${recovery.code}`;
    if (recoveryAttempted.current === key) return;
    recoveryAttempted.current = key;
    void configureFromEffect(true);
  }, [onRecoveryConsumed, pluginEmbed, printer?.connectors, recovery, supported]);

  useEffect(() => {
    if (
      !autoConnect
      || autoConnectAttempted.current
      || !pluginEmbed
      || !supported
      || checking
      || paired
      || issuing
    ) return;
    autoConnectAttempted.current = true;
    void configureFromEffect(false);
  }, [autoConnect, checking, issuing, paired, pluginEmbed, supported]);

  return {
    pluginEmbed,
    supported,
    relevant,
    now,
    connector,
    observation,
    checking,
    paired,
    waiting,
    awaitingFirstData,
    lastObservationAt,
    freshData,
    setupProblem,
    issuing,
    windowOpen,
    configure,
  };
}
